
import os
import re
import json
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

MAX_CANDIDATES = 5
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


class QCReport(BaseModel):
    approved: bool
    score: int
    problems: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)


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
# STORICO PUBBLICAZIONI
# ============================================================

def load_history() -> set[str]:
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
        logger.warning("Impossibile leggere lo storico: %s", error)
        return set()


def save_history(history: set[str]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    with open(HISTORY_FILE, "w", encoding="utf-8") as file:
        json.dump(
            sorted(history),
            file,
            ensure_ascii=False,
            indent=2,
        )


# ============================================================
# UTILITÀ
# ============================================================

def safe_slug(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[àáâãäå]", "a", text)
    text = re.sub(r"[èéêë]", "e", text)
    text = re.sub(r"[ìíîï]", "i", text)
    text = re.sub(r"[òóôõö]", "o", text)
    text = re.sub(r"[ùúûü]", "u", text)
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")[:80]


def clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "")
    return text.strip()


def get_page(url: str) -> str:
    try:
        response = requests.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=25,
        )
        response.raise_for_status()
        return response.text

    except Exception as error:
        logger.warning("Errore download %s: %s", url, error)
        return ""


# ============================================================
# ESTRAZIONE RICETTE DALLE PAGINE WEB
# ============================================================

def extract_jsonld_recipe(soup: BeautifulSoup) -> dict | None:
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


def extract_recipe_page(url: str) -> dict | None:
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

    page_text = clean_text(soup.get_text(" ", strip=True))

    if len(page_text) < MIN_PAGE_LENGTH:
        logger.info("Pagina troppo breve: %s", url)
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
        "text": page_text[:14000],
        "jsonld": recipe_data,
    }


# ============================================================
# RICERCA CANDIDATI RSS
# ============================================================

def scout(
    history: set[str],
    max_candidates: int = MAX_CANDIDATES,
) -> list[dict]:

    logger.info("Avvio ricerca ricette tramite RSS...")

    feeds = RSS_FEEDS.copy()
    random.shuffle(feeds)

    candidates = []
    visited = set()

    for feed_url in feeds:
        if len(candidates) >= max_candidates:
            break

        logger.info("Analisi feed: %s", feed_url)

        try:
            feed = feedparser.parse(feed_url)

        except Exception as error:
            logger.warning("Errore feed %s: %s", feed_url, error)
            continue

        entries = list(feed.entries)
        random.shuffle(entries)

        for entry in entries[:15]:

            if len(candidates) >= max_candidates:
                break

            url = entry.get("link", "").strip()

            if not url:
                continue

            if url in history or url in visited:
                continue

            visited.add(url)

            parsed_url = urlparse(url)

            if parsed_url.scheme not in ("http", "https"):
                continue

            logger.info(
                "Esame candidato: %s",
                entry.get("title", url),
            )

            page = extract_recipe_page(url)

            if not page:
                continue

            candidates.append(page)

            logger.info(
                "Candidato acquisito (%s/%s): %s",
                len(candidates),
                max_candidates,
                page["title"],
            )

    logger.info(
        "Ricerca completata. Candidati raccolti: %s",
        len(candidates),
    )

    return candidates


# ============================================================
# CHIAMATE GEMINI
# ============================================================

def ai_call(
    prompt: str,
    response_schema,
    attempts: int = 3,
):
    last_error = None

    for attempt in range(1, attempts + 1):

        try:
            logger.info(
                "Chiamata Gemini %s (tentativo %s/%s)",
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
                    temperature=0.4,
                ),
            )

            if getattr(response, "parsed", None) is not None:
                return response.parsed

            if not response.text:
                raise ValueError("Gemini ha restituito una risposta vuota.")

            return response_schema.model_validate_json(response.text)

        except Exception as error:
            last_error = error

            logger.warning(
                "Errore Gemini al tentativo %s: %s",
                attempt,
                error,
            )

    raise RuntimeError(
        f"Gemini non ha completato la richiesta: {last_error}"
    )


# ============================================================
# VALIDAZIONE ESTRATTA RICETTA
# ============================================================

def validate_recipe(raw: dict) -> RecipeCandidate:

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
Sei un esperto di cucina e di analisi delle ricette.

Devi estrarre UNA SOLA ricetta completa dalla pagina indicata.

Titolo della pagina:
{raw.get("title", "")}

URL:
{raw.get("url", "")}

Contenuto disponibile:
{source_data[:12000]}

ISTRUZIONI IMPORTANTI:

1. Se la pagina contiene un elenco di ricette, una raccolta,
   un articolo generico o non contiene una ricetta completa,
   non inventare ingredienti o istruzioni.
