import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from dubstudio.transcriber import transcribe


class _Model:
    def transcribe(self, audio, **kwargs):
        return {
            "language": "es",
            "segments": [{"start": 0.0, "end": 1.0, "text": "Hola"}],
        }


class TranscriberTests(unittest.TestCase):
    def test_language_survives_alignment_result_without_language_key(self):
        whisperx = types.ModuleType("whisperx")
        whisperx.load_model = lambda *args, **kwargs: _Model()
        whisperx.load_audio = lambda *args, **kwargs: object()
        whisperx.load_align_model = lambda *args, **kwargs: (object(), object())
        whisperx.align = lambda segments, *args, **kwargs: {"segments": segments}
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, {"whisperx": whisperx}):
            video = Path(folder) / "aula.mp4"
            video.touch()
            output, language = transcribe(video, "tiny", None, "cpu", lambda _: None)
            self.assertEqual(language, "es")
            self.assertTrue(output.exists())
            self.assertIn("Hola", output.read_text(encoding="utf-8"))



class PromptEchoTests(unittest.TestCase):
    def test_drops_lines_that_repeat_the_hint(self):
        from dubstudio.transcriber import drop_prompt_echoes
        from dubstudio.subtitles import Cue
        hint = "Chess lesson. King, queen, rook. Moves like e4, Nf3, Bc4, Qxd5, O-O."
        es_hint = "Clase de ajedrez. Rey, dama, caballo, peón. Jugadas como e4, Cf3, Ac4, Dxd5, O-O."
        texts = ["Moves like e4, Nf3, Bc4, Qxd5, O-O.", "Chess lesson.", "Then the rook goes to e4.",
                 "Moves like e4 are natural here, but Black has d5.", "e4.", "Qxd5."]
        # O eco curto ("Chess lesson.") aparece isolado num silêncio: aqui, 10 s antes da próxima fala.
        starts = [0, 1, 12, 13, 14, 15]
        kept = [c.text for c in drop_prompt_echoes([Cue(s, s + 1, t) for s, t in zip(starts, texts)], hint)]
        self.assertEqual(kept, ["Then the rook goes to e4.", "Moves like e4 are natural here, but Black has d5.", "e4.", "Qxd5."])
        es = [Cue(0, 1, "Jugadas como e4, caballo, caballo, peón."), Cue(1, 2, "Podemos seguir con jugadas como alfil e3 y dama c2, ¿vale?")]
        self.assertEqual([c.text for c in drop_prompt_echoes(es, es_hint)], ["Podemos seguir con jugadas como alfil e3 y dama c2, ¿vale?"])
        self.assertEqual(len(drop_prompt_echoes(es, None)), 2)

if __name__ == "__main__":
    unittest.main()


class LoopCollapseTests(unittest.TestCase):
    def test_repeated_moves_become_one(self):
        from dubstudio.transcriber import collapse_loops
        self.assertEqual(collapse_loops("Qxd5, Qxd5, Qxd5, Qxd5, Qxd5, Qxd5."), "Qxd5.")
        self.assertEqual(collapse_loops("Qe8, Qe6, Qe7, Qe7, Qe7, Qe7, Qe7"), "Qe8, Qe6, Qe7")
        self.assertEqual(collapse_loops("Rook to c8, queen up here, rook to c8, queen up here, rook to c8, queen up here."),
                         "Rook to c8, queen up here.")

    def test_normal_sentences_are_kept(self):
        from dubstudio.transcriber import collapse_loops
        self.assertEqual(collapse_loops("Qe8, Qe6, Qe7, Qe7, Qe7, Qe7,"), "Qe8, Qe6, Qe7")
        for text in ["Takes, takes, and White is better.", "So after Ra2, let's say takes, takes, takes, takes.", "So, well, the knight goes to d5, right?", "e4, e5, Nf3, Nc6.", ""]:
            self.assertEqual(collapse_loops(text), text)


class ShortEchoTimingTests(unittest.TestCase):
    def test_short_hint_phrase_needs_silence(self):
        from dubstudio.subtitles import Cue
        from dubstudio.transcriber import drop_prompt_echoes
        hint = "Apertura Italiana, Giuoco Piano. Chess lesson."
        spoken = [Cue(84.8, 91.7, "e4, e5, Cf3, Cc6, Ac4."), Cue(91.8, 93.2, "Apertura Italiana."), Cue(93.3, 107.3, "Bien, aqui.")]
        self.assertEqual(len(drop_prompt_echoes(spoken, hint)), 3)
        silent = [Cue(610.0, 615.0, "We need to win."), Cue(659.0, 659.5, "Chess lesson."), Cue(722.0, 725.0, "Tough one.")]
        self.assertEqual([c.text for c in drop_prompt_echoes(silent, hint)], ["We need to win.", "Tough one."])
