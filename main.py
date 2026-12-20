
import os
import re
import json
import time
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import feedparser
import requests
import yaml

from bs4 import BeautifulSoup
from pydantic import BaseModel, Field
from google import genai
from google.genai import types


# ============================================================
# CONFIGURAZIONE
# ============================================================

MODEL_ID = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")

def _env_int(name, default, minimum, maximum):
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


# Numero di pagine ricetta da valutare prima della scelta editoriale.
MAX_CANDIDATES = _env_int("MAX_CANDIDATES", 8, 1, 30)
MIN_PAGE_LENGTH = 400

# Soglia del controllo qualità formale. Il workflow la imposta a 75;
# prima questa variabile veniva ignorata e il codice usava sempre 70.
MIN_QC_SCORE = _env_int("MIN_QC_SCORE", 75, 0, 100)

# Soglia minima del filtro editoriale deterministico descritto sotto.
MIN_EDITORIAL_SCORE = _env_int("MIN_EDITORIAL_SCORE", 35, 0, 100)

POSTS_DIR = Path("_posts")
DATA_DIR = Path("data")
HISTORY_FILE = DATA_DIR / "published_urls.json"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
)

RSS_FEEDS = [
    "https://www.bbcgoodfood.com/feed",
    "https://www.seriouseats.com/feeds/all",
    "https://www.recipetineats.com/feed/",
    "https://www.giallozafferano.com/feed/",
    "https://www.saveur.com/feed/",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("MamboRecipes")


# ============================================================
# ECCEZIONI
# ============================================================

class QuotaExceededError(Exception):
    pass


class TemporaryGeminiError(Exception):
    pass


# ============================================================
# MODELLI DATI
# ============================================================

class Ingredient(BaseModel):
    name: str
    quantity: str = ""
    notes: str = ""


class RecipeCandidate(BaseModel):
    title: str
    description: str = ""
    ingredients: list[Ingredient] = Field(default_factory=list)
    instructions: list[str] = Field(default_factory=list)
    prep_time: str = ""
    cook_time: str = ""
    servings: str = ""
    source_url: str = ""


class MamboStep(BaseModel):
    step: int
    description: str
    temperature: str = ""
    speed: str = ""
    time: str = ""
    accessory: str = ""
    notes: str = ""


class MamboRecipe(BaseModel):
    title: str
    introduction: str
    ingredients: list[Ingredient]
    mambo_steps: list[MamboStep]
    prep_time: str
    cook_time: str
    total_time: str
    servings: str
    # Campi strutturati Quaderno Mambo: servono a filtri, ricalcolo
    # porzioni e controllo qualità. I default evitano di rompere
    # risposte Gemini incomplete; il QC poi li verifica.
    servings_base: int = 0
    servings_unit: str = "porzioni"
    total_minutes: int = 0
    difficulty: str
    tips: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    allergens: list[str] = Field(default_factory=list)
    storage: str = ""
    substitutions: list[str] = Field(default_factory=list)


# Una sola categoria principale, da elenco chiuso. Tutto il resto è un tag.
ALLOWED_CATEGORIES = [
    "Antipasti", "Primi", "Secondi", "Piatti unici", "Zuppe e stufati",
    "Contorni e salse", "Dolci", "Colazione e merenda", "Bevande",
    "Preparazioni base",
]
CATEGORY_ALIASES = {
    "secondi piatti": "Secondi",
    "primi piatti": "Primi",
    "piatto unico": "Piatti unici",
    "contorni": "Contorni e salse",
    "salse": "Contorni e salse",
    "spezie e condimenti": "Preparazioni base",
    "colazione": "Colazione e merenda",
    "merenda": "Colazione e merenda",
    "zuppe": "Zuppe e stufati",
    "ricette mambo": "Piatti unici",
}
IMPERIAL_UNITS = re.compile(
    r"\b(?:oz|lbs?|cups?|tbsp|tsp|fl\s*oz|pints?|quarts?|gallons?|"
    r"tazza|tazze|fahrenheit)\b|°\s*F\b",
    re.IGNORECASE,
)


def normalize_recipe(recipe):
    """Porta categoria e tag nello standard Quaderno Mambo."""
    categories = []
    tags = list(recipe.tags or [])
    for raw in recipe.categories or []:
        name = str(raw).strip()
        canonical = name if name in ALLOWED_CATEGORIES else CATEGORY_ALIASES.get(name.lower())
        if canonical and not categories:
            categories.append(canonical)
        elif name and name not in tags:
            tags.append(name)
    recipe.categories = categories or ["Piatti unici"]
    # Tag puliti, senza duplicati e senza ripetere la categoria.
    seen = set()
    clean_tags = []
    for tag in tags:
        tag = str(tag).strip()
        key = tag.lower()
        if tag and key not in seen and tag != recipe.categories[0]:
            seen.add(key)
            clean_tags.append(tag)
    recipe.tags = clean_tags[:4]
    if recipe.difficulty not in {"Facile", "Media", "Difficile"}:
        recipe.difficulty = "Media"
    return recipe


class BlogArticle(BaseModel):
    title: str
    subtitle: str
    introduction: str
    conclusion: str
    seo_description: str


# ============================================================
# INIZIALIZZAZIONE
# ============================================================

if not API_KEY:
    raise RuntimeError(
        "Chiave API Gemini mancante. "
        "Configura GEMINI_API_KEY nei GitHub Secrets."
    )

client = genai.Client(api_key=API_KEY)


# ============================================================
# STORICO
# ============================================================

def load_history():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    if not HISTORY_FILE.exists():
        return set()

    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        if isinstance(data, list):
            return set(data)

        return set()

    except Exception as error:
        logger.warning("Errore lettura storico: %s", error)
        return set()


def save_history(history):
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    temporary_file = HISTORY_FILE.with_suffix(".tmp")

    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(
            sorted(history),
            file,
            ensure_ascii=False,
            indent=2,
        )

    temporary_file.replace(HISTORY_FILE)


# ============================================================
# UTILITÀ
# ============================================================

def safe_slug(text):
    text = text.lower().strip()

    replacements = {
        "à": "a", "á": "a", "ä": "a",
        "è": "e", "é": "e", "ë": "e",
        "ì": "i", "í": "i", "ï": "i",
        "ò": "o", "ó": "o", "ö": "o",
        "ù": "u", "ú": "u", "ü": "u",
    }

    for old, new in replacements.items():
        text = text.replace(old, new)

    text = re.sub(r"[^a-z0-9]+", "-", text)

    return text.strip("-")[:80] or "ricetta-mambo"


def clean_text(text):
    text = re.sub(r"\s+", " ", text or "")
    return text.strip()


def get_page(url):
    try:
        response = requests.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=25,
        )

        response.raise_for_status()
        return response.text

    except Exception as error:
        logger.warning("Download non riuscito %s: %s", url, error)
        return ""


