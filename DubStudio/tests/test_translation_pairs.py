import csv
import tempfile
import unittest
from pathlib import Path

from dubstudio.subtitles import Cue, save_srt
from dubstudio.translation_pairs import (
    CSV_HEADERS, Pair, align_cues, collect_pairs, export_folder, find_subtitle_pairs, join_sentences, language_code,
    write_tmx,
)


def _cues(*texts):
    return [Cue(i * 2.0, i * 2.0 + 1.5, text) for i, text in enumerate(texts)]


class TranslationPairsTests(unittest.TestCase):
    def test_language_code(self):
        self.assertEqual(language_code("pt-BR"), "pt")
        self.assertEqual(language_code("EN"), "en")
        self.assertEqual(language_code("es-419"), "es")

    def test_sentences_join_cues_until_the_original_ends(self):
        aligned = list(zip(_cues("Compared to knight c3, it offers less", "flexibility.", "Hello!"),
                           _cues("Comparado ao cavalo c3, oferece menos", "flexibilidade.", "Olá!")))
        self.assertEqual(join_sentences(aligned), [
            ("Compared to knight c3, it offers less flexibility.", "Comparado ao cavalo c3, oferece menos flexibilidade."),
            ("Hello!", "Olá!"),
        ])

    def test_align_by_start_time_when_counts_differ(self):
        original = _cues("a", "b", "c")
        translated = [original[0], original[2]]
        pairs, unmatched = align_cues(original, [Cue(c.start, c.end, c.text.upper()) for c in translated])
        self.assertEqual([(a.text, b.text) for a, b in pairs], [("a", "A"), ("c", "C")])
        self.assertEqual(unmatched, 1)

    def test_export_writes_importable_csv_without_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Curso [1]"
            (folder / "sub").mkdir(parents=True)
            save_srt(_cues("Good move.", "e4, e5.", "Good move."), folder / "Aula 1.en.srt")
            save_srt(_cues("Bom lance.", "e4, e5.", "Bom lance."), folder / "Aula 1.pt-BR.srt")
            save_srt(_cues("Good move."), folder / "sub" / "Aula 2.en.srt")
            save_srt(_cues("Lance bom."), folder / "sub" / "Aula 2.pt-BR.srt")
            save_srt(_cues("Sem par."), folder / "Aula 3.en.srt")

            self.assertEqual(len(find_subtitle_pairs(folder)), 2)
            output = folder / "pares.csv"
            report = export_folder(folder, output)

            raw = output.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            with open(output, newline="", encoding="utf-8-sig") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(list(rows[0]), CSV_HEADERS)
            self.assertEqual([(r["original_comment"], r["translated_comment"], r["source_language"],
                               r["target_language"]) for r in rows],
                             [("Good move.", "Bom lance.", "en", "pt")])
            self.assertEqual((report.files, report.pairs, report.duplicates, report.conflicts, report.untranslated),
                             (2, 1, 1, 1, 1))

    def test_per_cue_mode_keeps_each_cue(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            save_srt(_cues("one", "two."), folder / "a.en.srt")
            save_srt(_cues("um", "dois."), folder / "a.pt-BR.srt")
            pairs, _ = collect_pairs(folder, sentences=False)
            self.assertEqual([(p.original, p.translation) for p in pairs], [("one", "um"), ("two.", "dois.")])

    def test_tmx_is_valid_xml_with_escaped_text(self):
        import xml.etree.ElementTree as ET
        pairs = [Pair('Bxf7+ & "win"', "Bxf7+ e <ganha>\x01", "en", "Aula 1.en.srt")]
        with tempfile.TemporaryDirectory() as tmp:
            path = write_tmx(pairs, Path(tmp) / "m.tmx")
            text = path.read_text(encoding="utf-8")
            self.assertIn('<!DOCTYPE tmx SYSTEM "tmx14.dtd">', text)
            root = ET.fromstring(text.split("\n", 2)[2])
        header = root.find("header")
        self.assertEqual((root.get("version"), header.get("srclang"), header.get("segtype")), ("1.4", "en", "sentence"))
        tu = root.find("body/tu")
        self.assertEqual(tu.find("prop").text, "Aula 1.en.srt")
        langs = [(tuv.get("{http://www.w3.org/XML/1998/namespace}lang"), tuv.find("seg").text) for tuv in tu.findall("tuv")]
        self.assertEqual(langs, [("en", 'Bxf7+ & "win"'), ("pt-BR", "Bxf7+ e <ganha>")])

    def test_tmx_mixed_languages_uses_all(self):
        pairs = [Pair("a", "b", "en", "x"), Pair("c", "d", "es", "y")]
        with tempfile.TemporaryDirectory() as tmp:
            text = write_tmx(pairs, Path(tmp) / "m.tmx").read_text(encoding="utf-8")
        self.assertIn('srclang="*all*"', text)

    def test_no_pairs_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                export_folder(tmp, Path(tmp) / "x.csv")


if __name__ == "__main__":
    unittest.main()
