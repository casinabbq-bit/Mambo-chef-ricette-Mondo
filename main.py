
import os
import json
import re
import time
import logging
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional

import feedparser
import requests
import yaml
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

# ---------------- CONFIG ----------------

MODEL_ID = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview") 
API_KEY = os.getenv("GEMINI_API_KEY")

if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY non impostata nell'ambiente.")

client = genai.Client(api_key=API_KEY)

HISTORY_FILE = Path("data/published_urls.json")
POSTS_DIR = Path("_posts")
LOG_DIR = Path("logs")

LOG_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(
            LOG_DIR / "workflow.log",
            encoding="utf-8"
        )
    ]
)

log = logging.getLogger("mambo-ai")

RSS_FEEDS = [
    {
        "name": "BBC Good Food",
        "url": "https://www.bbcgoodfood.com/feed"
    },
    {
        "name": "Serious Eats",
        "url": "https://feeds.feedburner.com/seriouseats/recipes"
    },
    {
        "name": "RecipeTin Eats",
        "url": "https://www.recipetineats.com/feed/"
    },
    {
        "name": "GialloZafferano",
        "url": "https://www.giallozafferano.it/rss/ricette.xml"
    },
    {
        "name": "Saveur",
        "url": "https://www.saveur.com/feed/"
    }
]

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; MamboRecipesAI/2.0)"
}

MAX_RETRIES = int(os.getenv("AI_MAX_RETRIES", "3"))


# ---------------- SCHEMAS ----------------

class RecipeCandidate(BaseModel):
    is_recipe: bool
    title: str
    ingredients: list[str] = Field(default_factory=list)
    instructions_summary: list[str] = Field(default_factory=list)
    servings: Optional[str] = None
    prep_time: Optional[str] = None
    cook_time: Optional[str] = None
    notes: str = ""


class MamboStep(BaseModel):
    step_number: int
    action_description: str
    accessory: str
    time: str
    speed: str
    temperature: str
    heat_power: str


class MamboRecipe(BaseModel):
    italian_title: str
    country_of_origin: str
    continent: str
    prep_time_total: str
    difficulty: str
    servings: str
    main_accessory: str
    ingredients_italian: list[str]
    mambo_steps: list[MamboStep]
    chef_tips: str
    safety_notes: str = ""


class BlogArticle(BaseModel):
    seo_title: str
    slug: str
    meta_description: str
    tags: list[str]
    markdown_body: str


class QCReport(BaseModel):
    approved: bool
    issues: list[str] = Field(default_factory=list)
    corrections: list[str] = Field(default_factory=list)
    score: int = Field(ge=0, le=100)


# ---------------- UTILITIES ----------------

def load_history() -> set[str]:

    HISTORY_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    if HISTORY_FILE.exists():

        try:
            data = json.loads(
                HISTORY_FILE.read_text(
                    encoding="utf-8"
                )
            )

            return set(
                data if isinstance(data, list) else []
            )

        except Exception:
            log.exception("Storico illeggibile.")
            raise

    return set()


def save_history(urls: set[str]) -> None:

    HISTORY_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp = HISTORY_FILE.with_suffix(".tmp")

    temp.write_text(
        json.dumps(
            sorted(urls),
            indent=2,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )

    temp.replace(HISTORY_FILE)


def safe_slug(value: str) -> str:

    value = value.lower().strip()

    value = re.sub(
        r"[^\w\s-]",
        "",
        value,
        flags=re.UNICODE
    )

    value = re.sub(
        r"[\s_-]+",
        "-",
        value
    )

    return value.strip("-")[:100] or "ricetta-mambo"


def get_page(url: str) -> str:

    response = requests.get(
        url,
        headers=HTTP_HEADERS,
        timeout=20
    )

    response.raise_for_status()

    return response.text


def extract_recipe_page(html: str) -> str:

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    for tag in soup([
        "script",
        "style",
        "nav",
        "footer",
        "header",
        "aside",
        "noscript"
    ]):
        tag.decompose()

    visible_text = " ".join(
        soup.get_text(
            separator=" ",
            strip=True
        ).split()
    )

    return visible_text[:18000]


def ai_call(
    prompt: str,
    schema: type[BaseModel],
    temperature: float = 0.2
):

    last_error = None

    for attempt in range(
        1,
        MAX_RETRIES + 1
    ):

        try:

            response = client.models.generate_content(
                model=MODEL_ID,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                    temperature=temperature,
                ),
            )

            parsed = getattr(
                response,
                "parsed",
                None
            )

            if parsed is not None:

                if isinstance(parsed, schema):
                    return parsed

                return schema.model_validate(parsed)

            if response.text:

                return schema.model_validate_json(
                    response.text
                )

            raise RuntimeError(
                "Risposta Gemini vuota."
            )

        except Exception as e:

            last_error = e

            log.warning(
                "Chiamata AI fallita (%s/%s): %s",
                attempt,
                MAX_RETRIES,
                e
            )

            if attempt < MAX_RETRIES:

                time.sleep(
                    2 ** attempt
                )

    raise RuntimeError(
        f"Gemini non ha risposto correttamente "
        f"dopo {MAX_RETRIES} tentativi: {last_error}"
    )


