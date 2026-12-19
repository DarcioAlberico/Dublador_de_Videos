"""Pares original -> tradução tirados das legendas, para o PGN Tradutor Pro.

Cada aula traduzida tem duas legendas com os mesmos timecodes: ``aula.en.srt``
(original) e ``aula.pt-BR.srt`` (tradução). Este módulo casa as falas das duas
e grava um CSV que a opção **Importar CSV** do PGN Tradutor Pro aceita:

    original_comment, translated_comment, source_language, target_language, verified

(UTF-8 com BOM, como o próprio programa exporta). Linhas repetidas não são
problema lá — a chave é (original, origem, destino) e ele nunca sobrescreve uma
tradução existente sem perguntar —, mas aqui elas já saem sem duplicatas.

Por padrão as falas são juntadas em frases: uma legenda corta a frase no meio
("Compared to knight, c3, it offers less"), e um pedaço assim não serve de
memória de tradução. Como a tradução foi feita fala a fala, juntar as mesmas
falas dos dois lados mantém o alinhamento.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from .subtitles import Cue, load_subtitles

CSV_HEADERS = ["original_comment", "translated_comment", "source_language", "target_language", "verified"]

# Idiomas que o PGN Tradutor Pro oferece; outros ainda são gravados, com aviso.
KNOWN_LANGUAGES = {"pt", "en", "es", "fr", "de", "it", "ru"}

TRANSLATION_TAGS = {"pt-br", "pt", "pt_br"}
SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*$")
MAX_CUES_PER_SENTENCE = 8
MAX_GAP_SECONDS = 3.0
TIME_TOLERANCE = 0.06


@dataclass
class Pair:
    original: str
    translation: str
    source_language: str
    source_file: str


@dataclass
class ExportReport:
    files: int = 0
    pairs: int = 0
    duplicates: int = 0
    conflicts: int = 0
    untranslated: int = 0
    unmatched_cues: int = 0
    unknown_languages: set[str] = field(default_factory=set)
    problems: list[str] = field(default_factory=list)

    def summary(self) -> str:
        lines = [
            f"{self.pairs} pares de tradução, de {self.files} aula(s).",
        ]
        if self.duplicates:
            lines.append(f"{self.duplicates} repetidos ignorados (mesma frase e mesma tradução).")
        if self.conflicts:
            lines.append(f"{self.conflicts} frases repetidas com tradução diferente: ficou a primeira.")
        if self.untranslated:
            lines.append(f"{self.untranslated} falas sem tradução (vazias ou iguais ao original) ignoradas.")
        if self.unmatched_cues:
            lines.append(f"{self.unmatched_cues} falas sem par pelo timecode ignoradas.")
        if self.unknown_languages:
            lines.append("Idiomas que o PGN Tradutor Pro não lista: " + ", ".join(sorted(self.unknown_languages)) + ".")
        lines.extend(self.problems)
        return "\n".join(lines)


def language_code(tag: str) -> str:
    """``pt-BR`` -> ``pt``, ``en`` -> ``en``, ``es-419`` -> ``es``."""
    return re.split(r"[-_]", tag.strip())[0].lower()


def find_original(translated: str | Path) -> tuple[Path, str] | None:
    """A legenda original ao lado de ``aula.pt-BR.srt`` e o idioma dela."""
    translated = Path(translated)
    stem, _, tag = translated.name[: -len(".srt")].rpartition(".")
    if not stem or tag.lower() not in TRANSLATION_TAGS:
        return None
    for original in sorted(translated.parent.glob(f"{glob_escape(stem)}.*.srt")):
        other = original.name[len(stem) + 1 : -len(".srt")]
        if "." not in other and other.lower() not in TRANSLATION_TAGS:
            return original, language_code(other)
    return None


def find_subtitle_pairs(folder: str | Path) -> list[tuple[Path, Path, str]]:
    """``(original, traduzida, idioma de origem)`` de cada aula com as duas legendas."""
    found = []
    for translated in sorted(Path(folder).rglob("*.srt")):
        match = find_original(translated)
        if match:
            found.append((match[0], translated, match[1]))
    return found


def glob_escape(text: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", text)


def align_cues(original: list[Cue], translated: list[Cue]) -> tuple[list[tuple[Cue, Cue]], int]:
    """Casa as falas pelo timecode. Devolve os pares e quantas ficaram sem par."""
    same_times = len(original) == len(translated) and all(
        abs(a.start - b.start) <= TIME_TOLERANCE and abs(a.end - b.end) <= TIME_TOLERANCE
        for a, b in zip(original, translated)
    )
    if same_times:
        return list(zip(original, translated)), 0
    by_start = {round(cue.start, 1): cue for cue in translated}
    pairs = []
    for cue in original:
        match = by_start.get(round(cue.start, 1))
        if match is not None and abs(match.end - cue.end) <= 0.5:
            pairs.append((cue, match))
    unmatched = len(original) - len(pairs) + len(translated) - len(pairs)
    return pairs, unmatched


def join_sentences(aligned: list[tuple[Cue, Cue]]) -> list[tuple[str, str]]:
    """Junta falas seguidas até o original fechar a frase."""
    result: list[tuple[str, str]] = []
    group: list[tuple[Cue, Cue]] = []

    def close():
        if group:
            result.append((" ".join(a.text for a, _ in group), " ".join(b.text for _, b in group)))
            group.clear()

    for pair in aligned:
        if group and pair[0].start - group[-1][0].end > MAX_GAP_SECONDS:
            close()
        group.append(pair)
        if SENTENCE_END.search(pair[0].text) or len(group) >= MAX_CUES_PER_SENTENCE:
            close()
    close()
    return result


def _clean(text: str) -> str:
    return " ".join(text.split()).strip()


def collect_pairs(folder: str | Path, sentences: bool = True) -> tuple[list[Pair], ExportReport]:
    folder = Path(folder)
    report = ExportReport()
    pairs: list[Pair] = []
    seen: dict[tuple[str, str], str] = {}
    for original_path, translated_path, language in find_subtitle_pairs(folder):
        try:
            aligned, unmatched = align_cues(load_subtitles(original_path), load_subtitles(translated_path))
        except Exception as exc:
            report.problems.append(f"{original_path.name}: {exc}")
            continue
        report.files += 1
        report.unmatched_cues += unmatched
        if language not in KNOWN_LANGUAGES:
            report.unknown_languages.add(language)
        texts = join_sentences(aligned) if sentences else [(a.text, b.text) for a, b in aligned]
        for original, translation in texts:
            original, translation = _clean(original), _clean(translation)
            if not original or not translation or original.casefold() == translation.casefold():
                report.untranslated += 1
                continue
            key = (original, language)
            if key in seen:
                if seen[key] == translation:
                    report.duplicates += 1
                else:
                    report.conflicts += 1
                continue
            seen[key] = translation
            pairs.append(Pair(original, translation, language, original_path.relative_to(folder).as_posix()))
    report.pairs = len(pairs)
    return pairs, report


def write_csv(pairs: list[Pair], path: str | Path, target_language: str = "pt") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADERS)
        writer.writerows((p.original, p.translation, p.source_language, target_language, "0") for p in pairs)
    return path


_XML_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
TMX_TARGET_LANGUAGE = "pt-BR"


def _xml(text: str) -> str:
    return xml_escape(_XML_FORBIDDEN.sub("", text), {'"': "&quot;"})


def write_tmx(pairs: list[Pair], path: str | Path, sentences: bool = True) -> Path:
    """Memória de tradução TMX 1.4 (OmegaT, Trados, memoQ, Phrase...).

    Cada par é um ``<tu>`` com a aula de onde saiu numa ``<prop type="x-aula">``.
    ``srclang`` é o idioma de origem quando há um só, e ``*all*`` quando a pasta
    mistura aulas de idiomas diferentes.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    languages = {p.source_language for p in pairs}
    srclang = next(iter(languages)) if len(languages) == 1 else "*all*"
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE tmx SYSTEM "tmx14.dtd">\n'
            '<tmx version="1.4">\n'
            ' <header creationtool="DubStudio Local" creationtoolversion="1.0"\n'
            f'         segtype="{"sentence" if sentences else "phrase"}" o-tmf="DubStudio Local"\n'
            f'         adminlang="pt-BR" srclang="{_xml(srclang)}" datatype="plaintext"\n'
            f'         creationdate="{now}"/>\n'
            " <body>\n"
        )
        for number, pair in enumerate(pairs, 1):
            handle.write(
                f'  <tu tuid="{number}">\n'
                f'   <prop type="x-aula">{_xml(pair.source_file)}</prop>\n'
                f'   <tuv xml:lang="{_xml(pair.source_language)}"><seg>{_xml(pair.original)}</seg></tuv>\n'
                f'   <tuv xml:lang="{TMX_TARGET_LANGUAGE}"><seg>{_xml(pair.translation)}</seg></tuv>\n'
                "  </tu>\n"
            )
        handle.write(" </body>\n</tmx>\n")
    return path


def export_folder(folder: str | Path, output: str | Path, sentences: bool = True) -> ExportReport:
    folder = Path(folder)
    pairs, report = collect_pairs(folder, sentences)
    if not report.files:
        raise ValueError("Não encontrei aulas com as duas legendas (por exemplo aula.en.srt e aula.pt-BR.srt).")
    output = Path(output)
    if output.suffix.lower() == ".tmx":
        write_tmx(pairs, output, sentences)
    else:
        write_csv(pairs, output)
    return report