# ============================================================
# ESTRAZIONE RICETTE DALLE PAGINE WEB
# ============================================================

def extract_jsonld_recipe(soup):
    scripts = soup.find_all(
        "script",
        type="application/ld+json",
    )

    def search_object(obj):
        if isinstance(obj, list):
            for item in obj:
                found = search_object(item)
                if found:
                    return found

        elif isinstance(obj, dict):
            obj_type = obj.get("@type", "")

            if isinstance(obj_type, list):
                is_recipe = "Recipe" in obj_type
            else:
                is_recipe = obj_type == "Recipe"

            if is_recipe:
                return obj

            if "@graph" in obj:
                return search_object(obj["@graph"])

        return None

    for script in scripts:
        try:
            raw = script.string or script.get_text()
            data = json.loads(raw)
            found = search_object(data)

            if found:
                return found

        except Exception:
            continue

    return None


def extract_recipe_page(url):
    html = get_page(url)

    if not html:
        return None

    soup = BeautifulSoup(html, "html.parser")
    recipe_data = extract_jsonld_recipe(soup)

    for element in soup([
        "script",
        "style",
        "nav",
        "footer",
        "header",
        "aside",
        "noscript",
        "iframe",
    ]):
        element.decompose()

    page_text = clean_text(
        soup.get_text(" ", strip=True)
    )

    if len(page_text) < MIN_PAGE_LENGTH:
        logger.info("Pagina troppo breve.")
        return None

    title = ""

    if recipe_data:
        title = recipe_data.get("name", "")

    if not title and soup.title:
        title = soup.title.get_text(strip=True)

    if not title:
        title = "Ricetta senza titolo"

    return {
        "url": url,
        "title": clean_text(title),
        "text": page_text[:12000],
        "jsonld": recipe_data,
    }


