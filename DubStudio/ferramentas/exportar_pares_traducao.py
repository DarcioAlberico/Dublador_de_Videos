"""Exporta as traduções das aulas (CSV/TMX) e o glossário (CSV) para o PGN Tradutor Pro.

Procura, na pasta e nas subpastas, aulas com as duas legendas (``aula.en.srt`` e
``aula.pt-BR.srt``). O mesmo que Ferramentas → Exportar traduções na interface.

Uso (na pasta do projeto):
    .venv\\Scripts\\python.exe ferramentas\\exportar_pares_traducao.py PASTA [-o pares.csv] [--tmx] [--por-fala]
    .venv\\Scripts\\python.exe ferramentas\\exportar_pares_traducao.py --glossario glossario.csv

Sem ``-o``, grava ``pares_traducao.csv`` dentro da PASTA; com ``--tmx`` grava
também o ``.tmx`` ao lado (ou só ele, se ``-o`` terminar em ``.tmx``).
``--por-fala`` grava cada fala da legenda como um par, sem juntar em frases.
``--glossario`` grava o glossário com os grupos marcados por padrão na interface.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dubstudio.chess_terms import load_glossary  # noqa: E402
from dubstudio.glossary_export import build_rules, write_glossary_csv  # noqa: E402
from dubstudio.translation_pairs import collect_pairs, write_csv, write_tmx  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pasta", type=Path, nargs="?", help="pasta das aulas (as subpastas também entram)")
    parser.add_argument("-o", "--saida", type=Path, help="arquivo .csv ou .tmx de saída")
    parser.add_argument("--tmx", action="store_true", help="grava também a memória de tradução .tmx")
    parser.add_argument("--por-fala", action="store_true", help="um par por fala, sem juntar em frases")
    parser.add_argument("--glossario", type=Path, metavar="CSV", help="exporta o glossário para este CSV")
    args = parser.parse_args(argv)
    if not args.pasta and not args.glossario:
        parser.error("informe a PASTA das aulas e/ou --glossario")

    if args.glossario:
        rules, dropped = build_rules(load_glossary())
        write_glossary_csv(rules, args.glossario)
        print(f"Glossário: {len(rules)} regras ({dropped} repetidas ou vazias de fora) em {args.glossario}")

    if args.pasta:
        sentences = not args.por_fala
        pairs, report = collect_pairs(args.pasta, sentences)
        if not report.files:
            print("Não encontrei aulas com as duas legendas (aula.en.srt e aula.pt-BR.srt).", file=sys.stderr)
            return 1
        output = args.saida or args.pasta / "pares_traducao.csv"
        print(report.summary())
        if output.suffix.lower() != ".tmx":
            print(f"CSV: {write_csv(pairs, output.with_suffix('.csv'))}")
        if args.tmx or output.suffix.lower() == ".tmx":
            print(f"TMX: {write_tmx(pairs, output.with_suffix('.tmx'), sentences)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
