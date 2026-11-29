# Mambo-chef-ricette-Mondo
Ricette dal mondo da cucinare con mambo chef Cecotek 

# Mambo Recipes AI 2.0

Pipeline automatica per:

1. Ricercare ricette da feed RSS.
2. Estrarre e verificare ingredienti e passaggi.
3. Adattare le ricette al Cecotec Mambo Chef.
4. Generare articoli SEO in italiano.
5. Controllare la qualità dell'articolo.
6. Salvare i post Markdown per Jekyll.

## Requisiti

- Python 3.10+
- API Key Google Gemini
- Repository GitHub
- GitHub Actions abilitato

## Installazione locale

### 1. Creare un ambiente virtuale

```bash
python -m venv .venv
```

### 2. Installare le dipendenze

```bash
pip install -r requirements.txt
```

### 3. Impostare la chiave API

Linux/macOS:

```bash
export GEMINI_API_KEY="LA_TUA_API_KEY"
```

Windows PowerShell:

```powershell
$env:GEMINI_API_KEY="LA_TUA_API_KEY"
```

### 4. Avviare il workflow

```bash
python main.py
```

## Configurazione

Variabili d'ambiente disponibili:

- GEMINI_API_KEY: chiave API obbligatoria.
- GEMINI_MODEL: modello Gemini utilizzato.
- AI_MAX_RETRIES: numero tentativi API (default 3).
- MIN_QC_SCORE: punteggio minimo QC (default 75).

## Struttura

- `_posts/`: articoli Markdown generati.
- `data/published_urls.json`: storico URL.
- `logs/`: log del workflow.

## GitHub Actions

La workflow si avvia:

- Automaticamente ogni giorno.
- Manualmente dalla scheda Actions.

Configura il secret:

`GEMINI_API_KEY`

Percorso:

Repository -> Settings -> Secrets and variables -> Actions.

## Trasparenza e sicurezza

Le ricette sono adattamenti AI e non vengono
automaticamente testate fisicamente.

Le impostazioni del robot devono essere verificate
sul manuale del modello specifico.

L'articolo deve mantenere il riferimento
alla fonte originale.

Il controllo AI non sostituisce una verifica umana.

## Pubblicazione

I file generati sono compatibili con
una struttura di blog Jekyll.

Il deployment del sito dipende dalla configurazione
del repository.
