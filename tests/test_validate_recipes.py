import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from validate_recipes import validate  # noqa: E402

VALID = """---
layout: post
title: Ricetta di prova
date: '2026-12-20 10:00:00'
categories:
- Primi
tags:
- Cucina quotidiana
description: Una ricetta di prova con dosi metriche e passaggi completi.
source_url: https://example.com/ricetta
servings_base: 4
servings_unit: porzioni
total_minutes: 30
difficulty: Facile
tested: false
mambo_model: Da verificare sul proprio modello
allergens:
- Glutine
storage: "In frigorifero fino a 2 giorni."
substitutions:
- Pasta corta al posto degli spaghetti, stesso peso.
---

Introduzione.

## Ingredienti

- **320 g** Pasta
- **400 g** Pomodori pelati
- **2 cucchiai** Olio extravergine d'oliva

## Preparazione con Cecotec Mambo

### Passaggio 1

Trita l'aglio.

Tempo: 5 secondi | Velocità: 7 | Accessorio: lame

### Passaggio 2

Cuoci il sugo.

Tempo: 15 minuti | Temperatura: 100°C | Velocità: 1 | Accessorio: MamboMix

### Passaggio 3

Servi.

Tempo: 2 minuti | Accessorio: nessuno (impiattamento)
"""


def check(text, strict=False):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ricetta.md"
        path.write_text(text, encoding="utf-8")
        return validate(path, strict)


class ValidateRecipesTest(unittest.TestCase):
    def test_valid_recipe_passes(self):
        errors, warnings, _ = check(VALID)
        self.assertEqual(errors, [])
        self.assertTrue(any("non ancora testata" in w for w in warnings))

    def test_imperial_units_are_rejected(self):
        errors, _, _ = check(VALID.replace("320 g", "8 oz"))
        self.assertTrue(any("non metrica" in e for e in errors))

    def test_cup_is_rejected(self):
        errors, _, _ = check(VALID.replace("400 g", "2 cups"))
        self.assertTrue(any("non metrica" in e for e in errors))

    def test_two_categories_are_rejected(self):
        errors, _, _ = check(VALID.replace("- Primi", "- Primi\n- Secondi"))
        self.assertTrue(any("esattamente 1 categoria" in e for e in errors))

    def test_step_without_accessory_is_rejected(self):
        errors, _, _ = check(VALID.replace(" | Accessorio: MamboMix", ""))
        self.assertTrue(any("Accessorio" in e for e in errors))

    def test_untested_fails_in_strict_mode(self):
        errors, _, _ = check(VALID, strict=True)
        self.assertTrue(any("non ancora testata" in e for e in errors))

    def test_tested_without_date_is_rejected(self):
        errors, _, _ = check(VALID.replace("tested: false", "tested: true"))
        self.assertTrue(any("tested_on" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
