import os
import json
import random
import feedparser
import requests
from bs4 import BeautifulSoup
from datetime import datetime
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

# Configurazione Client Gemini (legge GEMINI_API_KEY dalle variabili d'ambiente)
client = genai.Client()
MODEL_ID = "gemini-2.5-flash"

# Whitelist di Feed RSS di fonti culinarie certificate
RSS_FEEDS = [
    {"name": "BBC Good Food", "url": "https://www.bbcgoodfood.com/feed"},
    {"name": "Serious Eats", "url": "https://feeds.feedburner.com/seriouseats/recipes"},
    {"name": "RecipeTin Eats", "url": "https://www.recipetineats.com/feed/"},
    {"name": "GialloZafferano", "url": "https://www.giallozafferano.it/rss/ricette.xml"},
    {"name": "Saveur", "url": "https://www.saveur.com/feed/"}
]

HISTORY_FILE = "data/published_urls.json"
POSTS_DIR = "_posts"

# --- SCHEMI DATI STRUTTURATI (Garantiscono output pulito tra gli agenti) ---

class MamboStep(BaseModel):
    step_number: int
    action_description: str = Field(description="Spiegazione chiara del passaggio in italiano")
    accessory: str = Field(description="Accessorio Mambo Chef: Lame, Cucchiaio MamboMix, Farfalla, Cestello, Vaporiera o Nessuno")
    time: str = Field(description="Tempo impostato, es. '5 min' o '30 sec'")
    speed: str = Field(description="Velocità (es. 'Vel. 1', 'Vel. 0', 'Vel. 6-8 progressiva')")
    temperature: str = Field(description="Temperatura (es. '100°C', '120°C', '37°C' o '0°C / Nessuna')")
    heat_power: str = Field(description="Potenza calorica da 1 a 10 (es. 'Potenza 6' o '0')")

class MamboRecipeConversion(BaseModel):
    italian_title: str
    country_of_origin: str
    continent: str
    prep_time_total: str
    difficulty: str = Field(description="Facile, Media o Difficile")
    servings: str
    main_accessory: str
    ingredients_italian: list[str]
    mambo_steps: list[MamboStep]
    chef_tips: str = Field(description="Consigli pratici specifici per la riuscita nel Mambo Chef")

class BlogArticle(BaseModel):
    seo_title: str
    slug: str = Field(description="Slug URL friendly, es. pollo-tikka-masala-mambo-chef")
    meta_description: str
    tags: list[str]
    markdown_body: str = Field(description="Corpo completo dell'articolo in Markdown (escluso il front-matter YAML)")


# --- AGENTE 1: SCOUT & EXTRACTOR ---
def agent_1_scout_recipe() -> dict | None:
    print("🕵️ [Agente 1 - Scout] Ricerca nuova ricetta da fonti certificate...")
    os.makedirs("data", exist_ok=True)
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            published_urls = set(json.load(f))
    else:
        published_urls = set()

    random.shuffle(RSS_FEEDS)

    for source in RSS_FEEDS:
        try:
            feed = feedparser.parse(source["url"])
            for entry in feed.entries[:10]:
                url = entry.link
                if url in published_urls:
                    continue

                # Scarica la pagina per estrarre il contenuto completo
                headers = {"User-Agent": "Mozilla/5.0 (compatible; MamboRecipeBot/1.0)"}
                resp = requests.get(url, headers=headers, timeout=15)
                if resp.status_code != 200:
                    continue

                soup = BeautifulSoup(resp.text, "html.parser")
                for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
                    tag.decompose()

                clean_text = " ".join(soup.get_text(separator=" ").split())[:12000]

                # Verifica rapida che sia effettivamente una ricetta cucinabile
                if len(clean_text) > 800:
                    print(f"✅ Trovata ricetta da {source['name']}: {entry.title}")
                    return {
                        "source_name": source["name"],
                        "source_url": url,
                        "original_title": entry.title,
                        "raw_text": clean_text
                    }
        except Exception as e:
            print(f"⚠️ Errore lettura feed {source['name']}: {e}")

    return None


