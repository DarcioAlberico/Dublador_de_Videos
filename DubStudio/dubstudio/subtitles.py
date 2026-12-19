from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class Cue:
    start: float
    end: float
    text: str

    @property
    def duration(self) -> float:
        return max(0.05, self.end - self.start)


_TIME = re.compile(r"(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})[,.](?P<ms>\d{3})")
_TAGS = re.compile(r"<[^>]+>|\{\\[^}]+\}")


def _seconds(value: str) -> float:
    match = _TIME.search(value.strip())
    if not match:
        raise ValueError(f"Timecode inválido: {value}")
    parts = {k: int(v) for k, v in match.groupdict().items()}
    return parts["h"] * 3600 + parts["m"] * 60 + parts["s"] + parts["ms"] / 1000


def _clean(text: str) -> str:
    text = _TAGS.sub("", text)
    return " ".join(text.replace("&nbsp;", " ").split()).strip()


def load_subtitles(path: str | Path) -> list[Cue]:
    path = Path(path)
    raw = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    if path.suffix.lower() == ".vtt":
        raw = re.sub(r"^WEBVTT[^\n]*\n+", "", raw)
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", raw.strip()):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        timeline = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timeline is None:
            continue
        left, right = lines[timeline].split("-->", 1)
        text = _clean(" ".join(lines[timeline + 1 :]))
        if text:
            cues.append(Cue(_seconds(left), _seconds(right.split()[0]), text))
    if not cues:
        raise ValueError("Nenhuma fala válida foi encontrada na legenda.")
    return cues


def format_srt_time(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def backup_subtitle(path: str | Path) -> Path | None:
    """Guarda uma cópia da legenda antes de sobrescrevê-la: ``aula.pt-BR.srt.bak``, ``.bak2``, ``.bak3``...

    Uma cópia anterior nunca é perdida; se a última já for igual ao arquivo, ela mesma é devolvida.
    """
    path = Path(path)
    if not path.exists():
        return None
    content, number = path.read_bytes(), 1
    while True:
        target = path.with_name(f"{path.name}.bak{number if number > 1 else ''}")
        if not target.exists():
            shutil.copy2(path, target)
            return target
        if target.read_bytes() == content:
            return target
        number += 1


def save_srt(cues: list[Cue], path: str | Path) -> Path:
    path = Path(path)
    body = "\n\n".join(
        f"{i}\n{format_srt_time(c.start)} --> {format_srt_time(c.end)}\n{c.text}"
        for i, c in enumerate(cues, 1)
    )
    path.write_text(body + "\n", encoding="utf-8")
    return path