# ============================================================
# RICERCA RSS
# ============================================================

PREFERRED_EDITORIAL_TERMS = {
    "soup": 18, "zuppa": 18, "vellutata": 18,
    "risotto": 18, "pasta": 16, "chicken": 12, "pollo": 12,
    "egg": 10, "uova": 10, "frittata": 12, "vegetable": 10,
    "verdure": 10, "salad": 12, "insalata": 12,
    "sauce": 12, "salsa": 12, "pesto": 14, "hummus": 14,
    "porridge": 14, "oatmeal": 12, "smoothie": 12,
    "frullato": 12, "stew": 12, "stufato": 12, "curry": 10,
    "breakfast": 10, "colazione": 10, "muffin": 8,
    "lentil": 10, "lenticchie": 10, "chickpea": 10, "ceci": 10,
    "bean": 8, "fagioli": 8, "fish": 8, "pesce": 8,
}

DISCOURAGED_EDITORIAL_TERMS = {
    "cocktail": 35, "rum": 25, "vodka": 25, "gin": 20,
    "whisky": 25, "wine": 12, "beer": 12, "roast": 22,
    "arrosto": 22, "deep-fried": 25, "deep fried": 25,
    "fried": 12, "fritto": 12, "barbecue": 20, "grill": 15,
    "smoked": 15, "spice powder": 25, "seasoning": 20,
    "sushi": 20, "laminated": 20, "puff pastry": 15,
    # Il catalogo è già sbilanciato verso aperitivi e feste:
    # servono primi, piatti unici e cucina quotidiana.
    "finger food": 20, "appetizer": 18, "antipasto": 12,
    "christmas": 15, "natale": 15, "canapé": 18, "canape": 18,
}


def _as_text(value):
    if isinstance(value, list):
        return " ".join(_as_text(item) for item in value)
    if isinstance(value, dict):
        return " ".join(_as_text(item) for item in value.values())
    return str(value or "")


def _duration_minutes(value):
    """Converte una durata ISO 8601 semplice (PT1H20M) in minuti."""
    match = re.fullmatch(
        r"P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?",
        str(value or "").strip(),
    )
    if not match:
        return None
    days, hours, minutes, seconds = (
        int(part or 0) for part in match.groups()
    )
    return days * 1440 + hours * 60 + minutes + seconds / 60


