import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from dubstudio.chess_terms import apply_corrections, fix_sides, load_glossary, postprocess_cues
from dubstudio.subtitles import Cue

PROJECT = Path(__file__).resolve().parent.parent


def _tool():
    spec = importlib.util.spec_from_file_location("extrair", PROJECT / "ferramentas" / "extrair_substituicoes.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LoadGlossaryTests(unittest.TestCase):
    def test_own_verbs_win_and_disabled_imports_are_dropped(self):
        with tempfile.TemporaryDirectory() as folder:
            main = Path(folder) / "glossario_xadrez.json"
            main.write_text(json.dumps({"verbos_plural": {"fica": "permanecem"},
                                        "importadas_desativadas": ["No Arquivo"]}), encoding="utf-8")
            main.with_name("glossario_importado.json").write_text(json.dumps({
                "verbos_plural": {"fica": "ficam", "joga": "jogam"},
                "correcoes_importadas": {"no arquivo": "na coluna", "rook": "torre"},
            }), encoding="utf-8")
            glossary = load_glossary(main)
            self.assertEqual(glossary["verbos_plural"], {"fica": "permanecem", "joga": "jogam"})
            self.assertEqual(glossary["correcoes_importadas"], {"rook": "torre"})


class SidesTests(unittest.TestCase):
    def test_subject_and_verb_agree(self):
        self.assertEqual(fix_sides("O branco joga Cf3 e o preto responde."), "As brancas jogam Cf3 e as pretas respondem.")
        self.assertEqual(fix_sides("O preto também tem"), "As pretas também têm")
        self.assertEqual(fix_sides("o negro não pode rocar"), "as pretas não podem rocar")

    def test_existing_feminine_side_and_infinitive(self):
        self.assertEqual(fix_sides("as pretas será quase sempre"), "as pretas serão quase sempre")
        self.assertEqual(fix_sides("Se o preto trocar o cavalo"), "Se as pretas trocarem o cavalo")
        self.assertEqual(fix_sides("para White definir"), "para as brancas definirem")
        self.assertEqual(fix_sides("as pretas se defendem"), "as pretas se defendem")

    def test_verb_after_non_subject_is_kept(self):
        self.assertEqual(fix_sides("a vida do branco fica fácil"), "a vida das brancas fica fácil")
        self.assertEqual(fix_sides("ameaças por negros"), "ameaças pelas pretas")

    def test_english_leftovers(self):
        self.assertEqual(fix_sides("Faz a vida de White mais fácil."), "Faz a vida das brancas mais fácil.")
        self.assertEqual(fix_sides("que White não desenvolve"), "que as brancas não desenvolvem")
        self.assertEqual(fix_sides("Isto é bom. Black responde"), "Isto é bom. As pretas respondem")

    def test_adjectives_are_untouched(self):
        text = "o peão branco, as casas pretas, de branco e a dama preta"
        self.assertEqual(fix_sides(text), text)


class ImportedCorrectionsTests(unittest.TestCase):
    def test_imported_file_is_merged(self):
        glossary = load_glossary()
        self.assertGreater(len(glossary["verbos_plural"]), 300)
        self.assertGreater(len(glossary["correcoes_importadas"]), 100)

    def test_main_glossary_wins_after_imported(self):
        self.assertEqual(apply_corrections("a qualidade de rainhas"), "a troca de damas")

    def test_chapter_one_cases(self):
        self.assertEqual(apply_corrections("a ordem de movimentos"), "a ordem de lances")
        self.assertEqual(apply_corrections("os quadrados de luz"), "as casas claras")
        self.assertEqual(apply_corrections("no lado do rei"), "na ala do rei")
        self.assertEqual(apply_corrections("Knight e7"), "Cavalo e7")

    def test_capitalized_imported_key_does_not_capitalize_mid_sentence(self):
        self.assertEqual(apply_corrections("Nós enfraquecemos o quadrado b5."), "Nós enfraquecemos a casa b5.")
        self.assertEqual(apply_corrections("O quadrado b5."), "A casa b5.")

    def test_dangerous_rules_were_left_out(self):
        for text in ("depois de e5", "por causa de Cxd4", "libertar o c5 para a torre", "pode verificar o banco"):
            self.assertEqual(apply_corrections(text), text)

    def test_hyphen_keys_match_inside_words(self):
        self.assertEqual(apply_corrections("a c-file."), "a c-coluna.")

    def test_full_postprocess(self):
        cue = postprocess_cues([Cue(0, 1, "O branco joga Nf3, o cavaleiro vai ao arquivo c.")], "en")[0]
        self.assertEqual(cue.text, "As brancas jogam Cf3, o cavalo vai à coluna c.")

    def test_missing_imported_file_is_optional(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "glossario_xadrez.json"
            path.write_text(json.dumps({"correcoes_automaticas": {"rainha": "dama"}}), encoding="utf-8")
            glossary = load_glossary(path)
            self.assertNotIn("correcoes_importadas", glossary)
            self.assertEqual(apply_corrections("a rainha", glossary), "a dama")


class ExtractionToolTests(unittest.TestCase):
    def test_regular_plural_filter(self):
        tool = _tool()
        self.assertTrue(tool.regular_plural("ameaça", "ameaçam"))
        self.assertTrue(tool.regular_plural("ganhou", "ganharam"))
        self.assertTrue(tool.regular_plural("terá", "terão"))
        self.assertFalse(tool.regular_plural("estava", "estão"))
        self.assertFalse(tool.regular_plural("pendurado", "penduradas"))

    def test_extract_from_sample(self):
        tool = _tool()
        rules = [("pretas ameaça", "pretas ameaçam"), ("quadrado escuro", "casas escuras"),
                 ("depois", "depois de"), ("== StartFEN ==", "", "cleanup"), ("powns", "peões")]
        self.assertEqual(tool.extract_verbs(rules)["ameaça"], "ameaçam")
        self.assertEqual(tool.extract_terms(rules), {"quadrado escuro": "casas escuras"})


if __name__ == "__main__":
    unittest.main()
