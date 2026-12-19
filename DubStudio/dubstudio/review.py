"""Revisão da legenda traduzida antes da dublagem.

Três coisas: avisos automáticos por fala (o que olhar primeiro), a gravação segura
das duas legendas, e o pacote de revisão por IA (tabelas para um assistente revisar
e as respostas dele aplicadas de volta sobre as legendas).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .chess_terms import fix_european_portuguese, load_glossary, speakable, whisper_prompt
from .dubbing import speech_windows
from .subtitles import Cue, backup_subtitle, load_subtitles, save_srt
from .transcriber import collapse_loops, drop_prompt_echoes
from .translation_pairs import TIME_TOLERANCE, find_subtitle_pairs

CHARS_PER_SECOND = 24.0   # medido: a 1,35× o Michael lê ~16 e o Alex ~22; acima disso o áudio é espremido
MIN_CHARS = 25            # falas muito curtas não contam: "Cxf3+" lido por extenso sempre parece rápido

ALERT_LABELS = {
    "vazia": "sem tradução",
    "eco": "possível invenção do WhisperX",
    "casas": "casas diferentes do original",
    "notacao": "notação em inglês",
    "ingles": "sobrou inglês",
    "portugal": "português de Portugal",
    "densa": "longa demais para o tempo",
}

_SQUARE = re.compile(r"(?<![a-z])(?:[kqrbndtc]?[a-h]?[1-8]?x?)([a-h][1-8])(?!\d)")
_ENGLISH_MOVE = re.compile(r"(?<!\w)[NKQ][a-h]?[1-8]?x?[a-h][1-8](?!\w)")
_ENGLISH_WORD = re.compile(
    r"(?<![\w-])(the|and|with|this|that|knight|bishop|rook|queen|pawn|king|here|move|white|black|"
    r"because|just|very|takes|check|castles|is|are|you|of)(?![\w-])", re.IGNORECASE)
_PORTUGAL = re.compile(
    r"(?<!\w)(\w+ámos|facto|equipa|ecrã|connosco|registo|contacto|controlo|estás|tens|podes|queres|"
    r"vês|vejas|jogas|tu|vos|convosco)(?!\w)", re.IGNORECASE)


@dataclass
class Row:
    """Uma fala PT-BR e a fala original correspondente (quando os tempos batem)."""

    translated: Cue
    original: Cue | None = None
    original_index: int | None = None
    alerts: list[str] = field(default_factory=list)


def squares(text: str) -> set[str]:
    return set(_SQUARE.findall(text.lower()))


def pair_rows(original: list[Cue], translated: list[Cue]) -> list[Row]:
    """Casa cada fala PT-BR com a original pelo tempo; falas sem par ficam sem original."""
    if len(original) == len(translated) and all(
        abs(a.start - b.start) <= TIME_TOLERANCE for a, b in zip(original, translated)
    ):
        return [Row(t, o, i) for i, (o, t) in enumerate(zip(original, translated))]
    by_start = {round(cue.start, 1): i for i, cue in enumerate(original)}
    rows = []
    for cue in translated:
        index = by_start.get(round(cue.start, 1))
        rows.append(Row(cue, original[index] if index is not None else None, index))
    return rows


def text_alerts(original: str | None, text: str, window: float) -> list[str]:
    """Avisos que dependem só da própria fala."""
    if not text.strip():
        return ["vazia"]
    alerts = []
    if collapse_loops(text) != text or (original and collapse_loops(original) != original):
        alerts.append("eco")
    if original and squares(original) != squares(text):
        alerts.append("casas")
    if _ENGLISH_MOVE.search(text):
        alerts.append("notacao")
    if len(_ENGLISH_WORD.findall(text)) >= 2:
        alerts.append("ingles")
    if _PORTUGAL.search(text) or fix_european_portuguese(text) != text:
        alerts.append("portugal")
    spoken = len(speakable(text))
    if spoken >= MIN_CHARS and spoken / max(0.3, window) > CHARS_PER_SECOND:
        alerts.append("densa")
    return alerts


def check_rows(rows: list[Row], language: str | None = None, timing=None) -> list[Row]:
    """Preenche os avisos de todas as falas."""
    windows = speech_windows([row.translated for row in rows], timing=timing)
    echoes: set[int] = set()
    hint = whisper_prompt(language) if language else None
    originals = [row.original for row in rows if row.original]
    if hint and originals:
        kept = {id(cue) for cue in drop_prompt_echoes(originals, hint)}
        echoes = {id(cue) for cue in originals} - kept
    for row, window in zip(rows, windows):
        row.alerts = text_alerts(row.original.text if row.original else None, row.translated.text, window)
        if row.original and id(row.original) in echoes and "eco" not in row.alerts:
            row.alerts.insert(0, "eco")
    return rows


def describe_alerts(alerts: list[str]) -> str:
    return ", ".join(ALERT_LABELS[a] for a in alerts)


def save_reviewed(path: Path, cues: list[Cue]) -> bool:
    """Grava a legenda revisada, guardando a anterior em .bak. Devolve False se nada mudou."""
    if not cues:
        raise ValueError("A legenda ficaria sem nenhuma fala.")
    if path.exists():
        current = load_subtitles(path)
        if [c.text for c in current] == [c.text for c in cues] and len(current) == len(cues):
            return False
    backup_subtitle(path)
    save_srt(cues, path)
    return True


# ---------- pacote de revisão por IA ----------
MAP_NAME = "mapa.json"
TABLES, ANSWERS = "tabelas", "respostas"
PART_SIZE = 400


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _instructions(language: str) -> str:
    terms = []
    for term in load_glossary().get("termos", []):
        source = term.get(language) or term.get("en") or []
        if source:
            never = f" (nunca: {', '.join(term['nunca'])})" if term.get("nunca") else ""
            terms.append(f"- {' / '.join(source)} → {term['pt']}{never}")
    return f"""# Revisão de legenda para dublagem — curso de xadrez