def editorial_score(page):
    """Valuta se una ricetta è adatta a principianti e al Mambo.

    È un filtro trasparente e deterministico, non una prova di riuscita:
    premia categorie centrali per Quaderno Mambo, pochi ingredienti,
    pochi passaggi e tempi contenuti; penalizza alcol, fritture,
    arrosti e preparazioni poco adatte al robot.
    """
    jsonld = page.get("jsonld") or {}
    searchable = " ".join([
        page.get("title", ""),
        _as_text(jsonld.get("recipeCategory")),
        _as_text(jsonld.get("recipeCuisine")),
        _as_text(jsonld.get("keywords")),
        _as_text(jsonld.get("description")),
    ]).lower()

    score = 20
    reasons = []

    for term, points in PREFERRED_EDITORIAL_TERMS.items():
        if term in searchable:
            score += points
            reasons.append(f"categoria adatta: {term}")
            break

    for term, points in DISCOURAGED_EDITORIAL_TERMS.items():
        if term in searchable:
            score -= points
            reasons.append(f"categoria penalizzata: {term}")

    ingredients = jsonld.get("recipeIngredient") or []
    instructions = jsonld.get("recipeInstructions") or []
    if isinstance(instructions, (str, dict)):
        instructions = [instructions]

    if jsonld:
        score += 10
        reasons.append("dati strutturati presenti")

    if 4 <= len(ingredients) <= 12:
        score += 15
        reasons.append(f"{len(ingredients)} ingredienti")
    elif len(ingredients) > 18:
        score -= 15
        reasons.append(f"troppi ingredienti: {len(ingredients)}")
    elif ingredients:
        score += 5

    if 2 <= len(instructions) <= 8:
        score += 15
        reasons.append(f"{len(instructions)} passaggi")
    elif len(instructions) > 12:
        score -= 15
        reasons.append(f"troppi passaggi: {len(instructions)}")
    elif instructions:
        score += 5

    minutes = _duration_minutes(jsonld.get("totalTime"))
    if minutes is not None:
        if minutes <= 60:
            score += 10
            reasons.append(f"tempo totale {minutes:g} minuti")
        elif minutes > 120:
            score -= 15
            reasons.append(f"tempo totale lungo: {minutes:g} minuti")

    return max(0, min(100, score)), reasons


def scout(history):
    logger.info(
        "Avvio ricerca ricette tramite RSS con filtro editoriale "
        "(massimo %s candidati, soglia %s/100).",
        MAX_CANDIDATES,
        MIN_EDITORIAL_SCORE,
    )

    # Legge tutti i feed e li alterna, così il gruppo valutato non
    # proviene quasi sempre dalla prima fonte e non è scelto a caso.
    feed_entries = []
    for feed_url in RSS_FEEDS:
        logger.info("Analisi feed: %s", feed_url)
        try:
            feed = feedparser.parse(feed_url)
        except Exception as error:
            logger.warning("Errore feed: %s", error)
            continue
        feed_entries.append(list(feed.entries)[:15])

    visited = set()
    candidates = []

    for position in range(15):
        for entries in feed_entries:
            if position >= len(entries):
                continue
            if len(candidates) >= MAX_CANDIDATES:
                break

            entry = entries[position]
            url = entry.get("link", "").strip()

            if not url or url in history or url in visited:
                continue

            visited.add(url)
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https"):
                continue

            logger.info(
                "Esame candidato: %s",
                entry.get("title", url),
            )
            page = extract_recipe_page(url)
            if not page:
                continue

            if page.get("jsonld"):
                ingredients = page["jsonld"].get(
                    "recipeIngredient", []
                )
                instructions = page["jsonld"].get(
                    "recipeInstructions", []
                )
                if len(ingredients) < 2 or not instructions:
                    logger.info(
                        "Dati strutturati incompleti: salto."
                    )
                    continue

            score, reasons = editorial_score(page)
            page["editorial_score"] = score
            page["editorial_reasons"] = reasons
            candidates.append(page)
            logger.info(
                "Punteggio editoriale %s/100: %s (%s)",
                score,
                page["title"],
                "; ".join(reasons) or "nessun segnale forte",
            )
        if len(candidates) >= MAX_CANDIDATES:
            break

    if not candidates:
        logger.warning("Nessun candidato editoriale disponibile.")
        return None

    candidates.sort(
        key=lambda page: page["editorial_score"],
        reverse=True,
    )
    selected = candidates[0]

    if selected["editorial_score"] < MIN_EDITORIAL_SCORE:
        logger.warning(
            "Miglior candidato sotto soglia editoriale: "
            "%s (%s/100, minimo %s/100). Nessuna pubblicazione.",
            selected["title"],
            selected["editorial_score"],
            MIN_EDITORIAL_SCORE,
        )
        return None

    logger.info(
        "Candidato selezionato dal filtro editoriale: %s (%s/100)",
        selected["title"],
        selected["editorial_score"],
    )
    return selected


