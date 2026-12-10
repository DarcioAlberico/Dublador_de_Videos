"""Preferências, gravação do glossário, fila de dublagem e janelas (sem abrir na tela)."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dubstudio import glossary_store, pipeline
from dubstudio.chess_terms import GLOSSARY_PATH
from dubstudio.settings import Settings, load_settings, save_settings
from dubstudio.subtitles import Cue, load_subtitles, save_srt


class SettingsTests(unittest.TestCase):
    def test_round_trip_and_bad_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "configuracoes.json"
            save_settings(Settings(voice="pm_alex", speed=1.2, chess_mode=False), path)
            loaded = load_settings(path)
            self.assertEqual((loaded.voice, loaded.speed, loaded.chess_mode), ("pm_alex", 1.2, False))
            path.write_text(json.dumps({"speed": 9, "device": "tpu", "voice": 3, "chess_mode": "sim",
                                        "desconhecida": 1, "output_suffix": "  "}), encoding="utf-8")
            loaded = load_settings(path)
            self.assertEqual(loaded.speed, 1.4)
            self.assertEqual(loaded.device, "auto")
            self.assertEqual(loaded.voice, "pf_dora")
            self.assertTrue(loaded.chess_mode)
            self.assertEqual(loaded.output_suffix, "_DUBLADO")

    def test_missing_or_broken_file_gives_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.json"
            self.assertEqual(load_settings(path), Settings())
            path.write_text("{quebrado", encoding="utf-8")
            self.assertEqual(load_settings(path), Settings())


class GlossaryStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / GLOSSARY_PATH.name
        shutil.copy(GLOSSARY_PATH, self.path)

    def tearDown(self):
        self.folder.cleanup()

    def test_format_keeps_content_and_compact_layout(self):
        original = glossary_store.load_raw(self.path)
        text = glossary_store.format_glossary(glossary_store.clean_glossary(original))
        self.assertEqual(json.loads(text)["correcoes_automaticas"], original["correcoes_automaticas"])
        # Compacto = uma entrada por linha; o limite acompanha o tamanho do glossário, que cresce com o uso.
        entries = sum(len(original.get(k, {})) for k in ("correcoes_automaticas", "verbos_plural")) + len(original.get("termos", []))
        self.assertLess(text.count("\n"), entries + 150)

    def test_add_correction_and_disable_imported(self):
        glossary_store.add_correction("  bispo de luz ", "bispo das casas claras", self.path)
        raw = glossary_store.load_raw(self.path)
        self.assertEqual(raw["correcoes_automaticas"]["bispo de luz"], "bispo das casas claras")
        with self.assertRaises(ValueError):
            glossary_store.add_correction("", "x", self.path)
        imported = {"correcoes_importadas": {"no arquivo": "na coluna", "rook": "torre"},
                    "verbos_plural": {"joga": "jogam", "fica": "ficam"}}
        raw["importadas_desativadas"] = ["No Arquivo"]
        raw["verbos_plural"] = {"fica": "permanecem"}
        result = glossary_store.merged(raw, imported)
        self.assertEqual(result["correcoes_importadas"], {"rook": "torre"})
        self.assertEqual(result["verbos_plural"], {"joga": "jogam", "fica": "permanecem"})


class PipelineTests(unittest.TestCase):
    def test_find_videos_skips_dubbed_copies_in_natural_order(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ["Chapter 10.mp4", "Chapter 2.mp4", "Chapter 2_DUBLADO.mp4", "notas.txt", "sub/Intro.mkv"]:
                (root / name).parent.mkdir(exist_ok=True)
                (root / name).write_bytes(b"")
            names = [p.name for p in pipeline.find_videos(root)]
            self.assertEqual(names, ["Chapter 2.mp4", "Chapter 10.mp4", "Intro.mkv"])

    def test_existing_transcript_ignores_translation_and_brackets(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "Aula [1].mp4"
            video.write_bytes(b"")
            video.with_name("Aula [1].pt-BR.srt").write_text("", encoding="utf-8")
            self.assertIsNone(pipeline.existing_transcript(video))
            video.with_name("Aula [1].en.srt").write_text("", encoding="utf-8")
            self.assertEqual(pipeline.existing_transcript(video)[1], "en")

    def test_process_video_reuses_transcript_and_stops_between_steps(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "Aula.mp4"
            video.write_bytes(b"")
            save_srt([Cue(0, 1, "The knight")], video.with_name("Aula.en.srt"))

            def fake_translate(source, output, *args, **kwargs):
                save_srt([Cue(0, 1, "O cavalo")], output)
                return output

            dubbed = []
            with mock.patch("dubstudio.translator.translate_file", side_effect=fake_translate), \
                 mock.patch("dubstudio.dubbing.dub", side_effect=lambda *a, **k: dubbed.append(a)):
                steps = []
                result = pipeline.process_video(video, pipeline.JobOptions(), steps.append, lambda p: None)
                self.assertEqual(result.name, "Aula_DUBLADO.mp4")
                self.assertEqual(load_subtitles(video.with_name("Aula.pt-BR.srt"))[0].text, "O cavalo")
                self.assertEqual(len(dubbed), 1)
                with self.assertRaises(pipeline.Cancelled):
                    pipeline.process_video(video, pipeline.JobOptions(), steps.append, lambda p: None, lambda: True)
                self.assertEqual(len(dubbed), 1)


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_settings_dialog_returns_edited_values(self):
        from dubstudio.ui.settings_dialog import SettingsDialog
        dialog = SettingsDialog(Settings())
        dialog.voice.setCurrentIndex(dialog.voice.findData("pm_alex"))
        dialog.max_voice_speed.setValue(1.5)
        dialog.output_suffix.setText("")
        result = dialog.result_settings()
        self.assertEqual((result.voice, result.max_voice_speed, result.output_suffix), ("pm_alex", 1.5, "_DUBLADO"))
        dialog.restore_defaults()
        self.assertEqual(dialog.result_settings().voice, "pf_dora")

    def test_glossary_dialog_saves_new_correction(self):
        from dubstudio.ui.glossary_dialog import GlossaryDialog
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / GLOSSARY_PATH.name
            shutil.copy(GLOSSARY_PATH, path)
            dialog = GlossaryDialog(path=path)
            before = len(glossary_store.load_raw(path)["correcoes_automaticas"])
            table = dialog.corrections
            table.add_empty_row()
            row = table.table.rowCount() - 1
            table.table.item(row, 0).setText("peão passado livre")
            table.table.item(row, 1).setText("peão passado")
            dialog.save()
            after = glossary_store.load_raw(path)["correcoes_automaticas"]
            self.assertEqual(len(after), before + 1)
            self.assertEqual(after["peão passado livre"], "peão passado")

    def test_glossary_dialog_keeps_changes_made_outside_while_open(self):
        from dubstudio.ui.glossary_dialog import GlossaryDialog
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / GLOSSARY_PATH.name
            shutil.copy(GLOSSARY_PATH, path)
            dialog = GlossaryDialog(path=path)
            glossary_store.add_correction("castelhar", "rocar", path)        # correção rápida, por fora
            first = dialog.corrections.rows()[0][0]
            dialog.corrections.table.selectRow(0)
            dialog.corrections.remove_selected()
            dialog.corrections.add_empty_row(["bispo de luz", "bispo das casas claras"])
            self.assertTrue(dialog.save())
            after = glossary_store.load_raw(path)["correcoes_automaticas"]
            self.assertEqual(after["castelhar"], "rocar")
            self.assertEqual(after["bispo de luz"], "bispo das casas claras")
            self.assertNotIn(first, after)
            self.assertIn("castelhar", [w for w, _ in dialog.corrections.rows()])
            self.assertFalse(dialog.dirty)

    def test_quick_correction_preview(self):
        from dubstudio.ui.quick_correction import QuickCorrectionDialog
        dialog = QuickCorrectionDialog(example="O Cavaleiro ataca.")
        dialog.wrong.setText("cavaleiro")
        dialog.right.setText("cavalo")
        self.assertEqual(dialog.preview.text(), "→ O Cavalo ataca.")

    def test_batch_dialog_lists_videos_and_states(self):
        from dubstudio.ui.batch_dialog import BatchDialog
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ["A.mp4", "A_DUBLADO.mp4", "B.mp4", "B.en.srt"]:
                (root / name).write_bytes(b"")
            dialog = BatchDialog(Settings(), folder=root)
            states = [dialog.table.item(r, 2).text() for r in range(dialog.table.rowCount())]
            self.assertEqual(states, ["✔ Dublado", "Transcrito"])
            self.assertEqual([v.name for _, v in dialog.selected()], ["B.mp4"])


if __name__ == "__main__":
    unittest.main()
