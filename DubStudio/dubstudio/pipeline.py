"""Transcrever → traduzir → dublar um vídeo inteiro, usado pela fila de dublagem.

Os nomes seguem o resto do aplicativo: ``aula.en.srt`` (original), ``aula.pt-BR.srt``
(tradução) e ``aula_DUBLADO.mp4`` (sufixo configurável).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v"}


class Cancelled(Exception):
    """A fila foi interrompida pelo usuário entre duas etapas."""


@dataclass
class JobOptions:
    whisper_model: str = "medium"
    source_language: str = ""          # "" = detectar
    device: str = "auto"
    engine: str = "local"
    gemini_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    chess: bool = True
    voice: str = "pf_dora"
    speed: float = 1.0
    original_volume: float = 0.0       # 0–1
    reuse_transcript: bool = True
    reuse_translation: bool = True     # dubla a partir da aula.pt-BR.srt que já existe (revisada ou não)
    output_suffix: str = "_DUBLADO"
    timing: dict | None = None         # gap_seconds, tail_seconds, max_voice_speed, use_pauses


def natural_key(path: Path):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(path))]


def find_videos(folder: Path, suffix: str = "_DUBLADO") -> list[Path]:
    """Vídeos da pasta e subpastas, em ordem natural, sem as cópias já dubladas."""
    return sorted(
        (p for p in folder.rglob("*")
         if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
         and not p.stem.endswith((suffix, suffix + ".novo"))),
        key=natural_key,
    )


def output_path(video: Path, suffix: str = "_DUBLADO") -> Path:
    return video.with_name(video.stem + suffix + ".mp4")


def translation_path(video: Path) -> Path:
    return video.with_name(f"{video.stem}.pt-BR.srt")


def existing_translation(video: Path) -> Path | None:
    """A legenda PT-BR do vídeo, se existir e tiver pelo menos uma fala."""
    from .subtitles import load_subtitles

    path = translation_path(video)
    try:
        load_subtitles(path)
    except (OSError, ValueError):
        return None
    return path


def dub_is_outdated(video: Path, suffix: str = "_DUBLADO") -> bool:
    """A legenda PT-BR foi mudada depois da dublagem: o vídeo dublado ainda fala o texto antigo."""
    output, subtitle = output_path(video, suffix), translation_path(video)
    return output.exists() and subtitle.exists() and subtitle.stat().st_mtime > output.stat().st_mtime


def existing_transcript(video: Path) -> tuple[Path, str] | None:
    """Uma legenda original já gerada (aula.en.srt, aula.es.srt...), que não seja a tradução."""
    for candidate in sorted(video.parent.glob(f"{glob_escape(video.stem)}.*.srt")):
        language = candidate.name[len(video.stem) + 1 : -len(".srt")]
        if re.fullmatch(r"[a-z]{2}", language) and language != "pt":
            return candidate, language
    return None


def glob_escape(text: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", text)


def process_video(
    video: Path, options: JobOptions, status: Callable[[str], None], percent: Callable[[int], None],
    should_stop: Callable[[], bool] = lambda: False,
) -> Path:
    """Gera legenda original, tradução PT-BR e o MP4 dublado. Devolve o MP4.

    Com ``reuse_translation`` (padrão), uma ``aula.pt-BR.srt`` que já existe é dublada como está:
    ela pode ter sido revisada, e traduzir de novo jogaria a revisão fora.
    """
    def checkpoint():
        if should_stop():
            raise Cancelled()

    translated = existing_translation(video) if options.reuse_translation else None
    if translated:
        status(f"Dublando a partir de {translated.name}")
        percent(55)
    else:
        translated = _transcribe_and_translate(video, options, status, percent, checkpoint)
    checkpoint()

    # 3. Dublagem
    from .dubbing import dub

    output = output_path(video, options.output_suffix)
    extra = {"timing": options.timing} if options.timing else {}
    dub(
        video, translated, output, options.voice, options.speed, options.original_volume,
        lambda text, p: (status(text), percent(55 + round(p * 0.45))), options.chess, **extra,
    )
    percent(100)
    return output


def _transcribe_and_translate(
    video: Path, options: JobOptions, status: Callable[[str], None], percent: Callable[[int], None],
    checkpoint: Callable[[], None],
) -> Path:
    from .subtitles import backup_subtitle

    # 1. Transcrição (ou reaproveita a existente)
    found = existing_transcript(video) if options.reuse_transcript else None
    if found:
        original, language = found
        status(f"Reaproveitando a transcrição {original.name}")
        percent(40)
    else:
        from .transcriber import transcribe

        device = options.device
        if device == "auto":
            import torch
            device = "cuda" if torch.cuda.is_available() else "cpu"
        produced, language = transcribe(
            video, options.whisper_model, options.source_language or None, device, status,
            lambda p: percent(round(p * 0.4)), chess=options.chess,
        )
        original = video.with_name(f"{video.stem}.{language}.srt")
        backup_subtitle(original)
        produced.replace(original)
    checkpoint()

    # 2. Tradução
    translated = translation_path(video)
    backup_subtitle(translated)
    if language == "pt":
        from .subtitles import load_subtitles, save_srt
        save_srt(load_subtitles(original), translated)
    elif options.engine == "gemini":
        from .gemini_translator import translate_cues_gemini
        from .subtitles import load_subtitles, save_srt
        cues = translate_cues_gemini(
            load_subtitles(original), language, options.gemini_key, status,
            lambda p: percent(40 + round(p * 0.15)), model=options.gemini_model, chess=options.chess,
        )
        save_srt(cues, translated)
    else:
        from .translator import translate_file
        translate_file(original, translated, language, "pt", status, lambda p: percent(40 + round(p * 0.15)), chess=options.chess)
    return translated