# ============================================================
# CHIAMATE GEMINI CON GESTIONE ERRORI
# ============================================================

def ai_call(prompt, response_schema, attempts=3):

    for attempt in range(1, attempts + 1):

        try:
            logger.info(
                "Chiamata Gemini %s - tentativo %s/%s",
                MODEL_ID,
                attempt,
                attempts,
            )

            response = client.models.generate_content(
                model=MODEL_ID,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=response_schema,
                    temperature=0.3,
                ),
            )

            if getattr(response, "parsed", None) is not None:
                return response_schema.model_validate(
                    response.parsed
                )

            if not response.text:
                raise ValueError("Risposta Gemini vuota.")

            return response_schema.model_validate_json(
                response.text
            )

        except Exception as error:

            message = str(error).upper()

            # Quota esaurita: non riprovare e non passare
            # ad altre ricette.
            if (
                "429" in message
                or "RESOURCE_EXHAUSTED" in message
                or "QUOTA" in message
            ):
                logger.error(
                    "QUOTA GEMINI ESAURITA. "
                    "Interruzione immediata."
                )
                raise QuotaExceededError(str(error)) from error

            # Errore temporaneo del servizio.
            if (
                "503" in message
                or "UNAVAILABLE" in message
                or "500" in message
            ):
                if attempt < attempts:
                    wait_seconds = 15 * (2 ** (attempt - 1))

                    logger.warning(
                        "Gemini temporaneamente indisponibile. "
                        "Attendo %s secondi.",
                        wait_seconds,
                    )

                    time.sleep(wait_seconds)
                    continue

                raise TemporaryGeminiError(str(error)) from error

            # Errori diversi: non consumare altre richieste.
            logger.exception("Errore non recuperabile Gemini.")
            raise

    raise TemporaryGeminiError(
        "Gemini non ha completato la richiesta."
    )


# ============================================================
# VALIDAZIONE RICETTA
# ============================================================

def validate_recipe(raw):

    logger.info("Validazione della ricetta originale.")

    jsonld = raw.get("jsonld")

    if jsonld:
        source_data = json.dumps(
            jsonld,
            ensure_ascii=False,
            default=str,
        )
    else:
        source_data = raw.get("text", "")

    prompt = f"""
Sei un esperto di cucina.

Estrai UNA SOLA ricetta completa dalla pagina.

Titolo:
{raw["title"]}

Fonte:
{raw["url"]}

Contenuto:
{source_data[:10000]}

Regole:
- Non estrarre raccolte o elenchi di ricette.
- Non inventare ingredienti o quantità.
- Estrai tutti gli ingredienti disponibili.
- Estrai i passaggi nell'ordine corretto.
- Se la pagina non contiene una ricetta completa,
  restituisci una struttura non valida.
- Scrivi in italiano.
- Mantieni le dosi originali.

Restituisci RecipeCandidate.
"""

    recipe = ai_call(prompt, RecipeCandidate)

    if len(recipe.ingredients) < 2:
        raise ValueError("Ingredienti insufficienti.")

    if len(recipe.instructions) < 2:
        raise ValueError("Istruzioni insufficienti.")

    recipe.source_url = raw["url"]

    return recipe


# ============================================================
# ADATTAMENTO AL CECOTEC MAMBO
# ============================================================

