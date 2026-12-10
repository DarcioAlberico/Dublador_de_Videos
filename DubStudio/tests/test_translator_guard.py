import unittest

from dubstudio.chess_terms import load_glossary, postprocess_cues
from dubstudio.subtitles import Cue
from dubstudio.translator import is_degenerate


class DegenerateTests(unittest.TestCase):
    def test_loop_is_detected(self):
        loop = "Os dados relativos ao valor de " + "um valor de " * 40
        self.assertTrue(is_degenerate("En este caso, e4, e5, f3, c6 y c4.", loop))

    def test_normal_sentences_pass(self):
        self.assertFalse(is_degenerate("Caballo, f6, peón, d3, d6, enroque.", "Cavalo, f6, peão, d3, d6, roque."))
        self.assertFalse(is_degenerate("Muy muy bien.", "Muito, muito bem."))


class SpanishTermsTests(unittest.TestCase):
    def test_spanish_leftovers_are_fixed(self):
        text = ("Por exemplo, jogando com alfil g4 pensando que a claveira é irritante, temos a caixa de d4 "
                "controlada e as negras vão ter o par de alfilos, e as caixas brancas ficam fracas.")
        fixed = postprocess_cues([Cue(0, 1, text)], "es", load_glossary())[0].text
        self.assertEqual(fixed, "Por exemplo, jogando com bispo g4 pensando que a cravada é irritante, temos a casa d4 "
                                "controlada e as pretas vão ter o par de bispos, e as casas claras ficam fracas.")

    def test_spanish_bishop_letter(self):
        self.assertEqual(postprocess_cues([Cue(0, 1, "Jogamos Ac4 e Axf7+.")], "es", load_glossary())[0].text,
                         "Jogamos Bc4 e Bxf7+.")


    def test_deformed_spanish_pieces(self):
        cases = {
            "a melhor opção aqui é alfile 2, ok?": "a melhor opção aqui é Be2, ok?",
            "capturamos exd6, alfilxd6 e damaxd4.": "capturamos exd6, Bxd6 e Dxd4.",
            "jogar a alfilo c2": "jogar o bispo c2",
            "atacando a alfila.": "atacando o bispo.",
            "isto é um clavo relativo": "isto é uma cravada relativa",
            "perdeu o enrolamento.": "perdeu o roque.",
            "no caso de negras jogar": "no caso das pretas jogar",
        }
        glossary = load_glossary()
        for text, expected in cases.items():
            self.assertEqual(postprocess_cues([Cue(0, 1, text)], "es", glossary)[0].text, expected)

    def test_glued_moves_need_a_square(self):
        self.assertEqual(postprocess_cues([Cue(0, 1, "a torre e o rei")], "es", load_glossary())[0].text, "a torre e o rei")


if __name__ == "__main__":
    unittest.main()