2. Devi individuare una ricetta specifica.
3. Estrai gli ingredienti con quantità e unità di misura.
4. Estrai le istruzioni di preparazione nell'ordine corretto.
5. Mantieni le quantità originali quando disponibili.
6. Se mancano ingredienti o istruzioni sufficienti,
   non considerare valida la ricetta.
7. Non inventare tempi o dosi.
8. Scrivi in italiano.

Restituisci una struttura RecipeCandidate.
"""

    recipe = ai_call(prompt, RecipeCandidate)

    if len(recipe.ingredients) < 2:
        raise ValueError("Ricetta senza ingredienti sufficienti.")

    if len(recipe.instructions) < 2:
        raise ValueError("Ricetta senza istruzioni sufficienti.")

    if not recipe.title.strip():
        raise ValueError("Titolo della ricetta mancante.")

    recipe.source_url = raw.get("url", "")

    return recipe


# ============================================================
# ADATTAMENTO AL CECOTEC MAMBO
# ============================================================

def adapt_to_mambo(recipe: RecipeCandidate) -> MamboRecipe:

    recipe_json = recipe.model_dump_json(
        indent=2,
    )

    prompt = f"""
Sei uno chef professionista specializzato nel robot da cucina
Cecotec Mambo.

Devi trasformare la ricetta originale in una ricetta adatta
alla preparazione con Cecotec Mambo.

RICETTA ORIGINALE:
{recipe_json}

REGOLE:

1. Mantieni il più possibile ingredienti e quantità originali.
2. Non inventare ingredienti fondamentali.
3. Suddividi la preparazione in passaggi chiari e numerati.
4. Indica temperatura in gradi Celsius quando necessaria.
5. Indica velocità del Mambo quando necessaria.
6. Indica tempo di lavorazione in minuti o secondi.
7. Specifica l'accessorio da utilizzare:
   - lama MamboMix
   - lama da taglio
   - farfalla
   - cestello
   - vaporiera
   - accessorio appropriato.
8. Non impostare velocità o temperature quando non servono.
9. Evita impostazioni pericolose o incompatibili con il robot.
10. Se una fase richiede forno, padella o frigorifero,
    indicalo chiaramente.
11. Scrivi in italiano semplice e preciso.
12. Non dichiarare che una ricetta è stata testata se non lo è.
13. Specifica sempre il numero di porzioni.

Crea una ricetta completa e realmente utilizzabile.
Restituisci una struttura MamboRecipe.
"""

    adapted = ai_call(prompt, MamboRecipe)

    if not adapted.ingredients:
        raise ValueError("Adattamento senza ingredienti.")

    if not adapted.mambo_steps:
        raise ValueError("Adattamento senza passaggi Mambo.")

    return adapted


# ============================================================
# CREAZIONE TESTO ARTICOLO
# ============================================================

def create_blog_article(recipe: MamboRecipe) -> BlogArticle:

    prompt = f"""
Sei un redattore esperto di un blog italiano dedicato
alle ricette con Cecotec Mambo.

Crea i testi editoriali per un articolo originale.

RICETTA:
{recipe.model_dump_json(indent=2)}

REQUISITI:

- Titolo accattivante ma non ingannevole.
- Sottotitolo descrittivo.
- Introduzione naturale e coinvolgente.
- Conclusione utile al lettore.
- Descrizione SEO di massimo 155 caratteri.
- Non dichiarare che la ricetta è stata testata.
- Non inventare proprietà salutistiche.
- Non utilizzare frasi pubblicitarie esagerate.
- Scrivi in italiano corretto e naturale.

Restituisci BlogArticle.
"""

    return ai_call(prompt, BlogArticle)


# ============================================================
# CONTROLLO QUALITÀ
# ============================================================

def quality_check(
    recipe: MamboRecipe,
    article: BlogArticle,
) -> QCReport:

    prompt = f"""
Sei un revisore editoriale e tecnico specializzato
in ricette per robot da cucina Cecotec Mambo.

Controlla questa ricetta e il relativo articolo.

RICETTA:
{recipe.model_dump_json(indent=2)}

ARTICOLO:
{article.model_dump_json(indent=2)}

Valuta:

1. Completezza degli ingredienti.
2. Chiarezza dei passaggi.
3. Coerenza tra ingredienti e preparazione.
4. Utilizzabilità delle istruzioni sul Mambo.
5. Presenza di tempi e temperature sensati.
6. Qualità e leggibilità del testo.
7. Eventuali informazioni inventate o contraddittorie.

Assegna un punteggio da 0 a 100.

Approva soltanto se:
- il punteggio è almeno 70;
- non ci sono problemi gravi;
- la ricetta è sufficientemente completa.