# --- AGENTE 2: MAMBO CHEF ENGINEER ---
def agent_2_mambo_adapter(raw_recipe: dict) -> MamboRecipeConversion:
    print("⚙️ [Agente 2 - Mambo Engineer] Conversione tecnica nei parametri Cecotec Mambo Chef...")

    prompt = f"""
    Sei un esperto ingegnere culinario specializzato esclusivamente nel robot da cucina Cecotec Mambo Chef.
    Analizza il testo estratto da una fonte culinaria certificata ({raw_recipe['source_name']}) e converti la ricetta 
    in una procedura precisa, sicura e testata per il Cecotec Mambo Chef.

    REGOLE TECNICHE MAMBO CHEF:
    - Accessori disponibili: 'Lame' (tritare, frullare, polverizzare), 'Cucchiaio MamboMix' (mescolare delicatamente senza tagliare, risotti, stufati, impasti), 'Farfalla' (montare panna/albumi, emulsioni), 'Cestello' (cottura in immersione, filtraggio), 'Vaporiera' (cottura a vapore su due livelli).
    - Temperatura: da 37°C a 120°C (soffritto standard a 110°C-120°C, bollore a 100°C, lievitazione a 37°C).
    - Potenza calorica: scala da 1 a 10 (regola sempre la potenza calorica in modo coerente con la temperatura per evitare che il cibo si attacchi sul fondo, es. soffritto: 120°C, Potenza 7-8; cottura lenta/risotti: 100°C, Potenza 5-6).
    - Velocità: da 0 (cottura statica senza movimento) a 10 (turbo/polverizzazione). Con il Cucchiaio MamboMix usa massimo Vel. 1 o 2. Con la Farfalla massimo Vel. 4.
    - Traduci tutte le unità di misura anglosassoni (cups, oz, °F) nel sistema metrico decimale (grammi, ml, °C).

    TESTO FONTE ORIGINALE:
    Titolo: {raw_recipe['original_title']}
    Contenuto: {raw_recipe['raw_text']}
    """

    response = client.models.generate_content(
        model=MODEL_ID,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=MamboRecipeConversion,
            temperature=0.2
        )
    )
    return MamboRecipeConversion.model_validate_json(response.text)


# --- AGENTE 3: FOOD BLOGGER & SEO EDITOR ---
def agent_3_blog_writer(conversion: MamboRecipeConversion, raw_recipe: dict) -> BlogArticle:
    print("✍️ [Agente 3 - Food Blogger] Stesura articolo in italiano ottimizzato SEO...")

    prompt = f"""
    Sei un food blogger italiano appassionato di cucina internazionale e tecnologia in cucina.
    Scrivi un articolo coinvolgente, chiaro e ben formattato in Markdown per un blog dedicato alle ricette dal mondo 
    realizzate con il Cecotec Mambo Chef.

    STRUTTURA OBBLIGATORIA DELL'ARTICOLO (in Markdown):
    1. Introduzione narrativa: origine geografica e curiosità culturale sul piatto ({conversion.country_of_origin}).
    2. Box riepilogativo (tempo totale, difficoltà, porzioni, accessorio principale Mambo).
    3. Lista puntate degli ingredienti con dosi metriche precise.
    4. Procedimento passo-passo per Cecotec Mambo Chef: per ogni step evidenzia in grassetto i parametri esatti 
       (es. **[Accessorio | Tempo | Vel. X | XX°C | Potenza X]**).
    5. Consigli dello Chef & Varianti per personalizzare il piatto.
    6. Nota di trasparenza finale con link esplicito alla fonte certificata: 
       *Ricetta ispirata e adattata per Cecotec Mambo Chef dalla fonte originale di [{raw_recipe['source_name']}]({raw_recipe['source_url']}).*

    DATI TECNICI CONVERTITI:
    {conversion.model_dump_json(indent=2)}
    """

    response = client.models.generate_content(
        model=MODEL_ID,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=BlogArticle,
            temperature=0.6
        )
    )
    return BlogArticle.model_validate_json(response.text)


# --- ORCHESTRATORE & PUBLISHER ---
def run_pipeline():
    raw_recipe = agent_1_scout_recipe()
    if not raw_recipe:
        print("❌ Nessuna nuova ricetta trovata oggi.")
        return

    conversion = agent_2_mambo_adapter(raw_recipe)
    article = agent_3_blog_writer(conversion, raw_recipe)

    # Salvataggio file Markdown per il blog
    os.makedirs(POSTS_DIR, exist_ok=True)
    today_str = datetime.now().strftime("%Y-%m-%d")
    filename = f"{POSTS_DIR}/{today_str}-{article.slug}.md"

    front_matter = f"""---
layout: post
title: "{article.seo_title.replace('"', "'")}"
date: {today_str}
country: "{conversion.country_of_origin}"
continent: "{conversion.continent}"
accessory: "{conversion.main_accessory}"
difficulty: "{conversion.difficulty}"
prep_time: "{conversion.prep_time_total}"
description: "{article.meta_description.replace('"', "'")}"
tags: {json.dumps(article.tags, ensure_ascii=False)}
source_name: "{raw_recipe['source_name']}"
source_url: "{raw_recipe['source_url']}"
---

{article.markdown_body}
"""

    with open(filename, "w", encoding="utf-8") as f:
        f.write(front_matter)

    # Aggiorna storico URL pubblicati
    published_urls = []
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            published_urls = json.load(f)
    published_urls.append(raw_recipe["source_url"])
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(published_urls, f, indent=2)

    print(f"🎉 Articolo pubblicato con successo in: {filename}")


if __name__ == "__main__":
    run_pipeline()
