import re
import requests
import yaml
import unicodedata

from pathlib import Path
from urllib.parse import urlparse, unquote
from bs4 import BeautifulSoup

POSTS_DIR = Path("_posts")
IMAGES_DIR = Path("assets/recipes")

API_URL = "https://commons.wikimedia.org/w/api.php"

HEADERS = {
    "User-Agent": (
        "MamboChefRecipes/1.0 "
        "(https://github.com/casinabbq-bit/"
        "Mambo-chef-ricette-Mondo)"
    )
}

STOP_WORDS = {
    "recipe", "recipes", "ricetta", "ricette",
    "cecotec", "mambo", "with", "and", "the",
    "della", "delle", "dello", "con", "alla",
    "alle", "allo", "per", "food", "saveur"
}


def clean_text(value):
    return BeautifulSoup(
        str(value or ""),
        "html.parser"
    ).get_text(" ", strip=True)


def words(value):
    value = unicodedata.normalize("NFKD", value)
    value = value.encode("ascii", "ignore").decode()
    return {
        word for word in re.findall(
            r"[a-z]+", value.lower()
        )
        if len(word) > 2 and word not in STOP_WORDS
    }


def search_image(query):

    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": 6,
        "gsrlimit": 8,
        "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata",
        "iiurlwidth": 1000,
        "format": "json"
    }

    response = requests.get(
        API_URL,
        params=params,
        headers=HEADERS,
        timeout=30
    )

    response.raise_for_status()

    pages = response.json().get(
        "query", {}
    ).get("pages", {})

    required = words(query)

    if not required:
        return None

    for page in pages.values():

        title = page.get("title", "")
        info_list = page.get("imageinfo", [])

        if not info_list:
            continue

        info = info_list[0]

        if info.get("mime") not in [
            "image/jpeg", "image/png"
        ]:
            continue

        if not required.issubset(words(title)):
            continue

        metadata = info.get("extmetadata", {})

        def field(name):
            return clean_text(
                metadata.get(name, {}).get("value", "")
            )

        license_name = field("LicenseShortName")
        license_url = field("LicenseUrl")
        author = field("Artist")

        if not license_name.startswith(
            ("CC BY ", "CC BY-SA ", "CC0")
        ):
            continue

        if not author or not license_url:
            continue

        if field("Restrictions"):
            continue

        image_url = info.get("thumburl") or info.get("url")
        source_url = info.get("descriptionurl")

        if not image_url or not source_url:
            continue

        return {
            "url": image_url,
            "title": title,
            "author": author,
            "license": license_name,
            "license_url": license_url,
            "source": source_url
        }

    return None


def process_post(filepath):

    content = filepath.read_text(encoding="utf-8")
    parts = content.split("---", 2)

    if len(parts) != 3 or parts[0].strip():
        return

    metadata = yaml.safe_load(parts[1]) or {}

    if metadata.get("image"):
        return

    title = str(metadata.get("title", ""))

    if not title:
        return

    source_url = str(metadata.get("source_url", ""))
    slug = unquote(
        urlparse(source_url).path.rstrip("/").split("/")[-1]
    )

    queries = [
        " ".join(sorted(words(slug))),
        " ".join(sorted(words(title)))
    ]

    print(f"Ricerca fotografia: {title}")

    image = None

    for query in dict.fromkeys(queries):

        if not query:
            continue

        image = search_image(query)

        if image:
            break

    if not image:
        print("Nessuna fotografia compatibile trovata.")
        return

    response = requests.get(
        image["url"],
        headers=HEADERS,
        timeout=30
    )

    response.raise_for_status()

    mime = response.headers.get(
        "Content-Type", ""
    ).split(";")[0].strip()

    extensions = {
        "image/jpeg": ".jpg",
        "image/png": ".png"
    }

    if mime not in extensions:
        return

    if len(response.content) > 5000000:
        return

    IMAGES_DIR.mkdir(parents=True, exist_ok=True)

    filename = filepath.stem + extensions[mime]
    image_path = IMAGES_DIR / filename

    image_path.write_bytes(response.content)

    metadata["image"] = "/" + image_path.as_posix()
    metadata["image_title"] = image["title"]
    metadata["image_credit"] = image["author"]
    metadata["image_license"] = image["license"]
    metadata["image_license_url"] = image["license_url"]
    metadata["image_source"] = image["source"]

    new_content = (
        "---\n"
        + yaml.safe_dump(
            metadata,
            allow_unicode=True,
            sort_keys=False
        )
        + "---"
        + parts[2]
    )

    filepath.write_text(new_content, encoding="utf-8")

    print(f"Fotografia salvata: {image_path}")


def main():

    posts = sorted(
        POSTS_DIR.glob("*.md"),
        reverse=True
    )

    for post in posts[:3]:

        try:
            process_post(post)

        except Exception as error:
            print(f"Fotografia non disponibile: {error}")

    print("Ricerca immagini completata.")


if __name__ == "__main__":
    main()
