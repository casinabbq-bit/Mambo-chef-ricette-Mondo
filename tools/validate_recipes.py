#!/usr/bin/env python3
"""Controllo qualità Quaderno Mambo.

Verifica le regole che rendono una ricetta davvero usabile in cucina:
dosi metriche, una categoria principale, porzioni/tempi/difficoltà
strutturati, passaggi con tempo e accessorio, allergeni, conservazione,
sostituzioni e stato di test dichiarato senza ambiguità.

Uso:
    python tools/validate_recipes.py
    python tools/validate_recipes.py --strict-tested   # per un pacchetto a pagamento
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

ALLOWED_CATEGORIES = {
    "Antipasti",
    "Primi",
    "Secondi",
    "Piatti unici",
    "Zuppe e stufati",
    "Contorni e salse",
    "Dolci",
    "Colazione e merenda",
    "Bevande",
    "Preparazioni base",
}
ALLOWED_DIFFICULTY = {"Facile", "Media", "Difficile"}
REQUIRED_FIELDS = [
    "title", "date", "categories", "tags", "description",
    "servings_base", "servings_unit", "total_minutes", "difficulty",
    "tested", "mambo_model", "allergens", "storage", "substitutions",
]
IMPERIAL = re.compile(
    r"\b(?:oz|lbs?|cups?|tbsp|tsp|fl\s*oz|pints?|quarts?|gallons?|"
    r"tazza|tazze|fahrenheit)\b|°\s*F\b",
    re.IGNORECASE,
)


def parse_front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    data: dict[str, object] = {}
    current_list: str | None = None
    for raw in parts[1].splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("- ") and current_list:
            data.setdefault(current_list, []).append(line[2:].strip().strip("'\""))
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if match:
            key, value = match.groups()
            if value == "":
                data[key] = []
                current_list = key
            else:
                data[key] = value.strip().strip("'\"")
                current_list = None
        # Le righe di continuazione YAML (descrizioni su più righe) non
        # servono a questo controllo e vengono ignorate.
    return data, parts[2]


def as_int(value: object) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def validate(path: Path, strict_tested: bool) -> tuple[list[str], list[str], dict]:
    text = path.read_text(encoding="utf-8")
    fm, body = parse_front_matter(text)
    errors: list[str] = []
    warnings: list[str] = []

    for field in REQUIRED_FIELDS:
        if field not in fm or fm[field] in ("", []):
            errors.append(f"campo obbligatorio mancante o vuoto: {field}")
    for raw_line in text.split("---", 2)[1].splitlines():
        if ": " in raw_line:
            key, _, value = raw_line.partition(": ")
            if raw_line.startswith("- "):
                key, value = "voce elenco", raw_line[2:]
            if ": " in value and not value.startswith(('"', "'")):
                errors.append(
                    f"front matter non valido per Jekyll: {key} contiene ': ' senza virgolette"
                )
    if not fm.get("source_url") and str(fm.get("original", "")).lower() != "true":
        errors.append("serve source_url per un adattamento oppure original: true per una ricetta originale")

    categories = fm.get("categories") if isinstance(fm.get("categories"), list) else []
    if len(categories) != 1:
        errors.append(f"serve esattamente 1 categoria principale, trovate: {categories or 'nessuna'}")
    elif categories[0] not in ALLOWED_CATEGORIES:
        errors.append(f"categoria non ammessa: {categories[0]} (ammesse: {', '.join(sorted(ALLOWED_CATEGORIES))})")

    tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
    if len(tags) > 4:
        warnings.append(f"troppi tag ({len(tags)}): massimo consigliato 4")

    if fm.get("difficulty") not in ALLOWED_DIFFICULTY:
        errors.append(f"difficoltà non ammessa: {fm.get('difficulty')!r}")

    servings = as_int(fm.get("servings_base"))
    if servings is None or servings <= 0:
        errors.append("servings_base deve essere un intero positivo")
    total = as_int(fm.get("total_minutes"))
    if total is None or total <= 0:
        errors.append("total_minutes deve essere un intero positivo")
    elif total > 180:
        warnings.append(f"tempo totale lungo: {total} minuti")

    tested = str(fm.get("tested", "")).lower()
    if tested not in {"true", "false"}:
        errors.append("tested deve essere true oppure false")
    elif tested == "false":
        message = "non ancora testata in cucina (tested: false)"
        (errors if strict_tested else warnings).append(message)
    else:
        if not fm.get("tested_model"):
            errors.append("ricetta testata senza tested_model: non dichiarare un test senza modello")
        if not (fm.get("tested_on") or fm.get("tested_confirmed_on")):
            errors.append("ricetta testata senza tested_on/tested_confirmed_on: non dichiarare un test senza data")

    # Unità imperiali: escludi URL e crediti immagine, che possono contenere
    # nomi di file inglesi senza essere dosi.
    searchable = "\n".join(
        line for line in text.splitlines()
        if not line.startswith(("source_url:", "image_source:", "image_title:", "image_license_url:"))
    )
    for match in IMPERIAL.finditer(searchable):
        line_no = searchable[: match.start()].count("\n") + 1
        errors.append(f"unità non metrica o ambigua '{match.group(0)}' (riga circa {line_no}): usa g, ml, cucchiaio o cucchiaino")

    if "## Ingredienti" not in body:
        errors.append("sezione '## Ingredienti' mancante")
    ingredients_section = ""
    match = re.search(r"## Ingredienti\n(.*?)(?:\n## |\Z)", body, re.S)
    if match:
        ingredients_section = match.group(1)
    ingredient_lines = [line for line in ingredients_section.splitlines() if line.strip().startswith("- ")]
    if len(ingredient_lines) < 3:
        errors.append(f"ingredienti insufficienti o non in elenco: {len(ingredient_lines)}")
    for line in ingredient_lines:
        if "**" not in line:
            errors.append(f"ingrediente senza quantità in grassetto: {line.strip()}")
    if ingredients_section.lower().count("q.b.") > 3:
        warnings.append("molti ingredienti 'q.b.': per i principianti servono dosi di partenza")

    steps = re.split(r"\n### Passaggio\s+\d+\s*\n", body)[1:]
    if len(steps) < 3:
        errors.append(f"passaggi numerati insufficienti: {len(steps)}")
    for index, step in enumerate(steps, start=1):
        step_body = step.split("\n## ")[0]
        if "Tempo:" not in step_body:
            errors.append(f"passaggio {index} senza 'Tempo:'")
        if "Accessorio:" not in step_body:
            errors.append(f"passaggio {index} senza 'Accessorio:' (scrivi 'nessuno' se è manuale)")

    if fm.get("image"):
        if not fm.get("image_own_photo"):
            for field in ("image_credit", "image_license", "image_source"):
                if not fm.get(field):
                    errors.append(f"immagine senza {field}: credito e licenza sono obbligatori")
        if str(fm.get("image_illustrative", "")).lower() == "true":
            warnings.append("foto illustrativa, non del piatto cucinato")
    else:
        warnings.append("nessuna foto")

    description = str(fm.get("description", ""))
    if len(description) > 170:
        warnings.append(f"description lunga ({len(description)} caratteri): consigliati massimo 160")

    return errors, warnings, fm


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--posts-dir", default="_posts")
    parser.add_argument("--strict-tested", action="store_true",
                        help="fallisci se una ricetta non è testata (pacchetto a pagamento)")
    args = parser.parse_args()

    posts = sorted(Path(args.posts_dir).glob("*.md"))
    if not posts:
        print(f"ERRORE: nessuna ricetta trovata in {args.posts_dir}")
        return 1

    total_errors = 0
    categories: Counter = Counter()
    tested_count = 0
    image_count = 0
    for path in posts:
        errors, warnings, fm = validate(path, args.strict_tested)
        cats = fm.get("categories") if isinstance(fm.get("categories"), list) else []
        if cats:
            categories[cats[0]] += 1
        if str(fm.get("tested", "")).lower() == "true":
            tested_count += 1
        if fm.get("image"):
            image_count += 1
        if errors or warnings:
            print(f"\n{path.name}")
            for error in errors:
                print(f"  ERRORE: {error}")
            for warning in warnings:
                print(f"  avviso: {warning}")
        total_errors += len(errors)

    print(
        f"\nRiepilogo: {len(posts)} ricette, {tested_count} testate, "
        f"{image_count} con foto, {total_errors} errori."
    )
    print("Categorie: " + ", ".join(f"{name} {count}" for name, count in categories.most_common()))
    if total_errors:
        print("Controllo qualità NON superato.")
        return 1
    print("Controllo qualità superato.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
