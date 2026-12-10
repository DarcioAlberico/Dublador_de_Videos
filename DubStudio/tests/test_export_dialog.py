"""Janela Exportar para o PGN Tradutor Pro (sem abrir na tela)."""
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFileDialog

from dubstudio.subtitles import Cue, save_srt
from dubstudio.ui import export_dialog
from dubstudio.ui.export_dialog import TAB_GLOSSARY, ExportDialog

APP = QApplication.instance() or QApplication([])


class ExportDialogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        save_srt([Cue(0, 1, "Good"), Cue(2, 3, "move."), Cue(4, 5, "Nf3.")], self.folder / "a.en.srt")
        save_srt([Cue(0, 1, "Bom"), Cue(2, 3, "lance."), Cue(4, 5, "Cf3.")], self.folder / "a.pt-BR.srt")
        self.glossary = self.folder / "glossario_xadrez.json"
        self.glossary.write_text(json.dumps({"correcoes_automaticas": {"cavaleiro": "cavalo"},
                                             "termos": [{"pt": "torre", "en": ["rook"]}]}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_pairs_preview_and_export_both_formats(self):
        dialog = ExportDialog(folder=self.folder, glossary_path=self.glossary)
        self.assertEqual(dialog.pairs_table.rowCount(), 2)
        self.assertEqual(dialog.pairs_table.item(0, 0).text(), "Good move.")
        dialog.sentences.setChecked(False)
        self.assertEqual(dialog.pairs_table.rowCount(), 3)
        target = str(self.folder / "saida" / "pares.csv")
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(target, "")), \
                mock.patch.object(ExportDialog, "_done") as done:
            dialog.export_pairs()
        files = done.call_args.args[2]
        self.assertEqual([f.suffix for f in files], [".csv", ".tmx"])
        with open(files[0], newline="", encoding="utf-8-sig") as handle:
            self.assertEqual(len(list(csv.DictReader(handle))), 3)
        self.assertIn("<seg>Cf3.</seg>", files[1].read_text(encoding="utf-8"))

    def test_export_button_needs_pairs_and_a_format(self):
        dialog = ExportDialog(folder=self.folder, glossary_path=self.glossary)
        self.assertTrue(dialog.export_pairs_button.isEnabled())
        dialog.csv_check.setChecked(False)
        dialog.tmx_check.setChecked(False)
        self.assertFalse(dialog.export_pairs_button.isEnabled())

    def test_glossary_tab_follows_checkboxes_and_exports(self):
        dialog = ExportDialog(tab=TAB_GLOSSARY, glossary_path=self.glossary)
        self.assertEqual(dialog.tabs.currentIndex(), TAB_GLOSSARY)
        self.assertEqual(dialog.glossary_table.rowCount(), 2)
        dialog.group_checks["termos"].setChecked(False)
        self.assertEqual(dialog.glossary_table.rowCount(), 1)
        target = str(self.folder / "g.csv")
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(target, "")), \
                mock.patch.object(ExportDialog, "_done"):
            dialog.export_glossary()
        with open(target, newline="", encoding="utf-8-sig") as handle:
            self.assertEqual(list(csv.reader(handle)), [export_dialog.write_glossary_csv.__globals__["GLOSSARY_CSV_HEADERS"],
                                                        ["cavaleiro", "cavalo", "automatic", "0", "pt"]])


if __name__ == "__main__":
    unittest.main()
