
import os
import re
import json
import time
import random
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

MAX_CANDIDATES = 1
MIN_PAGE_LENGTH = 400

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
    difficulty: str
    tips: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)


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

def scout(history):
    logger.info("Avvio ricerca ricette tramite RSS.")

    feeds = RSS_FEEDS.copy()
    random.shuffle(feeds)

    visited = set()

    for feed_url in feeds:

        logger.info("Analisi feed: %s", feed_url)

        try:
            feed = feedparser.parse(feed_url)
        except Exception as error:
            logger.warning("Errore feed: %s", error)
            continue

        entries = list(feed.entries)
        random.shuffle(entries)

        for entry in entries[:15]:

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

            # Preferisce pagine con dati strutturati Recipe.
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

            logger.info(
                "Candidato selezionato: %s",
                page["title"],
            )

            return page

    return None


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

Regole:
- Mantieni gli ingredienti e le quantità originali.
- Non inventare ingredienti fondamentali.
- Dividi la preparazione in passaggi numerati.
- Indica temperature in gradi Celsius quando servono.
- Indica velocità quando servono.
- Indica tempi realistici.
- Specifica l'accessorio: lama, MamboMix, farfalla,
  cestello o vaporiera, solo quando necessario.
- Non inventare funzioni del robot.
- Se serve forno o padella, dichiaralo chiaramente.
- Scrivi in italiano semplice.
- Non dichiarare che la ricetta è stata testata.

Restituisci MamboRecipe.
"""

    adapted = ai_call(prompt, MamboRecipe)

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

    for step in recipe.mambo_steps:
        if not step.description.strip():
            problems.append("Passaggio senza descrizione.")
            score -= 10

    score = max(0, score)

    logger.info("Punteggio controllo qualità: %s/100", score)

    if problems:
        for problem in problems:
            logger.warning(problem)

    if score < 70:
        raise ValueError(
            "Ricetta non approvata dal controllo qualità."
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

        line = f"- **{ingredient.quantity}** {ingredient.name}"

        if ingredient.notes:
            line += f" ({ingredient.notes})"

        ingredients_md += line + "\n"

    steps_md = ""

    for step in recipe.mambo_steps:

        steps_md += f"\n### Passaggio {step.step}\n\n"
        steps_md += step.description + "\n\n"

        details = []

        if step.time:
            details.append(f"Tempo: {step.time}")

        if step.temperature:
            details.append(f"Temperatura: {step.temperature}")

        if step.speed:
            details.append(f"Velocità: {step.speed}")

        if step.accessory:
            details.append(f"Accessorio: {step.accessory}")

        if details:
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
        "categories": recipe.categories or ["Ricette Mambo"],
        "description": article.seo_description,
        "subtitle": article.subtitle,
        "source_url": source_url,
    }

    content = f"""---
{yaml.safe_dump(front_matter, allow_unicode=True, sort_keys=False)}---

{article.introduction}

## Informazioni sulla ricetta

- **Preparazione:** {recipe.prep_time}
- **Cottura:** {recipe.cook_time}
- **Tempo totale:** {recipe.total_time}
- **Porzioni:** {recipe.servings}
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

*Ricetta adattata per Cecotec Mambo. Le impostazioni sono
una guida e possono richiedere piccoli aggiustamenti
in base al modello e agli ingredienti.*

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