def adapt_to_mambo(recipe):

    logger.info("Adattamento al Cecotec Mambo.")

    prompt = f"""
Sei uno chef professionista specializzato nel Cecotec Mambo.

Trasforma questa ricetta in una ricetta realizzabile
con il robot da cucina Cecotec Mambo.

RICETTA ORIGINALE:
{recipe.model_dump_json(indent=2)}

Regole Quaderno Mambo (obbligatorie):
- Mantieni gli ingredienti originali, ma converti TUTTE le dosi in
  grammi (g) o millilitri (ml). Mai oz, lb, cup, tbsp, tsp, tazze o
  Fahrenheit. Cucchiaio/cucchiaino solo per spezie e piccole quantità,
  con equivalente in g/ml quando incide sul risultato.
- Le conversioni da tazze sono approssimate: scrivi "circa" davanti
  alla quantità (es. "circa 250 g").
- servings_base è un numero intero e servings_unit dice cosa conta
  (porzioni, muffin, polpette...). Resa e porzioni devono coincidere.
- total_minutes include marinature, riposi e raffreddamenti necessari
  prima di servire, non solo preparazione più cottura.
- categories contiene UNA sola categoria principale, scelta tra:
  Antipasti, Primi, Secondi, Piatti unici, Zuppe e stufati,
  Contorni e salse, Dolci, Colazione e merenda, Bevande,
  Preparazioni base. tags contiene al massimo 4 etichette libere
  (es. Vegetariano, Cucina quotidiana, Forno).
- difficulty è solo Facile, Media oppure Difficile.
- allergens elenca gli allergeni presenti o da verificare sulle
  etichette; storage dice come e quanto conservare in sicurezza;
  substitutions propone almeno una sostituzione in pari quantità.
- Dividi la preparazione in passaggi numerati. Ogni passaggio ha
  sempre tempo e accessorio: lama/lame, MamboMix, farfalla, cestello
  o vaporiera nel robot; "nessuno (forno)", "nessuno (padella)" o
  "nessuno (passaggio manuale)" fuori dal robot.
- Indica temperature in gradi Celsius e velocità quando servono.
- Il modello di riferimento è il Cecotec Mambo Touch/Chef: usa solo
  accessori e impostazioni plausibili per quel modello e segnala se
  un passaggio richiede forno, padella o un altro strumento.
- Non inventare funzioni del robot o ingredienti fondamentali.
- Segnala i rischi concreti: vapore, lame, olio caldo, cottura
  completa di pollo e uova, tempi fuori dal frigorifero.
- Scrivi in italiano semplice.
- Non dichiarare che la ricetta è stata testata.

Restituisci MamboRecipe.
"""

    adapted = normalize_recipe(ai_call(prompt, MamboRecipe))

    if len(adapted.ingredients) < 2:
        raise ValueError("Ingredienti Mambo insufficienti.")

    if len(adapted.mambo_steps) < 3:
        raise ValueError("Servono almeno 3 passaggi Mambo.")

    return adapted


# ============================================================
# CREAZIONE TESTO ARTICOLO
# ============================================================

def create_blog_article(recipe):

    logger.info("Creazione testo editoriale.")

    prompt = f"""
Sei un redattore esperto di un blog italiano
dedicato alle ricette con Cecotec Mambo.

Crea:
- Titolo accattivante ma veritiero.
- Sottotitolo descrittivo.
- Introduzione naturale.
- Conclusione utile.
- Descrizione SEO di massimo 155 caratteri.

Non dichiarare che la ricetta è stata testata.
Non inventare proprietà salutistiche.
Non usare unità imperiali (oz, lb, cup, tbsp, tsp, tazze).
Titolo chiaro e cercabile: piatto e ingrediente principale, senza
superlativi non verificati.
Scrivi in italiano corretto e naturale.

RICETTA:
{recipe.model_dump_json(indent=2)}

Restituisci BlogArticle.
"""

    return ai_call(prompt, BlogArticle)


# ============================================================
# CONTROLLO QUALITÀ LOCALE - NESSUNA CHIAMATA GEMINI
# ============================================================

