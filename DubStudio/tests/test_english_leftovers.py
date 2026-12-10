import unittest

from dubstudio.chess_terms import load_glossary, postprocess_cues
from dubstudio.subtitles import Cue


def fix(text: str) -> str:
    return postprocess_cues([Cue(0, 1, text)], "en", load_glossary())[0].text


class EnglishLeftoverTests(unittest.TestCase):
    def test_pawn_letters(self):
        self.assertEqual(fix("porque temos um H-pawn."), "porque temos um peão h.")
        self.assertEqual(fix("entre o B-pawn e o D-pawn."), "entre o peão b e o peão d.")
        self.assertEqual(fix("com dois g-pawns"), "com dois peões g")

    def test_rank_words(self):
        self.assertEqual(fix("colocar a torre no segundo grau"), "colocar a torre na segunda fileira")
        self.assertEqual(fix("ao longo da sétima fila, porque"), "ao longo da sétima fileira, porque")
        self.assertEqual(fix("está presa na linha de trás"), "está presa na última fileira")

    def test_english_pieces_and_quotes(self):
        self.assertEqual(fix('Mas o "Rouck", e2, o "Xeque" ainda é empate, depois do "King", d6.'),
                         "Mas a torre, e2, o xeque ainda é empate, depois do rei, d6.")
        self.assertEqual(fix("para jogar King f7."), "para jogar rei f7.")
        self.assertEqual(fix("ir para o Tower c7, check, e depois g6."), "ir para a torre c7, xeque, e depois g6.")

    def test_rook_course_terms(self):
        self.assertEqual(fix("a torre não tem distância suficiente de controlo."), "a torre não tem distância de xeque suficiente.")
        self.assertEqual(fix("este final de partida da torre."), "este final de torres.")
        self.assertEqual(fix("dois peões de passagem conectados"), "dois peões passados ligados")

    def test_european_portuguese(self):
        from dubstudio.chess_terms import fix_european_portuguese as eu
        self.assertEqual(eu("As brancas estão a ganhar."), "As brancas estão ganhando.")
        self.assertEqual(eu("Está a jogar Te1 e continua a ser empate."), "Está jogando Te1 e continua sendo empate.")
        self.assertEqual(eu("Estou a pôr a torre na sétima posição."), "Estou pondo a torre na sétima fileira.")
        # Não são gerúndios nem fileiras.
        self.assertEqual(eu("Está a par disso; a torre está a dois lances."), "Está a par disso; a torre está a dois lances.")
        self.assertEqual(eu("Voltemos à primeira posição."), "Voltemos à primeira posição.")

    def test_side_after_preposition_keeps_singular_verb(self):
        self.assertEqual(fix("O melhor plano para as brancas é g5."), "O melhor plano para as brancas é g5.")
        self.assertEqual(fix("O problema para o branco é que o rei está longe."),
                         "O problema para as brancas é que o rei está longe.")
        self.assertEqual(fix("O branco joga Te1."), "As brancas jogam Te1.")

    def test_reviewed_rook_course_terms(self):
        self.assertEqual(fix("Rei f8, verifique."), "Rei f8, xeque.")
        self.assertEqual(fix("É um sorteio fácil, um lance de desenho."), "É um empate fácil, um lance de empate.")
        self.assertEqual(fix("A posição de Ventura no ecrã."), "A posição de Vancura na tela.")
        self.assertEqual(fix("a torre na posição de trás"), "a torre na última fileira")
        self.assertEqual(fix("peões passados conectados"), "peões passados ligados")


if __name__ == "__main__":
    unittest.main()


class FloresCourseRegressionTests(unittest.TestCase):
    def test_opening_names_keep_capitals(self):
        from dubstudio.chess_terms import postprocess_cues
        from dubstudio.subtitles import Cue
        for text in ["Nossa jornada pela Índia do Rei chegou ao fim.", "Várias aberturas, Catalã, Índia da Dama."]:
            self.assertEqual(postprocess_cues([Cue(0, 1, text)], "pt")[0].text, text)
        self.assertEqual(postprocess_cues([Cue(0, 1, "E a Torre vai para c1.")], "pt")[0].text, "E a torre vai para c1.")

    def test_cleft_and_portuguese_plural_are_left_alone(self):
        from dubstudio.chess_terms import fix_sides
        self.assertEqual(fix_sides("ou as brancas é que têm chances"), "ou as brancas é que têm chances")
        self.assertEqual(fix_sides("para as brancas se só puder usar isto"), "para as brancas se só puder usar isto")
        self.assertEqual(fix_sides("Se o preto trocar, perde."), "Se as pretas trocarem, perde.")

    def test_game_over_is_not_endgame(self):
        from dubstudio.chess_terms import apply_corrections
        self.assertEqual(apply_corrections("seguido de Tf7, e fim de jogo."), "seguido de Tf7, e fim de jogo.")
