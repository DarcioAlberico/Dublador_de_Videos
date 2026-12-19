"""Revisão da legenda: avisos, pacote para IA, janela e a garantia de não perder a versão revisada."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from dubstudio import dubbing, pipeline, review
from dubstudio.subtitles import Cue, backup_subtitle, load_subtitles, save_srt
from dubstudio.ui.batch_dialog import BatchThread, describe
from dubstudio.ui.review_dialog import COL_ALERTS, COL_TEXT, ReviewDialog

APP = QApplication.instance() or QApplication([])


class TempFolderCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def lesson(self, name="Aula", count=3):
        original = self.folder / f"{name}.en.srt"
        translated = self.folder / f"{name}.pt-BR.srt"
        save_srt([Cue(i * 5, i * 5 + 4, f"Line {i + 1}.") for i in range(count)], original)
        save_srt([Cue(i * 5, i * 5 + 4, f"Fala {i + 1}.") for i in range(count)], translated)
        return original, translated


class AlertTests(unittest.TestCase):
    def alerts(self, original, text, window=10.0):
        return review.text_alerts(original, text, window)

    def test_clean_line_has_no_alert(self):
        self.assertEqual(self.alerts("Knight takes F3, then D4.", "Cxf3, depois d4."), [])
        self.assertEqual(self.alerts("The move is castles.", "O lance é o roque."), [])

    def test_each_problem_is_reported(self):
        self.assertIn("casas", self.alerts("Bishop to e3.", "Bispo em e6."))
        self.assertIn("notacao", self.alerts("Nf3.", "Jogamos Nf3."))
        self.assertIn("ingles", self.alerts("The knight is here.", "The cavalo is aqui."))
        self.assertIn("portugal", self.alerts("He is playing.", "Ele está a jogar."))
        self.assertIn("eco", self.alerts("Qxd5, Qxd5, Qxd5, Qxd5.", "Dxd5."))
        self.assertIn("densa", self.alerts("Fine.", "Uma fala comprida demais para caber neste tempo.", 1.0))
        self.assertEqual(self.alerts("Fine.", "  "), ["vazia"])

    def test_rows_are_paired_by_time_when_counts_differ(self):
        rows = review.pair_rows([Cue(0, 1, "a"), Cue(2, 3, "b")], [Cue(2, 3, "B")])
        self.assertEqual((rows[0].original.text, rows[0].original_index), ("b", 1))


class BackupTests(TempFolderCase):
    def test_backups_never_overwrite_each_other(self):
        path = self.folder / "a.srt"
        self.assertIsNone(backup_subtitle(path))
        for text in ("um", "dois", "dois", "três"):
            path.write_text(text, encoding="utf-8")
            backup_subtitle(path)
        copies = sorted(p.name for p in self.folder.glob("a.srt.bak*"))
        self.assertEqual(copies, ["a.srt.bak", "a.srt.bak2", "a.srt.bak3"])
        self.assertEqual((self.folder / "a.srt.bak").read_text(encoding="utf-8"), "um")


class PipelineReuseTests(TempFolderCase):
    def setUp(self):
        super().setUp()
        self.video = self.folder / "Aula.mp4"
        self.video.write_bytes(b"")
        self.original, self.translated = self.lesson()

    def run_pipeline(self, **options):
        def translate(source, output, *args, **kwargs):
            save_srt([Cue(0, 1, "tradução nova")], output)

        with mock.patch("dubstudio.translator.translate_file", side_effect=translate) as translator, \
                mock.patch("dubstudio.dubbing.dub") as dub:
            pipeline.process_video(self.video, pipeline.JobOptions(**options), lambda t: None, lambda p: None)
        self.assertEqual(dub.call_args.args[1], self.translated)
        return translator

    def test_reviewed_subtitle_is_dubbed_as_is(self):
        before = self.translated.read_bytes()
        self.original.unlink()   # nem precisa da transcrição
        self.run_pipeline().assert_not_called()
        self.assertEqual(self.translated.read_bytes(), before)

    def test_new_translation_keeps_a_copy_of_the_old_one(self):
        before = self.translated.read_bytes()
        self.run_pipeline(reuse_translation=False).assert_called_once()
        self.assertEqual(load_subtitles(self.translated)[0].text, "tradução nova")
        self.assertEqual(self.translated.with_name("Aula.pt-BR.srt.bak").read_bytes(), before)

    def test_outdated_dub_is_not_skipped(self):
        dubbed = self.folder / "Aula_DUBLADO.mp4"
        dubbed.write_bytes(b"x")
        stamp = self.translated.stat().st_mtime
        os.utime(dubbed, (stamp + 10, stamp + 10))
        self.assertEqual(describe(self.video, "_DUBLADO"), "✔ Dublado")
        os.utime(dubbed, (stamp - 10, stamp - 10))
        self.assertTrue(describe(self.video, "_DUBLADO").startswith("↻"))
        for reuse, expected in ((True, 1), (False, 0)):
            thread = BatchThread([(0, self.video)], pipeline.JobOptions(reuse_translation=reuse), skip_done=True)
            with mock.patch("dubstudio.ui.batch_dialog.process_video", return_value=dubbed) as process:
                thread.run()
            self.assertEqual(process.call_count, expected)

    def test_unfinished_output_is_not_listed_as_a_lesson(self):
        (self.folder / "Aula_DUBLADO.novo.mp4").write_bytes(b"")
        self.assertEqual(pipeline.find_videos(self.folder), [self.video])


class ReplaceOutputTests(TempFolderCase):
    def test_old_dub_survives_a_bad_or_blocked_new_one(self):
        fresh, output = self.folder / "a.novo.mp4", self.folder / "a.mp4"
        output.write_text("antigo", encoding="utf-8")
        fresh.write_text("novo", encoding="utf-8")
        with mock.patch.object(dubbing, "check_dub", return_value="sem áudio"):
            with self.assertRaisesRegex(RuntimeError, "sem áudio"):
                dubbing.replace_output(Path("v.mkv"), fresh, output)
        self.assertEqual(output.read_text(encoding="utf-8"), "antigo")
        with mock.patch.object(dubbing, "check_dub", return_value=None):
            with mock.patch.object(dubbing.os, "replace", side_effect=PermissionError):
                with self.assertRaisesRegex(RuntimeError, "aberto em outro programa"):
                    dubbing.replace_output(Path("v.mkv"), fresh, output)
            self.assertEqual(output.read_text(encoding="utf-8"), "antigo")
            dubbing.replace_output(Path("v.mkv"), fresh, output)
        self.assertEqual(output.read_text(encoding="utf-8"), "novo")


class MainWindowTests(TempFolderCase):
    def test_translating_again_asks_before_replacing_the_reviewed_subtitle(self):
        import app
        window = app.DubStudio()
        self.addCleanup(window.deleteLater)
        original, translated = self.lesson()
        window.subtitle, window.video = original, None
        window.source_language.setCurrentIndex(window.source_language.findData("en"))
        # Sem vídeo, a saída é calculada a partir da legenda aberta.
        output = original.with_name("Aula.en.pt-BR.srt")
        output.write_bytes(translated.read_bytes())
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question, \
                mock.patch.object(window, "_run") as run:
            window.start_translation()
            question.assert_called_once()
            run.assert_not_called()
            question.return_value = QMessageBox.Yes
            window.start_translation()
            run.assert_called_once()

    def test_review_opens_for_a_translated_subtitle_and_closes(self):
        import app
        window = app.DubStudio()
        self.addCleanup(window.deleteLater)
        window.subtitle = self.lesson()[1]
        window.open_review()
        self.assertEqual(window.review_dialog.language, "en")
        self.assertEqual(window.review_dialog.rows[0].original.text, "Line 1.")
        window.review_dialog.close()
        self.assertIsNone(window.review_dialog)


class PackTests(TempFolderCase):
    def setUp(self):
        super().setUp()
        self.original, self.translated = self.lesson(count=5)
        self.pack = self.folder / "pacote"

    def answer(self, part, **data):
        (self.pack / "respostas" / f"aula001_p{part}.json").write_text(json.dumps(data), encoding="utf-8")

    def test_round_trip_applies_texts_and_removes_invented_lines(self):
        report = review.export_pack(self.folder, self.pack, part_size=3)
        self.assertEqual((report.lessons, report.cues, report.parts), (1, 5, 2))
        self.assertIn("as pretas", (self.pack / "INSTRUCOES.md").read_text(encoding="utf-8"))
        table = (self.pack / "tabelas" / "aula001_p2.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(table[2].split("\t")[:4], ["4", "15.0-19.0", "Line 4.", "Fala 4."])

        self.answer(1, pt={"1": "Primeira  fala."}, original={"2": "Second."}, glossario=[{"errado": "x", "certo": "y"}])
        results, _ = review.import_pack(self.pack)
        self.assertEqual(results[0].state, "incompleta")
        self.assertEqual(load_subtitles(self.translated)[0].text, "Fala 1.")

        self.answer(2, pt={"5": "Quinta.", "1": "fora da parte", "4": ""}, alucinacoes=[4])
        results, suggestions = review.import_pack(self.pack, write=False)
        self.assertEqual((results[0].state, results[0].changed, results[0].removed), ("pronta", 2, [4]))
        self.assertEqual(len(results[0].warnings), 2)
        self.assertEqual(load_subtitles(self.translated)[0].text, "Fala 1.")

        results, suggestions = review.import_pack(self.pack)
        self.assertEqual((results[0].state, len(suggestions)), ("aplicada", 1))
        self.assertEqual([c.text for c in load_subtitles(self.translated)],
                         ["Primeira fala.", "Fala 2.", "Fala 3.", "Quinta."])
        self.assertEqual([c.text for c in load_subtitles(self.original)], ["Line 1.", "Second.", "Line 3.", "Line 5."])
        self.assertTrue(self.translated.with_name("Aula.pt-BR.srt.bak").exists())
        self.assertEqual(review.import_pack(self.pack)[0][0].state, "já aplicada")

    def test_changed_subtitle_or_broken_answer_is_refused(self):
        review.export_pack(self.folder, self.pack)
        (self.pack / "respostas" / "aula001_p1.json").write_text("{quebrado", encoding="utf-8")
        self.assertEqual(review.import_pack(self.pack)[0][0].state, "erro")
        self.answer(1, pt={"1": "Nova."})
        save_srt([Cue(0, 1, "Editada por fora.")], self.translated)
        self.assertEqual(review.import_pack(self.pack)[0][0].state, "mudou")
        self.assertEqual(load_subtitles(self.translated)[0].text, "Editada por fora.")

    def test_folder_checks(self):
        review.export_pack(self.folder, self.pack)
        with self.assertRaises(ValueError):
            review.export_pack(self.folder, self.pack)
        with self.assertRaises(ValueError):
            review.import_pack(self.folder)


class ReviewDialogTests(TempFolderCase):
    def setUp(self):
        super().setUp()
        self.original, self.translated = self.lesson()
        self.dialog = ReviewDialog(self.translated, self.original, "en")
        self.addCleanup(self.dialog.deleteLater)

    def test_edit_remove_and_save(self):
        saved = []
        self.dialog.saved.connect(saved.append)
        self.dialog.table.item(0, COL_TEXT).setText("Ele está a jogar.")
        self.assertIn("Portugal", self.dialog.table.item(0, COL_ALERTS).text())
        self.dialog.table.item(0, COL_TEXT).setText("Ele está jogando.")
        self.assertEqual(self.dialog.table.item(0, COL_ALERTS).text(), "")
        self.dialog.table.selectRow(1)
        self.dialog.toggle_removed()
        self.assertEqual(len(load_subtitles(self.translated)), 3)
        self.assertTrue(self.dialog.save())
        self.assertEqual([c.text for c in load_subtitles(self.translated)], ["Ele está jogando.", "Fala 3."])
        self.assertEqual([c.text for c in load_subtitles(self.original)], ["Line 1.", "Line 3."])
        self.assertEqual(len(saved), 1)
        self.assertFalse(self.dialog.is_dirty())
        self.assertEqual(self.dialog.table.rowCount(), 2)

    def test_empty_line_blocks_saving(self):
        self.dialog.table.item(2, COL_TEXT).setText("   ")
        with mock.patch.object(QMessageBox, "warning") as warning:
            self.assertFalse(self.dialog.save())
        warning.assert_called_once()
        self.assertEqual(load_subtitles(self.translated)[2].text, "Fala 3.")

    def test_filters_and_restore(self):
        self.dialog.table.item(1, COL_TEXT).setText("outra")
        self.dialog.filter.setCurrentIndex(self.dialog.filter.findData("#editadas"))
        self.assertEqual([self.dialog.table.isRowHidden(r) for r in range(3)], [True, False, True])
        self.dialog.table.selectRow(1)
        self.dialog.restore_selected()
        self.assertFalse(self.dialog.is_dirty())

    def test_closing_with_changes_asks_first(self):
        closed = []
        self.dialog.closed.connect(lambda: closed.append(True))
        self.dialog.show()
        self.dialog.table.item(0, COL_TEXT).setText("mudou")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            self.assertFalse(self.dialog.close())
        self.assertEqual(closed, [])
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
            self.dialog.reject()
        self.assertEqual(closed, [True])
        self.assertEqual(load_subtitles(self.translated)[0].text, "Fala 1.")


if __name__ == "__main__":
    unittest.main()