def quality_check(recipe, article):

    logger.info("Controllo qualità locale.")

    problems = []
    score = 100

    if not recipe.title.strip():
        problems.append("Titolo mancante.")
        score -= 30

    if len(recipe.ingredients) < 3:
        problems.append("Ingredienti insufficienti.")
        score -= 15

    if len(recipe.mambo_steps) < 3:
        problems.append("Passaggi insufficienti.")
        score -= 25

    if not article.introduction.strip():
        problems.append("Introduzione mancante.")
        score -= 10

    if not article.conclusion.strip():
        problems.append("Conclusione mancante.")
        score -= 10

    if not article.seo_description.strip():
        problems.append("Descrizione SEO mancante.")
        score -= 10

    for ingredient in recipe.ingredients:
        if not ingredient.name.strip():
            problems.append("Ingrediente senza nome.")
            score -= 5
        if IMPERIAL_UNITS.search(
            f"{ingredient.quantity} {ingredient.name} {ingredient.notes}"
        ):
            problems.append(
                f"Unità non metrica in: {ingredient.quantity} {ingredient.name}"
            )
            score -= 25

    for step in recipe.mambo_steps:
        if not step.description.strip():
            problems.append("Passaggio senza descrizione.")
            score -= 10
        if not step.time.strip():
            problems.append(f"Passaggio {step.step} senza tempo.")
            score -= 10
        if not step.accessory.strip():
            problems.append(f"Passaggio {step.step} senza accessorio.")
            score -= 10
        if IMPERIAL_UNITS.search(step.description):
            problems.append(f"Unità non metrica nel passaggio {step.step}.")
            score -= 25

    if len(recipe.categories) != 1 or recipe.categories[0] not in ALLOWED_CATEGORIES:
        problems.append(f"Categoria non valida: {recipe.categories}")
        score -= 25
    if recipe.servings_base <= 0:
        problems.append("Porzioni base numeriche mancanti.")
        score -= 20
    if recipe.total_minutes <= 0:
        problems.append("Tempo totale in minuti mancante.")
        score -= 20
    if not recipe.allergens:
        problems.append("Allergeni mancanti.")
        score -= 15
    if not recipe.storage.strip():
        problems.append("Conservazione mancante.")
        score -= 15
    if not recipe.substitutions:
        problems.append("Sostituzioni mancanti.")
        score -= 10

    score = max(0, score)

    logger.info(
        "Punteggio controllo qualità: %s/100 (soglia %s/100)",
        score,
        MIN_QC_SCORE,
    )

    if problems:
        for problem in problems:
            logger.warning(problem)

    if score < MIN_QC_SCORE:
        raise ValueError(
            "Ricetta non approvata dal controllo qualità: "
            f"{score}/100, soglia {MIN_QC_SCORE}/100."
        )

    logger.info("Controllo qualità superato.")

    return score


# ============================================================
# GENERAZIONE ARTICOLO MARKDOWN
# ============================================================

def write_article(recipe, article, source_url):

    POSTS_DIR.mkdir(parents=True, exist_ok=True)

    today = datetime.now().strftime("%Y-%m-%d")
    slug = safe_slug(recipe.title)

    filepath = POSTS_DIR / f"{today}-{slug}.md"

    ingredients_md = ""

    for ingredient in recipe.ingredients:

        quantity = ingredient.quantity.strip() or "q.b."
        line = f"- **{quantity}** {ingredient.name}"

        if ingredient.notes:
            line += f" ({ingredient.notes})"

        ingredients_md += line + "\n"

    steps_md = ""

    for step in recipe.mambo_steps:

        steps_md += f"\n### Passaggio {step.step}\n\n"
        steps_md += step.description + "\n\n"

        details = [f"Tempo: {step.time.strip() or 'vedi descrizione'}"]

        if step.temperature:
            details.append(f"Temperatura: {step.temperature}")

        if step.speed:
            details.append(f"Velocità: {step.speed}")

        details.append(
            "Accessorio: "
            + (step.accessory.strip() or "nessuno (passaggio manuale)")
        )

        steps_md += " | ".join(details) + "\n\n"

        if step.notes:
            steps_md += f"*Nota: {step.notes}*\n\n"

    tips_md = "\n".join(
        f"- {tip}" for tip in recipe.tips
    )

    front_matter = {
        "layout": "post",
        "title": recipe.title,
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "categories": recipe.categories,
        "tags": recipe.tags,
        "description": article.seo_description,
        "subtitle": article.subtitle,
        "source_url": source_url,
        "servings_base": recipe.servings_base,
        "servings_unit": recipe.servings_unit or "porzioni",
        "total_minutes": recipe.total_minutes,
        "difficulty": recipe.difficulty,
        # La pipeline propone bozze: mai dichiarare un test non fatto.
        "tested": False,
        "mambo_model": "Cecotec Mambo Touch/Chef",
        "allergens": recipe.allergens,
        "storage": recipe.storage,
        "substitutions": recipe.substitutions,
    }

    content = f"""---
{yaml.safe_dump(front_matter, allow_unicode=True, sort_keys=False)}---

{article.introduction}

## Informazioni sulla ricetta

- **Preparazione:** {recipe.prep_time}
- **Cottura:** {recipe.cook_time}
- **Tempo totale:** {recipe.total_time}
- **Porzioni:** {recipe.servings_base} {recipe.servings_unit}
- **Difficoltà:** {recipe.difficulty}

## Ingredienti

{ingredients_md}

## Preparazione con Cecotec Mambo

{steps_md}

## Consigli dello chef

{tips_md}

## Conclusione

{article.conclusion}

---

*Ricetta adattata per Cecotec Mambo e non ancora segnata come testata
in cucina. Le impostazioni sono una guida: verifica accessori e limiti
sul manuale del tuo modello e controlla sempre cottura e allergeni
sulle etichette. Guida indipendente, non affiliata a Cecotec.*

Fonte originale: [Consulta la ricetta]({source_url})
"""

    counter = 2

    while filepath.exists():
        filepath = POSTS_DIR / f"{today}-{slug}-{counter}.md"
        counter += 1

    filepath.write_text(content, encoding="utf-8")

    logger.info("Articolo creato: %s", filepath)

    return filepath