# ---------------- AGENT 1: SCOUT ----------------

def scout(history: set[str]) -> Optional[dict]:

    log.info("Scout: ricerca feed RSS.")

    feeds = RSS_FEEDS[:]

    import random
    random.shuffle(feeds)

    for source in feeds:

        try:

            feed = feedparser.parse(
                source["url"]
            )

            if getattr(feed, "bozo", False):

                log.warning(
                    "Feed potenzialmente malformato: %s",
                    source["name"]
                )

            for entry in feed.entries[:15]:

                url = getattr(
                    entry,
                    "link",
                    None
                )

                if not url or url in history:
                    continue

                try:

                    html = get_page(url)

                    content = extract_recipe_page(
                        html
                    )

                    if len(content) < 500:
                        continue

                    return {
                        "source_name": source["name"],
                        "source_url": url,
                        "original_title": getattr(
                            entry,
                            "title",
                            "Ricetta"
                        ),
                        "raw_text": content,
                    }

                except Exception as e:

                    log.warning(
                        "Pagina non scaricabile (%s): %s",
                        url,
                        e
                    )

        except Exception:

            log.exception(
                "Errore feed %s",
                source["name"]
            )

    return None


# ---------------- AGENT 2: VALIDATOR ----------------

def validate_recipe(raw: dict) -> RecipeCandidate:

    prompt = f"""
Sei un estrattore di ricette.

Usa SOLO il contenuto fornito.

Estrai ingredienti, quantità e istruzioni
se presenti.

Non inventare quantità o passaggi.

Se il testo non contiene una ricetta completa
e cucinabile, is_recipe=false.

Se mancano informazioni, segnala in notes
e lascia i campi incompleti.

Titolo RSS:
{raw['original_title']}

Fonte:
{raw['source_name']}

Testo pagina:
{raw['raw_text']}
"""

    candidate = ai_call(
        prompt,
        RecipeCandidate,
        0.1
    )

    if (
        not candidate.is_recipe
        or not candidate.ingredients
        or not candidate.instructions_summary
    ):

        raise ValueError(
            "Ricetta incompleta/non valida: "
            + candidate.notes
        )

    return candidate


# ---------------- AGENT 3: MAMBO ENGINEER ----------------

def adapt_to_mambo(
    candidate: RecipeCandidate,
    raw: dict
) -> MamboRecipe:

    prompt = f"""
Sei un adattatore culinario esperto
per Cecotec Mambo Chef.

Adatta questa ricetta senza inventare
ingredienti o quantità sostanziali.

Se una conversione è incerta,
dichiarala nei consigli.

Le impostazioni del robot sono suggerimenti
da verificare sul modello specifico
e sul manuale.

Non dichiarare la ricetta testata.

ACCESSORI:
Lame, Cucchiaio MamboMix, Farfalla,
Cestello, Vaporiera, Nessuno.

MamboMix:
velocità max 1-2.

Farfalla:
velocità max 4.

Evita velocità elevate con liquidi caldi.

Potenza calorica 0-10.

Temperature:
0/Nessuna, 37, 100, 110, 120°C.

Evita di proporre cotture a vuoto
o parametri incoerenti.

Unità metriche:
grammi e ml.

Tempi e velocità devono essere chiari.

Ogni step deve contenere:
accessorio, tempo, velocità,
temperatura e potenza.

Fonte:
{raw['source_name']}

URL:
{raw['source_url']}

Ricetta estratta:

{candidate.model_dump_json(indent=2)}
"""

    return ai_call(
        prompt,
        MamboRecipe,
        0.2
    )


# ---------------- AGENT 4: BLOG WRITER ----------------

