# Quaderno Mambo

**Cucina con il Mambo senza indovinare.**

Ricettario indipendente per **Cecotec Mambo Touch/Chef** (modello di riferimento deciso da Mattia il 20 dicembre 2026), pubblicato con GitHub Pages:
<https://casinabbq-bit.github.io/Mambo-chef-ricette-Mondo/>

Ogni scheda deve essere utile mentre si cucina: dosi in grammi e
millilitri, porzioni ricalcolabili, accessorio, tempo, temperatura e
velocità per passaggio, allergeni, conservazione, sostituzioni e stato di
test dichiarato onestamente.

> Guida indipendente, non affiliata a Cecotec. Verifica sempre accessori,
> limiti e sicurezza sul manuale del tuo modello.

## Stato del catalogo

Al 20 dicembre 2026: **21 ricette pubblicate: 14 testate da Mattia con
il Touch/Chef** (conferma registrata il 20 dicembre 2026) **e 7 bozze
originali da testare** (4 primi e 3 piatti unici aggiunti per
riequilibrare il catalogo). **4 ricette hanno una foto illustrativa, le
altre sono ancora senza foto propria.** Categorie: 5 antipasti,
4 primi, 4 secondi, 3 piatti unici, 2 dolci, 1 bevanda,
1 preparazione base, 1 zuppa/stufato.

Le ricette attuali sono adattamenti da fonti dichiarate in ogni scheda.
Non vanno vendute così come sono: un pacchetto a pagamento richiede
ricette originali o con diritti chiari, testate e fotografate.

## Standard di qualità

Leggi [`docs/STANDARD-QUADERNO-MAMBO.md`](docs/STANDARD-QUADERNO-MAMBO.md)
e parti da [`templates/recipe-template.md`](templates/recipe-template.md).

Controllo automatico prima di pubblicare:

```bash
python tools/validate_recipes.py
python -m unittest discover -s tests
```

Il validatore blocca, tra l'altro:

- unità imperiali o ambigue (`oz`, `lb`, `cup`, `tbsp`, `tsp`, tazze);
- più di una categoria principale o categorie fuori elenco;
- passaggi senza `Tempo:` o `Accessorio:`;
- porzioni, tempo totale, difficoltà, allergeni, conservazione o
  sostituzioni mancanti;
- `tested: true` senza data e modello della prova.

Per un futuro pacchetto a pagamento, dove ogni ricetta deve essere
testata:

```bash
python tools/validate_recipes.py --strict-tested
```

## Come una ricetta diventa “testata”

1. Cucinala davvero con il modello Mambo dichiarato.
2. Annota correzioni a dosi, tempi, accessori e resa.
3. Fotografa il piatto finito.
4. Nel front matter imposta `tested: true`, `tested_on` (oppure
   `tested_confirmed_on` se la data esatta della prova non è nota),
   `tested_model`
   e, se la foto è tua, `image_own_photo: true`.
5. Esegui il validatore e pubblica solo se passa.

## Pipeline automatica

GitHub Actions può proporre una bozza al giorno dai feed RSS, adattarla
con Gemini e cercare una foto illustrativa con licenza libera. La bozza
viene committata e pubblicata solo se supera il validatore Quaderno
Mambo. La pipeline non dichiara mai una ricetta testata.

- Workflow: [`.github/workflows/Daily.yml`](.github/workflows/Daily.yml)
- Generazione: `main.py`
- Foto illustrative: `recipe_images.py`
- Secret richiesto: `GEMINI_API_KEY` in
  *Settings → Secrets and variables → Actions*
- Variabili utili: `GEMINI_MODEL`, `MIN_QC_SCORE` (default 75),
  `MIN_EDITORIAL_SCORE` (default 35), `MAX_CANDIDATES` (default 8)

Esecuzione locale della sola generazione (richiede la chiave Gemini):

```bash
python -m venv .venv
pip install -r requirements.txt
export GEMINI_API_KEY="LA_TUA_API_KEY"   # PowerShell: $env:GEMINI_API_KEY="..."
python main.py
python tools/validate_recipes.py
```

## Struttura

- `_posts/` — schede ricetta Markdown con front matter strutturato
- `_layouts/`, `_includes/`, `assets/` — sito Jekyll e strumenti in cucina
  (porzioni, checklist, timer, preferite, filtri)
- `tools/validate_recipes.py` — controllo qualità
- `tests/` — test del validatore
- `docs/`, `templates/` — standard editoriale e modello di scheda
- `data/published_urls.json` — storico delle fonti già usate