# ============================================================
# PUBBLICAZIONE
# ============================================================

def publish(filepath):

    if not filepath.exists():
        raise FileNotFoundError("Articolo non trovato.")

    if filepath.stat().st_size < 500:
        raise ValueError("Articolo troppo breve.")

    logger.info("RICETTA PUBBLICATA: %s", filepath)

    return True


# ============================================================
# PIPELINE PRINCIPALE
# ============================================================

def run_pipeline():

    logger.info("========================================")
    logger.info("AVVIO MAMBO RECIPES AI")
    logger.info("Modello Gemini: %s", MODEL_ID)
    logger.info("========================================")

    history = load_history()

    # Una sola ricetta per esecuzione.
    raw = scout(history)

    if not raw:
        logger.warning("Nessuna ricetta candidata disponibile.")
        return

    logger.info("Ricetta selezionata: %s", raw["title"])

    # Fase 1: validazione
    recipe = validate_recipe(raw)

    logger.info("Ricetta validata: %s", recipe.title)

    # Fase 2: adattamento Mambo
    mambo_recipe = adapt_to_mambo(recipe)

    # Fase 3: scrittura articolo
    article = create_blog_article(mambo_recipe)

    # Fase 4: controllo locale, senza Gemini
    score = quality_check(mambo_recipe, article)

    logger.info("Punteggio finale: %s/100", score)

    # Fase 5: pubblicazione
    filepath = write_article(
        mambo_recipe,
        article,
        raw["url"],
    )

    publish(filepath)

    # Aggiorna lo storico solo dopo la pubblicazione.
    history.add(raw["url"])
    save_history(history)

    logger.info("========================================")
    logger.info("RICETTA PUBBLICATA CON SUCCESSO!")
    logger.info("Titolo: %s", mambo_recipe.title)
    logger.info("File: %s", filepath)
    logger.info("========================================")


# ============================================================
# AVVIO
# ============================================================

if __name__ == "__main__":

    try:
        run_pipeline()

    except QuotaExceededError:
        logger.exception(
            "QUOTA GEMINI ESAURITA. "
            "Workflow interrotto senza altri tentativi."
        )
        raise

    except TemporaryGeminiError:
        logger.exception(
            "GEMINI TEMPORANEAMENTE NON DISPONIBILE."
        )
        raise

    except Exception:
        logger.exception("ERRORE NELLA PIPELINE.")
        raise