def write_article(
    recipe: MamboRecipe,
    raw: dict
) -> BlogArticle:

    prompt = f"""
Scrivi in italiano un articolo Markdown
originale per un blog di ricette
internazionali adattate al Cecotec Mambo.

Non copiare frasi dalla fonte.

Non affermare che la ricetta è stata testata
se non lo è.

Se non conosci con certezza origine o storia,
esprimiti con cautela e non inventare aneddoti.

STRUTTURA:

1. Introduzione e contesto culturale prudente.

2. Box riepilogo:
   tempo, difficoltà, porzioni, accessorio.

3. Ingredienti metrico-decimali.

4. Procedimento numerato.

5. Parametri Mambo in grassetto:

   [Accessorio | tempo | velocità |
   temperatura | potenza]

6. Consigli e varianti.

7. Nota finale con link alla fonte:

   Ricetta ispirata e adattata dalla fonte
   [nome](URL).

SEO title massimo 65 caratteri.

Slug URL friendly.

Meta description massimo 160 caratteri.

DATI ADATTATI:

{recipe.model_dump_json(indent=2)}

Fonte:
{raw['source_name']}

URL:
{raw['source_url']}
"""

    return ai_call(
        prompt,
        BlogArticle,
        0.6
    )


# ---------------- AGENT 5: QUALITY CONTROL ----------------

def quality_check(
    recipe: MamboRecipe,
    article: BlogArticle,
    raw: dict
) -> QCReport:

    prompt = f"""
Controlla articolo e procedura robotica.

Cerca:

- Contraddizioni tra ingredienti e passaggi.
- Dosi mancanti.
- Impostazioni Mambo incoerenti.
- Rischio di ustioni o schizzi.
- Accessori incompatibili.
- Affermazioni di ricetta testata.
- Copia di frasi dalla fonte.
- Link fonte assente.
- Titolo, meta description o slug troppo lunghi.

Non certificare la sicurezza.

Segnala le impostazioni da verificare
nel manuale del modello.

Se trovi problemi sostanziali,
approved=false.

Score da 0 a 100.

RICETTA:

{recipe.model_dump_json(indent=2)}

ARTICOLO:

{article.model_dump_json(indent=2)}

URL fonte:

{raw['source_url']}
"""

    return ai_call(
        prompt,
        QCReport,
        0.1
    )


# ---------------- AGENT 6: PUBLISHER ----------------

def publish(
    recipe: MamboRecipe,
    article: BlogArticle,
    raw: dict,
    qc: QCReport
) -> Path:

    POSTS_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    today = datetime.now().astimezone().strftime(
        "%Y-%m-%d"
    )

    slug = safe_slug(
        article.slug
    )

    path = POSTS_DIR / f"{today}-{slug}.md"

    if path.exists():

        suffix = 2

        while (
            POSTS_DIR /
            f"{today}-{slug}-{suffix}.md"
        ).exists():

            suffix += 1

        path = POSTS_DIR / (
            f"{today}-{slug}-{suffix}.md"
        )

    metadata = {

        "layout": "post",
        "title": article.seo_title,
        "date": today,
        "country": recipe.country_of_origin,
        "continent": recipe.continent,
        "accessory": recipe.main_accessory,
        "difficulty": recipe.difficulty,
        "prep_time": recipe.prep_time_total,
        "description": article.meta_description,
        "tags": article.tags,
        "source_name": raw["source_name"],
        "source_url": raw["source_url"],
        "quality_score": qc.score,
    }

    header = yaml.safe_dump(
        metadata,
        allow_unicode=True,
        sort_keys=False
    )

    content = (
        f"---\n"
        f"{header}"
        f"---\n\n"
        f"{article.markdown_body.rstrip()}\n"
    )

    temp = path.with_suffix(".tmp")

    temp.write_text(
        content,
        encoding="utf-8"
    )

    temp.replace(path)

    return path


# ---------------- ORCHESTRATOR ----------------

def run_pipeline():

    history = load_history()

    raw = scout(history)

    if not raw:

        log.info(
            "Nessuna nuova ricetta individuata."
        )

        return

    log.info(
        "Ricetta candidata: %s | %s",
        raw["original_title"],
        raw["source_url"]
    )

    try:

        candidate = validate_recipe(raw)

        recipe = adapt_to_mambo(
            candidate,
            raw
        )

        article = write_article(
            recipe,
            raw
        )

        qc = quality_check(
            recipe,
            article,
            raw
        )

        if not qc.approved:

            raise RuntimeError(
                f"QC non approvato "
                f"(score {qc.score}): "
                f"{qc.issues} | {qc.corrections}"
            )

        if qc.score < int(
            os.getenv("MIN_QC_SCORE", "75")
        ):

            raise RuntimeError(
                f"QC score troppo basso: {qc.score}"
            )

        output = publish(
            recipe,
            article,
            raw,
            qc
        )

        history.add(
            raw["source_url"]
        )

        save_history(history)

        log.info(
            "Post creato: %s (QC %s/100)",
            output,
            qc.score
        )

    except Exception as e:

        log.error(
            "Workflow fermato per questa ricetta: %s",
            e
        )

        log.error(
            traceback.format_exc()
        )

        # La ricetta non viene registrata
        # nello storico se il workflow fallisce.


if __name__ == "__main__":

    run_pipeline()
