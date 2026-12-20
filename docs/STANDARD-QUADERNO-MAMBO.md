# Standard Quaderno Mambo

Obiettivo: una scheda che una persona possa seguire in cucina senza
convertire unità, indovinare accessori o scoprire a metà ricetta che
servivano tre ore di marinatura.

## La promessa

**Cucina con il Mambo senza indovinare.**

Ogni ricetta pubblicata deve dichiarare in modo strutturato:

- una sola categoria principale, scelta dall'elenco chiuso qui sotto;
- massimo 4 tag (occasione, dieta, tecnica, ingrediente chiave);
- porzioni base numeriche e unità (`4 porzioni`, `12 muffin`, `10 tartufi`);
- tempo totale realistico in minuti, inclusi marinature, riposi e
  raffreddamenti necessari prima di servire;
- difficoltà: `Facile`, `Media` oppure `Difficile`;
- modello Mambo di riferimento: **Cecotec Mambo Touch/Chef** (deciso da Mattia il 20 dicembre 2026, è il modello che usa a casa e può testare);
- stato di test onesto: `tested: false` finché non c'è una prova reale;
- allergeni da verificare, conservazione e almeno una sostituzione ragionata;
- fonte originale, quando la ricetta è un adattamento.

## Dosi

- Unità primarie: **grammi (g)** e **millilitri (ml)**; chili e litri solo
  quando rendono la dose più leggibile.
- Mai `oz`, `lb`, `cup`, `tbsp`, `tsp`, tazze o Fahrenheit nella scheda.
- Cucchiaio e cucchiaino sono ammessi per spezie e piccole quantità, con
  equivalente in grammi/millilitri quando la quantità incide sul risultato.
- `q.b.` solo per sale, pepe e guarnizioni, possibilmente con una dose di
  partenza per i principianti.
- Le conversioni da tazze devono essere segnate come `circa`: una tazza di
  farina e una di pangrattato non pesano uguale.
- Porzioni e resa devono coincidere: se si formano 10 tartufi, la resa è
  10 tartufi, anche se li mangiano 5 persone.

## Passaggi

Ogni passaggio numerato deve contenere:

- cosa fare, in italiano semplice e nell'ordine reale;
- `Tempo:` sempre, anche per passaggi manuali, forno, padella e riposi;
- `Accessorio:` sempre; scrivere `nessuno (forno)`, `nessuno (padella)` o
  `nessuno (passaggio manuale)` quando il robot non si usa;
- temperatura e velocità quando il Mambo cuoce o mescola;
- avvisi di sicurezza concreti: vapore, lame, olio caldo, cottura completa
  di pollo e uova, tempi massimi fuori dal frigorifero.

Il ricalcolo delle porzioni sul sito modifica le quantità, non tempi e
temperature. Risotti, impasti, fritture e cotture a vapore vanno verificati
quando si cambia molto la quantità: liquidi, capienza del boccale e tempi
non scalano sempre in modo lineare.

## Categorie ammesse

Antipasti · Primi · Secondi · Piatti unici · Zuppe e stufati ·
Contorni e salse · Dolci · Colazione e merenda · Bevande ·
Preparazioni base

Tutto il resto è un tag: Natale, Finger food, Vegetariano, Senza cottura,
Cucina quotidiana, Forno, Pollo, Pesce.

## Test in cucina e foto

Una ricetta diventa `tested: true` solo con:

- `tested_on`: data della prova, oppure `tested_confirmed_on` con la
  data in cui chi ha cucinato conferma la riuscita, se la data esatta
  della prova non è nota;
- `tested_model`: modello Mambo usato davvero;
- note su cosa è stato corretto (dosi, tempi, accessorio, resa);
- foto propria del piatto finito (`image_own_photo: true`), oppure una
  dichiarazione esplicita che la foto manca ancora.

Le foto illustrative Wikimedia devono restare etichettate come tali, con
credito e licenza. Non devono mai sembrare la foto del piatto cucinato.

## Controllo automatico

```bash
python tools/validate_recipes.py
python -m unittest discover -s tests
```

Il validatore blocca unità imperiali, categorie fuori elenco, passaggi
senza tempo/accessorio, campi strutturati mancanti e dichiarazioni di test
senza data/modello. Per un futuro pacchetto a pagamento:

```bash
python tools/validate_recipes.py --strict-tested
```

Con `--strict-tested` una ricetta non testata è un errore, non un avviso.

## Regole editoriali per il catalogo

Stato al 20 dicembre 2026: 14 ricette, 5 antipasti, 4 secondi, 2 dolci,
1 bevanda, 1 preparazione base, 1 zuppa/stufato; nessun primo e nessun
piatto unico come categoria principale. Il catalogo è sbilanciato verso
aperitivi e feste.

Priorità delle prossime ricette, finché il catalogo non si riequilibra:

1. Primi quotidiani (pasta, risotti con acqua verificata per porzioni).
2. Piatti unici e secondi semplici con pollo, uova, pesce o legumi.
3. Zuppe, vellutate e contorni che il Mambo fa davvero bene.
4. Colazioni e dolci semplici.
5. Antipasti e finger food solo se eccezionali: sono già troppi.

La pipeline automatica propone bozze; non crea da sola un prodotto
vendibile. Per vendere servono ricette originali o con diritti chiari,
testate, fotografate e coerenti con un modello Mambo dichiarato.
