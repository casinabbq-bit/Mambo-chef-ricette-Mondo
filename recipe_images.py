import re
import time
import requests
import yaml
import unicodedata

from pathlib import Path
from urllib.parse import urlparse, unquote
from bs4 import BeautifulSoup


# ==========================================
# CONFIGURAZIONE
# ==========================================

POSTS_DIR = Path("_posts")
IMAGES_DIR = Path("assets/recipes")

API_URL = "https://commons.wikimedia.org/w/api.php"

MAX_POSTS = 25
MAX_IMAGE_SIZE = 5_000_000

HEADERS = {
    "User-Agent": (
        "MamboChefRecipes/2.0 "
        "(https://github.com/casinabbq-bit/"
        "Mambo-chef-ricette-Mondo)"
    )
}

STOP_WORDS = {
    "recipe", "recipes", "ricetta", "ricette",
    "cecotec", "mambo", "with", "and", "the",
    "della", "delle", "dello", "con", "alla",
    "alle", "allo", "per", "food", "saveur",
    "html", "php", "come", "fare", "style"
}

VALID_LICENSES = (
    "CC BY ",
    "CC BY-SA ",
    "CC0"
)

VALID_MIME_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png"
}


# ==========================================
# PULIZIA DEL TESTO
# ==========================================

def clean_text(value):

    return BeautifulSoup(
        str(value or ""),
        "html.parser"
    ).get_text(" ", strip=True)


def words(value):

    value = unicodedata.normalize(
        "NFKD",
        str(value or "")
    )

    value = value.encode(
        "ascii",
        "ignore"
    ).decode()

    return {
        word
        for word in re.findall(
            r"[a-z]+",
            value.lower()
        )
        if len(word) > 2
        and word not in STOP_WORDS
    }


# ==========================================
# GENERAZIONE PAROLE CHIAVE
# ==========================================

def build_queries(metadata):

    title = str(metadata.get("title", ""))
    source_url = str(metadata.get("source_url", ""))

    slug = unquote(
        urlparse(source_url)
        .path.rstrip("/")
        .split("/")[-1]
    )

    queries = [
        str(metadata.get("image_query", "")),
        " ".join(sorted(words(slug))),
        " ".join(sorted(words(title)))
    ]

    title_lower = title.lower()

    # Ricerca specifica per cotolette di funghi

    if (
        "funghi" in title_lower
        and "cotolette" in title_lower
    ):

        queries.extend([
            "breaded mushrooms",
            "fried breaded mushrooms",
            "portobello mushrooms"
        ])

    # Elimina ricerche vuote e duplicate

    return list(
        dict.fromkeys(
            query.strip()
            for query in queries
            if query.strip()
        )
    )


# ==========================================
# RICERCA IMMAGINI WIKIMEDIA COMMONS
# ==========================================

def search_image(query):

    print(f"  Ricerca Wikimedia: {query}")

    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": 6,
        "gsrlimit": 20,
        "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata",
        "iiurlwidth": 1000,
        "format": "json"
    }

    result = None
    for attempt, wait in enumerate((0, 10, 30, 60)):
        if wait:
            print(f"  API Wikimedia occupata: riprovo tra {wait} secondi")
            time.sleep(wait)
        response = requests.get(
            API_URL,
            params=params,
            headers=HEADERS,
            timeout=30
        )
        if response.status_code == 429:
            continue
        response.raise_for_status()
        result = response.json()
        error = result.get("error", {})
        if "error" in result and "too many" in str(error).lower():
            result = None
            continue
        break

    if not result:
        print("  Errore API Wikimedia: Too Many Requests (dopo i tentativi)")
        return None

    if "error" in result:

        print(
            "  Errore API Wikimedia:",
            result["error"]
        )

        return None

    pages = result.get(
        "query", {}
    ).get("pages", {})

    print(
        f"  Risultati ricevuti: {len(pages)}"
    )

    required = words(query)

    if not required:
        return None

    candidates = []

    for page in pages.values():

        title = page.get("title", "")

        info_list = page.get(
            "imageinfo",
            []
        )

        if not info_list:
            continue

        info = info_list[0]

        mime = info.get("mime", "")

        if mime not in VALID_MIME_TYPES:
            continue

        metadata = info.get(
            "extmetadata",
            {}
        )

        def field(name):

            return clean_text(
                metadata.get(
                    name, {}
                ).get("value", "")
            )

        license_name = field(
            "LicenseShortName"
        )

        license_url = field(
            "LicenseUrl"
        )

        author = field("Artist")

        description = field(
            "ImageDescription"
        )

        # Verifica licenza

        if not license_name.startswith(
            VALID_LICENSES
        ):
            continue

        if not author or not license_url:
            continue

        if field("Restrictions"):
            continue

        # Verifica pertinenza

        title_words = words(title)

        description_words = words(
            description
        )

        searchable_words = (
            title_words |
            description_words
        )

        matched = required.intersection(
            searchable_words
        )

        relevance = len(matched) / len(required)

        # Almeno il 60% delle parole della ricerca deve essere
        # presente nel titolo o nella descrizione: con query lunghe
        # richiedere il 100% scarta foto pertinenti.

        if relevance < 0.6 or len(matched) < 2:
            continue

        image_url = (
            info.get("thumburl")
            or info.get("url")
        )

        source_url = info.get(
            "descriptionurl"
        )

        if not image_url or not source_url:
            continue

        # Preferenza per le corrispondenze
        # nel titolo della fotografia.

        score = len(
            required.intersection(title_words)
        )

        candidates.append({
            "url": image_url,
            "title": title,
            "author": author,
            "license": license_name,
            "license_url": license_url,
            "source": source_url,
            "score": score
        })

    if not candidates:

        print(
            "  Nessuna immagine supera "
            "i controlli."
        )

        return None

    candidates.sort(
        key=lambda item: item["score"],
        reverse=True
    )

    selected = candidates[0]

    print(
        f"  Immagine selezionata: "
        f"{selected['title']}"
    )

    print(
        f"  Licenza: "
        f"{selected['license']}"
    )

    return selected