Restituisci QCReport.
"""

    return ai_call(prompt, QCReport)


# ============================================================
# GENERAZIONE ARTICOLO MARKDOWN
# ============================================================

def write_article(
    recipe: MamboRecipe,
    article: BlogArticle,
    source_url: str,
) -> Path:

    POSTS_DIR.mkdir(parents=True, exist_ok=True)

    today = datetime.now().strftime("%Y-%m-%d")
    slug = safe_slug(recipe.title)

    filename = f"{today}-{slug}.md"
    filepath = POSTS_DIR / filename

    ingredients_md = ""

    for ingredient in recipe.ingredients:
        quantity = ingredient.quantity.strip()
        notes = ingredient.notes.strip()

        line = f"- **{quantity}** {ingredient.name}".strip()

        if notes:
            line += f" ({notes})"

        ingredients_md += line + "\n"

    steps_md = ""

    for step in recipe.mambo_steps:

        steps_md += f"\n### Passaggio {step.step}\n\n"
        steps_md += step.description + "\n\n"

        details = []

        if step.time:
            details.append(f"**Tempo:** {step.time}")

        if step.temperature:
            details.append(f"**Temperatura:** {step.temperature}")

        if step.speed:
            details.append(f"**Velocità:** {step.speed}")

        if step.accessory:
            details.append(f"**Accessorio:** {step.accessory}")

        if details:
            steps_md += " | ".join(details) + "\n\n"

        if step.notes:
            steps_md += f"*Nota: {step.notes}*\n\n"

    tips_md = ""

    for tip in recipe.tips:
        tips_md += f"- {tip}\n"

    categories = recipe.categories or ["Ricette Mambo"]

    front_matter = {
        "layout": "post",
        "title": recipe.title,
        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "categories": categories,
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

<small>Ricetta adattata per Cecotec Mambo. Le impostazioni indicate
sono una guida di preparazione e possono richiedere piccoli
aggiustamenti in base agli ingredienti e al modello utilizzato.</small>

<small>Fonte della ricetta originale:
[Consulta la fonte]({source_url})</small>
"""

    filepath.write_text(
        content,
        encoding="utf-8",
    )

    logger.info("Articolo creato: %s", filepath)

    return filepath


# ============================================================
# PUBBLICAZIONE
# ============================================================

def publish(filepath: Path) -> bool:

    if not filepath.exists():
        logger.error("File articolo non trovato.")
        return False

    if filepath.stat().st_size < 500:
        logger.error("Articolo troppo breve: pubblicazione annullata.")
        return False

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

    candidates = scout(
        history,
        max_candidates=MAX_CANDIDATES,
    )

    if not candidates:
        logger.warning("Nessun candidato trovato nei feed RSS.")
        return

    for index, raw in enumerate(candidates, start=1):

        logger.info("----------------------------------------")
        logger.info(
            "CANDIDATO %s/%s: %s",
            index,
            len(candidates),
            raw.get("title", "Senza titolo"),
        )

        try:
            logger.info("Fase 1: validazione ricetta...")

            recipe = validate_recipe(raw)

            logger.info(
                "Ricetta valida: %s",
                recipe.title,
            )

            logger.info("Fase 2: adattamento al Mambo...")

            mambo_recipe = adapt_to_mambo(recipe)

            logger.info("Fase 3: creazione articolo...")

            article = create_blog_article(mambo_recipe)

            logger.info("Fase 4: controllo qualità...")

            report = quality_check(
                mambo_recipe,
                article,
            )

            logger.info(
                "Controllo qualità: %s/100",
                report.score,
            )

            if not report.approved:
                logger.warning(
                    "Candidato non approvato. Problemi: %s",
                    report.problems,
                )
                continue

            logger.info("Fase 5: generazione articolo...")

            filepath = write_article(
                mambo_recipe,
                article,
                raw["url"],
            )

            if not publish(filepath):
                logger.warning("Pubblicazione non riuscita.")
                continue

            history.add(raw["url"])
            save_history(history)

            logger.info("========================================")
            logger.info("RICETTA PUBBLICATA CON SUCCESSO!")
            logger.info("Titolo: %s", mambo_recipe.title)
            logger.info("File: %s", filepath)
            logger.info("Fonte: %s", raw["url"])
            logger.info("========================================")

            return

        except Exception as error:

            logger.exception(
                "Candidato scartato: %s",
                error,
            )

            logger.info(
                "Passo al candidato successivo..."
            )

            continue

    logger.warning("Nessuna ricetta valida pubblicata in questa esecuzione.")


# ============================================================
# AVVIO
# ============================================================

if __name__ == "__main__":

    try:
        run_pipeline()

    except Exception:
        logger.exception("ERRORE FATALE NELLA PIPELINE")
        raise
