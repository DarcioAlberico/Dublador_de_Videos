import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from dubstudio.chess_terms import (
    apply_corrections, convert_notation, fix_squares_and_files, gemini_instructions, load_glossary,
    postprocess_cues, speakable, whisper_prompt,
)
from dubstudio.subtitles import Cue


class GlossaryFileTests(unittest.TestCase):
    def test_glossary_has_dozens_of_terms(self):
        glossary = load_glossary()
        self.assertGreaterEqual(len(glossary["termos"]), 40)
        for term in glossary["termos"]:
            self.assertTrue(term.get("pt"))
            self.assertTrue(term.get("en") or term.get("es"))

    def test_ambiguous_words_are_not_auto_corrected(self):
        fixes = load_glossary()["correcoes_automaticas"]
        for word in ("desenhar", "quadrado", "movimento", "companheiro", "arquivo"):
            self.assertNotIn(word, fixes)


class CorrectionTests(unittest.TestCase):
    def test_case_variants_of_same_key_keep_lowercase_mid_sentence(self):
        from dubstudio.chess_terms import _replace
        fixes = {"o quadrado": "a casa", "O quadrado": "A casa"}
        self.assertEqual(_replace("ele leva o quadrado d3. O quadrado e4", fixes), "ele leva a casa d3. A casa e4")

    def test_common_mistranslations(self):
        self.assertEqual(apply_corrections("O cavaleiro ataca a rainha."), "O cavalo ataca a dama.")
        self.assertEqual(apply_corrections("Cavaleiros e rainhas"), "Cavalos e damas")
        self.assertEqual(apply_corrections("Cheque-mate!"), "Xeque-mate!")
        self.assertEqual(apply_corrections("Ele castelou cedo."), "Ele rocou cedo.")

    def test_article_agrees_with_coluna(self):
        self.assertEqual(apply_corrections("a torre no arquivo aberto"), "a torre na coluna aberta")

    def test_capitalized_squares_and_c_file(self):
        self.assertEqual(fix_squares_and_files("jogar E4 e H6; C5, C3."), "jogar e4 e h6; c5, c3.")
        self.assertEqual(fix_squares_and_files("podemos explorar o arquivo c"), "podemos explorar a coluna c")
        self.assertEqual(fix_squares_and_files("levando o e2 quadrado para longe"), "levando a casa e2 para longe")
        self.assertEqual(fix_squares_and_files("controlando a casa de d4"), "controlando a casa d4")
        self.assertEqual(fix_squares_and_files("as brancas têm este d6 quadrado"), "as brancas têm esta casa d6")
        self.assertEqual(fix_squares_and_files("pressão sobre d4 e dc5 quadrado."), "pressão sobre d4 e a casa c5.")
        self.assertEqual(fix_squares_and_files("O E4 quadrado é forte"), "A casa e4 é forte")
        self.assertEqual(fix_squares_and_files("um quadrado mais ativo e o quadrado e4"), "um quadrado mais ativo e o quadrado e4")
        self.assertEqual(fix_squares_and_files("Arquivo-D aberto"), "Coluna d aberto")
        self.assertEqual(fix_squares_and_files("Cc6 e Dxd5, B2B"), "Cc6 e Dxd5, B2B")

    def test_uppercase_moves_from_translator(self):
        cue = postprocess_cues([Cue(0, 1, "se o CXD4 e NF3, depois BB5+ e QC8")], "en")[0]
        self.assertEqual(cue.text, "se o cxd4 e Cf3, depois Bb5+ e Dc8")
        # Sem idioma de origem não dá para saber se C é peça ou coluna: fica como está.
        self.assertEqual(postprocess_cues([Cue(0, 1, "CXD4")], None)[0].text, "CXD4")

    def test_whole_words_only(self):
        self.assertEqual(apply_corrections("chequeado e cavaleirosa"), "chequeado e cavaleirosa")
        self.assertEqual(apply_corrections("vamos desenhar uma seta"), "vamos desenhar uma seta")


class NotationTests(unittest.TestCase):
    def test_english_to_brazilian(self):
        self.assertEqual(
            convert_notation("Nf3 Qxd5+ Kf1 Rxe8# Bb5 e8=Q O-O", "en"),
            "Cf3 Dxd5+ Rf1 Txe8# Bb5 e8=D O-O",
        )

    def test_spanish_bishop(self):
        self.assertEqual(convert_notation("Ac4 y Cf3", "es"), "Bc4 y Cf3")

    def test_words_are_untouched(self):
        self.assertEqual(convert_notation("Bob and Nina play", "en"), "Bob and Nina play")

    def test_unknown_language_is_untouched(self):
        self.assertEqual(convert_notation("Nf3", None), "Nf3")


