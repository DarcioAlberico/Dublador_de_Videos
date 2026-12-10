"""Extrai do glossario/Substituicoes.txt o que serve para o glossário do DubStudio.

O arquivo de origem foi feito para corrigir traduções automáticas de LIVROS de
xadrez: as regras são aplicadas em sequência, umas desfazendo as outras, e muitas
tratam de marcadores, OCR ou frases de um livro específico. Aqui só entra o que é
seguro aplicado isoladamente sobre a fala traduzida de um vídeo:

- verbos_plural: pares singular -> plural tirados das regras de concordância
  ("pretas ameaça" -> "pretas ameaçam"), filtrados pela morfologia regular;
- correcoes_importadas: termos de xadrez mal traduzidos (quadrado -> casa,
  lado do rei -> ala do rei, rook -> torre...), sem regras que dependem de ordem.

Uso (na pasta do projeto):
    .venv\\Scripts\\python.exe ferramentas\\extrair_substituicoes.py [--listar]
Grava glossario_importado.json, que o programa junta ao glossario_xadrez.json
(as correções deste têm prioridade). Rode de novo quando o Substituicoes.txt mudar.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
SOURCE = PROJECT / "glossario" / "Substituicoes.txt"
GLOSSARY = PROJECT / "glossario_xadrez.json"
IMPORTED = PROJECT / "glossario_importado.json"

# Palavras que indicam erro típico de tradução automática em textos de xadrez.
SIGNALS = re.compile(
    r"\b(quadrados?|quadrante|quadratura|praças?|arquivos?|classifica\w*|verifica\w*|cheques?|"
    r"castel\w*|gralhas?|cavaleiros?|rainhas?|penhor\w*|cônjuge|impasse|desenhad\w*|"
    r"lado do rei|lado da dama|lado de rei|lado de dama|movimentos?|varia\w+|jogos?|terminaç\w+|"
    r"fins de|peças menores|peças maiores|tabela|conselho|"
    r"rooks?|knights?|bishops?|pawns?|queens?|castl\w*|files?|squares?|checkmate|stalemate|"
    r"endgames?|middlegame|kingside|queenside|fianchetto\w*|tempo|sacrific\w*)\b",
    re.IGNORECASE,
)

# Regras que o teste com o Chapter 1 mostrou estarem erradas fora do arquivo original,
# ou que dependem de contexto que uma troca de texto não enxerga.
DENY = {
    # Chapter 1: "depois de e5" viraria "depois de de e5"; "libertar o c5 para a torre"
    # viraria "pela torre"; "podes verificar o banco de dados" viraria "dar xeque o banco".
    "depois", "Depois", "por causa", "para a torre", "é um peão", "o negro", "para sua rainha",
    "verificar", "verificando", "Verificação de", "verificado com a dama", "do que verificar",
    # "jogo" também é "o jogo das pretas" (a forma de jogar), não só "a partida".
    "o jogo", "O jogo", "e o jogo", "ao jogo", "ver jogo", "jogo", "Jogo", "jogos", "Jogos",
    "jogo principal", "no jogo principal", "jogo jogado", "Jogo de partida", "jogo da partida",
    "dois jogos da partida", "do jogo. partida", "primeiro jogo oficial",
    # Traduções erradas no próprio arquivo de origem.
    "rook up", "ao quadrado", "classificação inferior", "desenhadas", "fianchetto o bispo",
    "fianchettos o bispo", "Blacks Queen", "de Queen seu Peão",
    # Palavras soltas que mudam de sentido fora do livro.
    "tempo", "ritmo", "tabela", "conselho", "variação de",
}
DENY_PATTERN = re.compile(r"^(\d+ quadrado|no jogo \d+)$")

# Plurais irregulares que a regra morfológica não deduz.
IRREGULAR = {
    "é": "são", "está": "estão", "tem": "têm", "vem": "vêm", "vai": "vão", "dá": "dão",
    "faz": "fazem", "foi": "foram", "fez": "fizeram", "teve": "tiveram", "deu": "deram",
    "pôs": "puseram", "quis": "quiseram", "pôde": "puderam", "veio": "vieram", "esteve": "estiveram",
    "tem de": "têm de", "estava": "estavam", "era": "eram", "tinha": "tinham", "joga": "jogam",
    "pode": "podem", "deve": "devem", "precisa": "precisam", "quer": "querem", "consegue": "conseguem",
    "ganha": "ganham", "perde": "perdem", "ameaça": "ameaçam", "ataca": "atacam", "defende": "defendem",
    "toma": "tomam", "troca": "trocam", "avança": "avançam", "joga": "jogam", "jogou": "jogaram",
    "responde": "respondem", "continua": "continuam", "fica": "ficam", "tenta": "tentam",
    "prefere": "preferem", "desenvolve": "desenvolvem", "mantém": "mantêm", "obtém": "obtêm",
    "vê": "veem", "lê": "leem", "crê": "creem", "terá": "terão", "será": "serão", "estará": "estarão",
    "poderá": "poderão", "deverá": "deverão", "fará": "farão", "irá": "irão", "jogará": "jogarão",
}


def load_rules(path: Path) -> list[tuple]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "substituicoes":
            return ast.literal_eval(node.value)
    raise SystemExit(f"Lista 'substituicoes' não encontrada em {path}")


def regular_plural(singular: str, plural: str) -> bool:
    """Aceita só plurais que seguem a conjugação regular do português."""
    s, p = singular.lower(), plural.lower()
    endings = [("a", "am"), ("e", "em"), ("ou", "aram"), ("eu", "eram"), ("iu", "iram"),
               ("á", "ão"), ("ia", "iam"), ("ava", "avam"), ("ia", "iam"), ("ará", "arão"), ("erá", "erão")]
    return any(s.endswith(a) and p == s[: len(s) - len(a)] + b for a, b in endings)


def extract_verbs(rules: list[tuple]) -> dict[str, str]:
    verbs: dict[str, str] = {}
    for rule in rules:
        before, after = rule[0].split(), rule[1].split()
        if len(before) != len(after) or not re.search(r"\b(brancas|pretas)\b", rule[0]):
            continue
        diff = [(a, b) for a, b in zip(before, after) if a != b]
        if len(diff) != 1:
            continue
        singular, plural = (w.strip(".,;:!?{}()\"'").lower() for w in diff[0])
        if singular.isalpha() and plural.isalpha() and regular_plural(singular, plural):
            verbs[singular] = plural
    verbs.update(IRREGULAR)
    return dict(sorted(verbs.items()))


def extract_terms(rules: list[tuple]) -> dict[str, str]:
    terms: dict[str, str] = {}
    for rule in rules:
        find, repl = rule[0], rule[1]
        mode = rule[2] if len(rule) > 2 else ""
        if mode == "cleanup" or len(rule) > 4 or find in DENY or DENY_PATTERN.match(find):
            continue
        if any(c in find + repl for c in "{}@=_") or len(find.split()) > 4 or len(find) < 4:
            continue
        if re.search(r"\b(brancas|pretas|brancos|pretos|negros|negras|branco|preto|white|black)\b", find, re.I):
            continue  # lados: tratados pela regra de concordância em chess_terms
        if not SIGNALS.search(find):
            continue
        low_f, low_r = find.lower(), repl.lower()
        if low_r.startswith(low_f + " ") or low_r.endswith(" " + low_f) or low_f == low_r:
            continue  # acrescentar palavras ao redor duplica texto ("depois" -> "depois de")
        if find.isupper() and len(find) > 3:
            continue  # títulos em maiúsculas do livro
        terms.setdefault(find, repl)
    return terms


def main() -> None:
    if not SOURCE.exists():
        raise SystemExit(f"Arquivo não encontrado: {SOURCE}")
    rules = load_rules(SOURCE)
    verbs = extract_verbs(rules)
    terms = extract_terms(rules)
    own = {k.lower() for k in json.loads(GLOSSARY.read_text(encoding="utf-8")).get("correcoes_automaticas", {})}
    imported = {
        "_origem": f"Gerado por ferramentas/{Path(__file__).name} a partir de glossario/{SOURCE.name}. "
                   "Não edite à mão: as correcoes_automaticas do glossario_xadrez.json têm prioridade.",
        "verbos_plural": verbs,
        "correcoes_importadas": {k: v for k, v in terms.items() if k.lower() not in own},
    }
    IMPORTED.write_text(json.dumps(imported, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(rules)} regras lidas; {len(verbs)} verbos; {len(imported['correcoes_importadas'])} correções importadas.")
    if "--listar" in sys.argv:
        for k, v in imported["correcoes_importadas"].items():
            print(f"  {k} -> {v}")


if __name__ == "__main__":
    main()
