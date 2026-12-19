"""Revisão das legendas de um curso antes da dublagem, pela linha de comando.

Uso (na pasta do projeto):
    .venv\\Scripts\\python.exe ferramentas\\revisar_legendas.py avisos PASTA_DAS_AULAS
    .venv\\Scripts\\python.exe ferramentas\\revisar_legendas.py exportar PASTA_DAS_AULAS PASTA_DO_PACOTE
    .venv\\Scripts\\python.exe ferramentas\\revisar_legendas.py importar PASTA_DO_PACOTE [--gravar]
    .venv\\Scripts\\python.exe ferramentas\\revisar_legendas.py conferir PASTA_DAS_AULAS

``avisos`` conta, por aula, as falas que merecem atenção. ``exportar`` monta as tabelas e as
instruções para uma IA revisar; ``importar`` aplica as respostas (sem ``--gravar``, só mostra).
``conferir`` compara cada vídeo dublado com o original (duração, imagem e áudio).
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dubstudio.media import check_dub  # noqa: E402
from dubstudio.pipeline import dub_is_outdated, find_videos, output_path  # noqa: E402
from dubstudio.review import ALERT_LABELS, check_rows, export_pack, import_pack, pair_rows  # noqa: E402
from dubstudio.settings import load_settings  # noqa: E402
from dubstudio.subtitles import load_subtitles  # noqa: E402
from dubstudio.translation_pairs import find_subtitle_pairs  # noqa: E402


def show_alerts(folder: Path) -> int:
    pairs = find_subtitle_pairs(folder)
    if not pairs:
        print("Não encontrei aulas com as duas legendas.", file=sys.stderr)
        return 1
    for original, translated, language in pairs:
        rows = check_rows(pair_rows(load_subtitles(original), load_subtitles(translated)), language)
        counts = Counter(alert for row in rows for alert in row.alerts)
        detail = "; ".join(f"{ALERT_LABELS[a]}: {n}" for a, n in counts.most_common()) or "nenhum aviso"
        print(f"{translated.name} ({len(rows)} falas): {detail}")
    return 0


def check_folder(folder: Path) -> int:
    suffix = load_settings().output_suffix
    checked = bad = 0
    for video in find_videos(folder, suffix):
        output = output_path(video, suffix)
        if not output.exists():
            continue
        checked += 1
        problem = check_dub(video, output)
        if problem is None and dub_is_outdated(video, suffix):
            problem = "a legenda mudou depois da dublagem"
        if problem:
            bad += 1
            print(f"✖ {output.name}: {problem}")
    print(f"{checked} dublados conferidos, {bad} com problema.")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="comando", required=True)
    for name in ("avisos", "conferir"):
        commands.add_parser(name).add_argument("pasta", type=Path)
    export = commands.add_parser("exportar")
    export.add_argument("pasta", type=Path)
    export.add_argument("pacote", type=Path)
    load = commands.add_parser("importar")
    load.add_argument("pacote", type=Path)
    load.add_argument("--gravar", action="store_true", help="grava as legendas (sem isto, só mostra)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    try:
        if args.comando == "avisos":
            return show_alerts(args.pasta)
        if args.comando == "conferir":
            return check_folder(args.pasta)
        if args.comando == "exportar":
            report = export_pack(args.pasta, args.pacote)
            print(f"{report.lessons} aulas, {report.cues} falas, {report.parts} tabelas em {args.pacote}")
            for text in report.skipped:
                print(f"  de fora: {text}")
            return 0 if report.lessons else 1
        results, suggestions = import_pack(args.pacote, write=args.gravar)
        for r in results:
            print(f"{r.lesson}: {r.state} — {r.changed} falas PT, {r.original_changed} do original, "
                  f"{len(r.removed)} removidas")
            for warning in r.warnings:
                print(f"  ! {warning}")
        print(f"{len(suggestions)} sugestões de glossário.")
        return 1 if any(r.state == "erro" for r in results) else 0
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