Cada arquivo de `{TABLES}/` é uma parte de uma aula, com uma fala por linha: `idx`, `tempo` (segundos),
`ORIGINAL` (transcrição automática, com erros de audição), `PT` (tradução automática) e `AVISOS`
(o que o programa já estranhou; não são os únicos erros).

Revise **todas** as falas de cada tabela. A dublagem é lida em voz alta a partir do texto PT revisado.

## Regras
- Português do Brasil falado, natural, como um professor de xadrez brasileiro. Nunca português de Portugal.
- Cada fala tem tempo fixo: o texto deve ser no máximo tão longo quanto o atual. Não acrescente explicações.
- Cada fala é independente: não passe texto de uma para outra.
- Lances em notação brasileira: R (rei), D (dama), T (torre), B (bispo), C (cavalo); roque O-O e O-O-O.
  Ex.: Cf3, Dxd5, Txe1. Corrija pelo contexto os lances mal ouvidos.
- "as brancas" e "as pretas", nunca "o branco" e "o preto".
- Sem colchetes, emojis ou comentários dentro da fala.
- Fala inventada pelo transcritor num silêncio (eco da dica de vocabulário, lance repetido sem sentido):
  ponha o idx em `alucinacoes`; ela será apagada das duas legendas.
- Na dúvida, mantenha o texto e cite o idx em `notas`.

## Resposta
Para cada tabela `{TABLES}/NOME.tsv`, grave `{ANSWERS}/NOME.json` (UTF-8):

```json
{{
  "pt": {{"12": "texto PT corrigido"}},
  "original": {{"4": "transcrição corrigida, só em erro claro de audição"}},
  "alucinacoes": [57],
  "glossario": [{{"errado": "movimento", "certo": "lance"}}],
  "notas": ""
}}
```

Em `pt` e `original` entram só as falas que mudaram, com o texto completo. Em `glossario`, só trocas que
estariam erradas em qualquer vídeo de xadrez.