# ==========================================
# DOWNLOAD DELLA FOTOGRAFIA
# ==========================================

def download_image(image, filepath):

    response = requests.get(
        image["url"],
        headers=HEADERS,
        timeout=45,
        stream=True
    )

    with response:

        response.raise_for_status()

        mime = response.headers.get(
            "Content-Type", ""
        ).split(";")[0].strip().lower()

        if mime not in VALID_MIME_TYPES:

            print(
                f"  Formato non supportato: "
                f"{mime}"
            )

            return None

        content = bytearray()

        for chunk in response.iter_content(
            chunk_size=65536
        ):

            content.extend(chunk)

            if len(content) > MAX_IMAGE_SIZE:

                print(
                    "  Immagine troppo grande."
                )

                return None

    if not content:
        return None

    IMAGES_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    filename = (
        filepath.stem
        + VALID_MIME_TYPES[mime]
    )

    image_path = IMAGES_DIR / filename

    image_path.write_bytes(content)

    return image_path


# ==========================================
# ELABORAZIONE SINGOLA RICETTA
# ==========================================

def process_post(filepath):

    content = filepath.read_text(
        encoding="utf-8-sig"
    )

    match = re.match(
        r"\A---[ \t]*\r?\n"
        r"(.*?)"
        r"\r?\n---[ \t]*"
        r"(?:\r?\n|$)",
        content,
        flags=re.DOTALL
    )

    if not match:

        print(
            f"Front matter non valido: "
            f"{filepath.name}"
        )

        return False

    metadata = yaml.safe_load(
        match.group(1)
    ) or {}

    if not isinstance(metadata, dict):
        return False

    body = content[match.end():]

    # Salta le ricette che hanno gia una foto

    if metadata.get("image"):

        print(
            f"Immagine gia presente: "
            f"{filepath.name}"
        )

        return False

    title = str(
        metadata.get("title", "")
    )

    if not title:
        return False

    print("")
    print("=" * 50)
    print(f"Ricerca fotografia: {title}")
    print("=" * 50)

    queries = build_queries(metadata)

    image = None

    for query in queries:

        try:

            image = search_image(query)

            if image:
                break

        except requests.RequestException as error:

            print(
                f"  Errore di connessione: "
                f"{error}"
            )

    if not image:

        print(
            "Nessuna fotografia compatibile "
            "trovata."
        )

        return False

    image_path = download_image(
        image,
        filepath
    )

    if not image_path:
        return False

    # Metadati della fotografia

    metadata["image"] = (
        "/" + image_path.as_posix()
    )

    metadata["image_title"] = image["title"]

    metadata["image_credit"] = image["author"]

    metadata["image_license"] = image["license"]

    metadata["image_license_url"] = (
        image["license_url"]
    )

    metadata["image_source"] = image["source"]

    metadata["image_illustrative"] = True

    # Aggiornamento articolo Jekyll

    new_content = (
        "---\n"
        + yaml.safe_dump(
            metadata,
            allow_unicode=True,
            sort_keys=False
        )
        + "---\n"
        + body
    )

    filepath.write_text(
        new_content,
        encoding="utf-8"
    )

    print("")
    print(
        f"Fotografia salvata: {image_path}"
    )

    print(
        f"Autore: {image['author']}"
    )

    print(
        f"Licenza: {image['license']}"
    )

    return True


# ==========================================
# AVVIO PRINCIPALE
# ==========================================

def main():

    print("=" * 50)
    print("MAMBO CHEF - RICERCA FOTOGRAFIE")
    print("Versione 2.0")
    print("=" * 50)

    POSTS_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    IMAGES_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    posts = sorted(
        POSTS_DIR.glob("*.md"),
        reverse=True
    )

    print(
        f"Ricette presenti: {len(posts)}"
    )

    processed = 0
    downloaded = 0

    for post in posts:

        if processed >= MAX_POSTS:
            break

        try:

            content = post.read_text(
                encoding="utf-8-sig"
            )

            match = re.match(
                r"\A---[ \t]*\r?\n"
                r"(.*?)"
                r"\r?\n---[ \t]*"
                r"(?:\r?\n|$)",
                content,
                flags=re.DOTALL
            )

            if not match:
                continue

            metadata = yaml.safe_load(
                match.group(1)
            ) or {}

            if not isinstance(metadata, dict):
                continue

            if metadata.get("image"):
                continue

            processed += 1
            time.sleep(2)

            if process_post(post):

                downloaded += 1

        except Exception as error:

            print(
                f"Errore elaborazione "
                f"{post.name}: {error}"
            )

    print("")
    print("=" * 50)
    print("RIEPILOGO FINALE")
    print("=" * 50)

    print(
        f"Ricette analizzate: {processed}"
    )

    print(
        f"Fotografie scaricate: {downloaded}"
    )

    print("Richieste Gemini: 0")

    print(
        "Ricerca immagini completata."
    )

    print("=" * 50)


if __name__ == "__main__":
    main()
