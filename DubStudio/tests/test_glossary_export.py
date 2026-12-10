import csv
import tempfile
import unittest
from pathlib import Path

from dubstudio.chess_terms import load_glossary
from dubstudio.glossary_export import GLOSSARY_CSV_HEADERS, build_rules, count_groups, write_glossary_csv

GLOSSARY = {
    "correcoes_automaticas": {"cavaleiro": "cavalo", "O quadrado": "A casa", "o quadrado": "a casa",
                              "Rainha": "Dama", "igual": "igual"},
    "correcoes_importadas": {"cavaleiro": "outro", "lado do rei": "ala do rei"},
    "verbos_plural": {"joga": "jogam"},
    "termos": [
        {"pt": "dama", "en": ["queen"], "es": ["dama", "reina"], "nunca": ["rainha"], "nota": "x"},
        {"pt": "torre", "en": "rook"},
    ],
}


def _rows(rules):
    return [(r.original, r.replacement, r.rule_type, r.scope) for r in rules]


class GlossaryExportTests(unittest.TestCase):
    def test_default_groups(self):
        rules, dropped = build_rules(GLOSSARY)
        self.assertEqual(_rows(rules), [
            ("cavaleiro", "cavalo", "automatic", "pt"),
            ("o quadrado", "a casa", "automatic", "pt"),
            ("rainha", "dama", "automatic", "pt"),
            ("queen", "dama", "suggestion", "en>pt"),
            ("reina", "dama", "suggestion", "es>pt"),
            ("rainha", "dama", "suggestion", "pt"),
            ("rook", "torre", "suggestion", "en>pt"),
        ])
        self.assertEqual(dropped, 1)  # "igual" -> "igual"

    def test_imported_never_override_own_corrections(self):
        rules, _ = build_rules(GLOSSARY, {"correcoes", "importadas"})
        self.assertIn(("cavaleiro", "cavalo", "automatic", "pt"), _rows(rules))
        self.assertNotIn(("cavaleiro", "outro", "automatic", "pt"), _rows(rules))
        self.assertIn(("lado do rei", "ala do rei", "automatic", "pt"), _rows(rules))

    def test_agreement_makes_one_rule_per_side(self):
        rules, _ = build_rules(GLOSSARY, {"concordancia"})
        self.assertEqual(_rows(rules), [("brancas joga", "brancas jogam", "automatic", "pt"),
                                        ("pretas joga", "pretas jogam", "automatic", "pt")])
        self.assertEqual(count_groups(GLOSSARY)["concordancia"], 2)

    def test_csv_has_the_columns_pgn_tradutor_reads(self):
        rules, _ = build_rules(GLOSSARY)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_glossary_csv(rules, Path(tmp) / "g.csv")
            self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"))
            with open(path, newline="", encoding="utf-8-sig") as handle:
                rows = list(csv.reader(handle))
        self.assertEqual(rows[0], GLOSSARY_CSV_HEADERS)
        self.assertEqual(rows[1], ["cavaleiro", "cavalo", "automatic", "0", "pt"])

    def test_real_glossary_exports(self):
        rules, _ = build_rules(load_glossary())
        self.assertTrue(rules)
        self.assertTrue(all(r.original and r.replacement for r in rules))
        keys = [(r.original.casefold(), r.rule_type, r.scope) for r in rules]
        self.assertEqual(len(keys), len(set(keys)))


if __name__ == "__main__":
    unittest.main()