## Terminologia
""" + "\n".join(terms) + "\n"


@dataclass
class PackReport:
    lessons: int = 0
    cues: int = 0
    parts: int = 0
    skipped: list[str] = field(default_factory=list)


def export_pack(folder: str | Path, target: str | Path, part_size: int = PART_SIZE) -> PackReport:
    """Monta em ``target`` o pacote de revisão das aulas de ``folder`` que têm as duas legendas."""
    folder, target = Path(folder), Path(target)
    if (target / MAP_NAME).exists():
        raise ValueError(f"{target} já tem um pacote de revisão. Escolha outra pasta.")
    report, lessons, language = PackReport(), [], "en"
    prepared = []
    for original_path, translated_path, source in find_subtitle_pairs(folder):
        name = str(translated_path.relative_to(folder))[: -len(".pt-BR.srt")]
        try:
            original, translated = load_subtitles(original_path), load_subtitles(translated_path)
        except ValueError as exc:
            report.skipped.append(f"{name}: {exc}")
            continue
        rows = pair_rows(original, translated)
        if len(original) != len(translated) or any(row.original is None for row in rows):
            report.skipped.append(f"{name}: as duas legendas não têm as mesmas falas")
            continue
        prepared.append((name, original_path, translated_path, source, check_rows(rows, source)))
    if not prepared:
        return report
    (target / TABLES).mkdir(parents=True, exist_ok=True)
    (target / ANSWERS).mkdir(exist_ok=True)
    for number, (name, original_path, translated_path, source, rows) in enumerate(prepared, 1):
        language = source
        size = math.ceil(len(rows) / math.ceil(len(rows) / part_size))
        parts = []
        for part, begin in enumerate(range(0, len(rows), size), 1):
            stem = f"aula{number:03d}_p{part}"
            lines = [f"# {name}", "idx\ttempo\tORIGINAL\tPT\tAVISOS"]
            for i, row in enumerate(rows[begin : begin + size], begin + 1):
                cue = row.translated
                lines.append("\t".join([
                    str(i), f"{cue.start:.1f}-{cue.end:.1f}", row.original.text, cue.text, describe_alerts(row.alerts),
                ]))
            (target / TABLES / f"{stem}.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            parts.append({"nome": stem, "de": begin + 1, "ate": min(begin + size, len(rows))})
        lessons.append({
            "aula": name, "original": str(original_path.resolve()), "traduzida": str(translated_path.resolve()),
            "sha_original": _digest(original_path), "sha_traduzida": _digest(translated_path),
            "falas": len(rows), "partes": parts, "aplicada": False,
        })
        report.lessons += 1
        report.cues += len(rows)
        report.parts += len(parts)
    (target / "INSTRUCOES.md").write_text(_instructions(language), encoding="utf-8")
    _write_map(target, lessons)
    return report


def _write_map(target: Path, lessons: list[dict]) -> None:
    (target / MAP_NAME).write_text(json.dumps({"aulas": lessons}, ensure_ascii=False, indent=1), encoding="utf-8")


@dataclass
class LessonResult:
    lesson: str
    state: str                       # aplicada | pronta | já aplicada | incompleta | mudou | erro
    changed: int = 0
    original_changed: int = 0
    removed: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _read_answer(path: Path, part: dict) -> tuple[dict[int, str], dict[int, str], set[int], list[dict], str, list[str]]:
    """Lê uma resposta e descarta o que sai do intervalo da parte ou vem vazio."""
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: esperava um objeto JSON")
    warnings: list[str] = []

    def index(value) -> int | None:
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = 0
        if part["de"] <= number <= part["ate"]:
            return number
        warnings.append(f"{path.name}: fala {value} fora do intervalo, ignorada")
        return None

    def texts(key: str) -> dict[int, str]:
        result = {}
        for raw, text in (data.get(key) or {}).items():
            number, text = index(raw), " ".join(str(text or "").split())
            if number and text:
                result[number] = text
            elif number:
                warnings.append(f"{path.name}: fala {number} veio vazia, mantida como estava")
        return result

    pt = texts("pt")
    original = texts("original") or texts("en")
    removed = {n for n in (index(v) for v in data.get("alucinacoes") or []) if n}
    glossary = [g for g in data.get("glossario") or [] if isinstance(g, dict)]
    return pt, original, removed, glossary, str(data.get("notas") or ""), warnings


def import_pack(target: str | Path, write: bool = True) -> tuple[list[LessonResult], list[dict]]:
    """Aplica as respostas do pacote. Com ``write=False`` só mostra o que mudaria.

    Uma aula só é aplicada quando todas as partes têm resposta válida, e só se as legendas
    não mudaram desde a exportação (senão os índices poderiam apontar para outra fala).
    Devolve os resultados por aula e as sugestões de glossário.
    """
    target = Path(target)
    try:
        lessons = json.loads((target / MAP_NAME).read_text(encoding="utf-8"))["aulas"]
    except (FileNotFoundError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError(f"{target} não é um pacote de revisão do DubStudio.") from exc
    results: list[LessonResult] = []
    suggestions: list[dict] = []
    for lesson in lessons:
        result = LessonResult(lesson["aula"], "incompleta")
        results.append(result)
        files = [target / ANSWERS / f"{part['nome']}.json" for part in lesson["partes"]]
        missing = [f.name for f in files if not f.exists()]
        if lesson["aplicada"]:
            result.state = "já aplicada"
            continue
        if missing:
            result.warnings.append("falta " + ", ".join(missing))
            continue
        original_path, translated_path = Path(lesson["original"]), Path(lesson["traduzida"])
        try:
            answers = [_read_answer(f, part) for f, part in zip(files, lesson["partes"])]
            if _digest(original_path) != lesson["sha_original"] or _digest(translated_path) != lesson["sha_traduzida"]:
                result.state = "mudou"
                result.warnings.append("a legenda foi alterada depois da exportação; exporte de novo")
                continue
            original, translated = load_subtitles(original_path), load_subtitles(translated_path)
        except (OSError, ValueError, AttributeError) as exc:
            result.state = "erro"
            result.warnings.append(str(exc))
            continue
        removed: set[int] = set()
        for pt, source, gone, glossary, notes, warnings in answers:
            for changes, cues, counter in ((pt, translated, "changed"), (source, original, "original_changed")):
                for number, text in changes.items():
                    if cues[number - 1].text != text:
                        cues[number - 1] = Cue(cues[number - 1].start, cues[number - 1].end, text)
                        setattr(result, counter, getattr(result, counter) + 1)
            removed |= gone
            suggestions += [dict(g, aula=lesson["aula"]) for g in glossary]
            result.warnings += warnings
            if notes:
                result.warnings.append(f"notas: {notes}")
        result.removed = sorted(removed)
        result.state = "pronta"
        if write:
            keep = [i for i in range(lesson["falas"]) if i + 1 not in removed]
            try:
                save_reviewed(original_path, [original[i] for i in keep])
                save_reviewed(translated_path, [translated[i] for i in keep])
            except (OSError, ValueError) as exc:
                result.state = "erro"
                result.warnings.append(str(exc))
                continue
            lesson["aplicada"] = True
            result.state = "aplicada"
            _write_map(target, lessons)
    return results, suggestions
