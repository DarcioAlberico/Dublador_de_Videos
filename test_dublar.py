"""Testes das partes novas do Dublador. Rode: venv\\Scripts\\python -m unittest -v"""
import json
import os
import tempfile
import types
import unittest
from unittest import mock

import dublar


class NotacaoTest(unittest.TestCase):
    def test_lances_viram_fala(self):
        casos = {
            "1.e4 e5 2.Cf3 Cc6": "1. é 4, é 5, 2. Cavalo f3, Cavalo c6",
            "garfo com Cc2+!": "garfo com Cavalo c2 xeque",
            "exd5 Dxd5": "é toma d5, Dama toma d5",
            "13.Qxh7#": "13. Dama toma h7 xeque-mate",
            "e8=D+": "é 8 promove a dama xeque",
            "agora O-O-O": "agora grande roque",
            "e O-O.": "e roque.",
            "Rfe1": "Torre f é 1",
            "Nbd2": "Cavalo b d2",
        }
        for entrada, esperado in casos.items():
            with self.subTest(entrada=entrada):
                self.assertEqual(dublar.texto_falado(entrada), esperado)

    def test_texto_comum_fica_igual(self):
        for t in ["versão 2.0 em 2024", "a dama em a4", "Bem-vindo à aula.", "Ele tem 1800 de rating."]:
            self.assertEqual(dublar.texto_falado(t), t)


class GlossarioTest(unittest.TestCase):
    def test_aplica_frases_longas_primeiro_e_mantem_maiuscula(self):
        g = [("castelo", "torre"), ("fazem castelo na ala do rei", "fazem o roque pequeno"), ("rainha", "dama")]
        g.sort(key=lambda p: -len(p[0]))
        self.assertEqual(dublar.aplicar_glossario("As brancas fazem castelo na ala do rei.", g),
                         "As brancas fazem o roque pequeno.")
        self.assertEqual(dublar.aplicar_glossario("Rainha em d1, a rainha ataca.", g), "Dama em d1, a dama ataca.")

    def test_nao_troca_dentro_de_palavras(self):
        self.assertEqual(dublar.aplicar_glossario("o castelamento", [("castelo", "torre")]), "o castelamento")

    def test_glossario_do_programa_carrega(self):
        pares = dict(dublar.carregar_glossario())
        self.assertEqual(pares["cavaleiro"], "cavalo")
        self.assertEqual(pares["alfinete"], "cravada")


class TraducaoTest(unittest.TestCase):
    def test_google_em_blocos_e_refaz_linha_a_linha_se_desalinhar(self):
        textos = [f"frase {i}" for i in range(5)]
        chamadas = []

        def falso(texto, origem):
            chamadas.append(texto)
            if "\n" in texto:
                return "uma linha só"  # bloco desalinhado
            return texto.replace("frase", "pt")
        ctx = dublar.Contexto(log=lambda m: None)
        with mock.patch.object(dublar, "google_traduzir", falso), mock.patch.object(dublar.time, "sleep"):
            out = dublar.traduzir_google(textos, "en", ctx, 0, 1)
        self.assertEqual(out, [f"pt {i}" for i in range(5)])
        self.assertEqual(len(chamadas), 6)  # 1 bloco + 5 linhas

    def test_claude_monta_pedido_e_le_json(self):
        segs = [{"start": 0, "end": 2, "text": "The knight goes to f3."},
                {"start": 2, "end": 4, "text": "Black castles."}]
        resposta = {"falas": [{"id": 0, "pt": "O cavalo vai para f3."}, {"id": 1, "pt": "As pretas rocam."}]}
        msg = types.SimpleNamespace(stop_reason="end_turn",
                                    content=[types.SimpleNamespace(type="text", text=json.dumps(resposta))])
        pedidos = []

        class Stream:
            def __init__(self, **kw):
                pedidos.append(kw)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get_final_message(self):
                return msg

        cliente = mock.MagicMock()
        cliente.beta.messages.stream.side_effect = lambda **kw: Stream(**kw)
        with mock.patch("anthropic.Anthropic", return_value=cliente):
            out = dublar.traduzir_claude(segs, "en", dublar.Config(tradutor="claude"), [("rainha", "dama")],
                                         dublar.Contexto(log=lambda m: None), 0, 1)
        self.assertEqual(out, ["O cavalo vai para f3.", "As pretas rocam."])
        kw = pedidos[0]
        self.assertEqual(kw["model"], dublar.MODELO_CLAUDE)
        self.assertEqual(kw["output_config"]["format"]["type"], "json_schema")
        self.assertIn("rainha = dama", kw["system"])
        self.assertIn('"segundos": 2', kw["messages"][0]["content"])


class ArquivosTest(unittest.TestCase):
    def test_srt(self):
        with tempfile.TemporaryDirectory() as d:
            p = dublar.escrever_srt([(1.5, 3.25, "Olá"), (61, 61.2, "texto " * 20)], os.path.join(d, "a.srt"))
            with open(p, encoding="utf-8") as f:
                txt = f.read()
        self.assertIn("00:00:01,500 --> 00:00:03,250\nOlá", txt)
        self.assertIn("00:01:01,000 --> 00:01:02,000", txt)  # duração mínima de 1 s
        self.assertLessEqual(len(txt.split("\n\n")[1].split("\n")) - 2, 2)  # no máximo 2 linhas

    def test_listar_videos_ignora_resultados_e_trabalho(self):
        with tempfile.TemporaryDirectory() as d:
            for p in ["a.mp4", "sub/b.MKV", "nota.txt", "a_PTBR.mp4", "Dublados/x.mp4", "x.parcial.mp4"]:
                os.makedirs(os.path.dirname(os.path.join(d, p)), exist_ok=True)
                open(os.path.join(d, p), "w").close()
            nomes = [os.path.relpath(v, d) for v in dublar.listar_videos([d, os.path.join(d, "a.mp4")])]
        self.assertEqual(nomes, ["a.mp4", os.path.join("sub", "b.MKV")])

    def test_caminhos_e_estado(self):
        with tempfile.TemporaryDirectory() as d:
            v = os.path.join(d, "aula.mp4")
            cfg = dublar.Config()
            c = dublar.caminhos(v, cfg)
            self.assertEqual(c["mp4"], os.path.join(d, "Dublados", "aula_PTBR.mp4"))
            self.assertEqual(dublar.estado(v, cfg), "novo")
            os.makedirs(c["trabalho"])
            dublar.salvar_json(c["traducao"], {"segments": []})
            self.assertEqual(dublar.estado(v, cfg), "traduzido")
            fixa = dublar.Config(pasta_saida=os.path.join(d, "saida"))
            self.assertEqual(dublar.caminhos(v, fixa)["mp4"], os.path.join(d, "saida", "aula_PTBR.mp4"))

    def test_config_salva_e_carrega(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            dublar.Config(voz="francisca", velocidade=10, legendas=False).salvar(p)
            c = dublar.Config.carregar(p)
        self.assertEqual((c.voz, c.velocidade, c.legendas), ("francisca", 10, False))


if __name__ == "__main__":
    unittest.main()