class SpeakableTests(unittest.TestCase):
    def test_moves_are_read_in_full(self):
        self.assertEqual(speakable("Cxf3+"), "cavalo toma éfe três xeque")
        self.assertEqual(speakable("peão e4"), "peão é quatro")
        self.assertEqual(speakable("exd5"), "é toma dê cinco")
        self.assertEqual(speakable("e8=D#"), "é oito promove a dama mate")
        self.assertEqual(speakable("Cbd2"), "cavalo bê dê dois")

    def test_castling(self):
        self.assertEqual(speakable("O-O e depois O-O-O+"), "roque pequeno e depois roque grande xeque")
        self.assertEqual(speakable("0-0"), "roque pequeno")

    def test_move_list_and_long_notation(self):
        self.assertEqual(speakable("1.e4 e5 2.Cf3"), "1.é quatro é cinco 2.cavalo éfe três")
        self.assertEqual(speakable("Th1-h8"), "torre agá um para agá oito")
        self.assertEqual(speakable("a coluna c e a coluna h"), "a coluna cê e a coluna agá")

    def test_plain_portuguese_is_untouched(self):
        text = "As brancas têm vantagem e a dama está ativa. B2B, A4 e 3x2."
        self.assertEqual(speakable(text), text)


class IntegrationTests(unittest.TestCase):
    def test_postprocess_keeps_timecodes(self):
        cues = [Cue(1.0, 2.0, "O cavaleiro vai para Nf3.")]
        result = postprocess_cues(cues, "en")
        self.assertEqual((result[0].start, result[0].end), (1.0, 2.0))
        self.assertEqual(result[0].text, "O cavalo vai para Cf3.")

    def test_gemini_prompt_lists_terms_for_source(self):
        block = gemini_instructions("en")
        self.assertIn("knight → cavalo (nunca: cavaleiro)", block)
        self.assertIn("XADREZ", block)
        self.assertNotIn("caballo", block)

    def test_whisper_hint_needs_known_language(self):
        self.assertIsNone(whisper_prompt(None))
        self.assertIn("knight", whisper_prompt("en"))

    def test_gemini_receives_glossary_and_output_is_corrected(self):
        sent = {}

        class Models:
            def generate_content(self, **kwargs):
                sent.update(kwargs)
                return types.SimpleNamespace(text='[{"id":0,"text":"A rainha vai para Qd5."}]')

        from dubstudio.gemini_translator import translate_cues_gemini
        client = types.SimpleNamespace(models=Models())
        with patch("google.genai.Client", return_value=client):
            result = translate_cues_gemini([Cue(0, 2, "The queen goes to Qd5.")], "en", "k", lambda _: None, chess=True)
        self.assertIn("TERMINOLOGIA OBRIGATÓRIA", sent["contents"])
        self.assertEqual(result[0].text, "A dama vai para Dd5.")

    def test_transcriber_passes_hint_only_in_chess_mode(self):
        calls = []

        class Model:
            def transcribe(self, audio, **kwargs):
                return {"language": "en", "segments": [{"start": 0.0, "end": 1.0, "text": "Knight f3"}]}

        whisperx = types.ModuleType("whisperx")
        whisperx.load_model = lambda *args, **kwargs: (calls.append(kwargs), Model())[1]
        whisperx.load_audio = lambda *args, **kwargs: object()
        whisperx.load_align_model = lambda *args, **kwargs: (object(), object())
        whisperx.align = lambda segments, *args, **kwargs: {"segments": segments}
        from dubstudio.transcriber import transcribe
        # Importa o torch fora do patch.dict: ao sair, ele restaura sys.modules e
        # um segundo import do torch no mesmo processo falha.
        import torch  # noqa: F401
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, {"whisperx": whisperx}):
            video = Path(folder) / "aula.mp4"
            video.touch()
            transcribe(video, "tiny", "en", "cpu", lambda _: None, chess=True)
            transcribe(video, "tiny", "en", "cpu", lambda _: None)
        self.assertIn("knight", calls[0]["asr_options"]["initial_prompt"].lower())
        self.assertNotIn("asr_options", calls[1])


if __name__ == "__main__":
    unittest.main()
