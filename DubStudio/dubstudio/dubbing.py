from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from .chess_terms import speakable
from .media import check_dub, duration as media_duration, executable, mux_dub, run
from .subtitles import Cue, load_subtitles


SAMPLE_RATE = 24000
GAP_SECONDS = 0.08      # silêncio mínimo antes da próxima fala
TAIL_SECONDS = 1.5      # quanto a última fala pode passar do fim da legenda
MAX_VOICE_SPEED = 1.35  # acima disso a voz gerada mais rápida perde naturalidade


@dataclass(frozen=True)
class Timing:
    """Como a fala se encaixa no tempo da legenda (Preferências → Tempo da dublagem)."""

    use_pauses: bool = True
    gap_seconds: float = GAP_SECONDS
    tail_seconds: float = TAIL_SECONDS
    max_voice_speed: float = MAX_VOICE_SPEED

    @classmethod
    def coerce(cls, value: "Timing | dict | None") -> "Timing":
        if isinstance(value, cls):
            return value
        if not value:
            return cls()
        known = {k: value[k] for k in ("use_pauses", "gap_seconds", "tail_seconds", "max_voice_speed") if k in value}
        return cls(**known)


def speech_windows(cues: list[Cue], total: float | None = None, timing: Timing | dict | None = None) -> list[float]:
    """Tempo disponível para cada fala: do início dela até pouco antes da próxima.

    A legenda do WhisperX cobre só o trecho falado; a pausa seguinte também pode
    ser usada pela dublagem, que costuma ser mais longa que o original. Com
    use_pauses desligado, cada fala fica no tempo exato da própria legenda.
    """
    timing = Timing.coerce(timing)
    windows: list[float] = []
    for i, cue in enumerate(cues):
        if not timing.use_pauses:
            windows.append(cue.duration)
            continue
        if i + 1 < len(cues):
            limit = cues[i + 1].start - timing.gap_seconds
        else:
            limit = cue.end + timing.tail_seconds
            if total:
                limit = min(limit, total)
        windows.append(max(cue.duration, limit - cue.start))
    return windows


def synthesize(
    pipeline, text: str, voice: str, speed: float, window: float, max_speed: float = MAX_VOICE_SPEED,
) -> np.ndarray | None:
    """Gera a fala; se não couber na janela, gera de novo com a voz mais rápida.

    Falar mais rápido no próprio Kokoro soa mais natural do que acelerar o áudio
    pronto com o FFmpeg, que fica só para o que ainda sobrar.
    """
    def render(rate: float) -> np.ndarray | None:
        pieces = [np.asarray(audio, dtype=np.float32) for _, _, audio in pipeline(text, voice=voice, speed=rate)]
        return np.concatenate(pieces) if pieces else None

    audio = render(speed)
    if audio is None:
        return None
    ratio = len(audio) / max(1.0, window * SAMPLE_RATE)
    faster = min(speed * ratio * 1.02, max(speed, max_speed))
    if ratio > 1.05 and faster > speed + 0.02:
        quicker = render(faster)
        if quicker is not None:
            audio = quicker
    return audio


def _fit_audio(audio: np.ndarray, available: float, temp: Path, index: int) -> np.ndarray:
    maximum = max(1, int(available * SAMPLE_RATE))
    if len(audio) <= maximum:
        return audio
    source = temp / f"raw_{index:05}.wav"
    fitted = temp / f"fit_{index:05}.wav"
    sf.write(source, audio, SAMPLE_RATE)
    ratio = len(audio) / maximum
    filters: list[str] = []
    while ratio > 2.0:
        filters.append("atempo=2.0")
        ratio /= 2.0
    filters.append(f"atempo={ratio:.5f}")
    run([executable("ffmpeg"), "-loglevel", "error", "-y", "-i", str(source), "-filter:a", ",".join(filters), "-ar", str(SAMPLE_RATE), str(fitted)])
    data, _ = sf.read(fitted, dtype="float32")
    return data[:maximum]


def replace_output(video: Path, fresh: Path, output: Path) -> Path:
    """Troca o vídeo dublado antigo pelo novo, só depois de conferir o novo."""
    problem = check_dub(video, fresh)
    if problem:
        raise RuntimeError(f"O vídeo dublado saiu com problema: {problem}. O arquivo para conferir é {fresh.name}.")
    try:
        os.replace(fresh, output)
    except PermissionError as exc:
        raise RuntimeError(
            f"{output.name} está aberto em outro programa. A dublagem nova ficou em {fresh.name}: "
            "feche o vídeo e renomeie o arquivo."
        ) from exc
    return output


def dub(
    video: Path, subtitle: Path, output: Path, voice: str, speed: float, original_volume: float,
    progress: Callable[[str, int], None], chess: bool = False, timing: Timing | dict | None = None,
) -> Path:
    timing = Timing.coerce(timing)
    try:
        from kokoro import KPipeline
    except ImportError as exc:
        raise RuntimeError("Kokoro não está instalado. Execute instalar.bat novamente.") from exc

    cues = load_subtitles(subtitle)
    total_duration = media_duration(video)
    windows = speech_windows(cues, total_duration, timing)
    timeline = np.zeros(int((total_duration + 0.5) * SAMPLE_RATE), dtype=np.float32)
    progress("Carregando voz neural PT-BR (primeiro uso pode baixar o modelo)…", 1)
    pipeline = KPipeline(lang_code="p")
    with tempfile.TemporaryDirectory(prefix="dubstudio_", dir=str(video.parent)) as folder:
        temp = Path(folder)
        for i, (cue, window) in enumerate(zip(cues, windows), 1):
            progress(f"Gerando fala {i}/{len(cues)}", round(i / len(cues) * 88))
            text = speakable(cue.text) if chess else cue.text
            audio = synthesize(pipeline, text, voice, speed, window, timing.max_voice_speed)
            if audio is None:
                continue
            audio = _fit_audio(audio, window, temp, i)
            start = int(cue.start * SAMPLE_RATE)
            end = min(len(timeline), start + len(audio))
            if end > start:
                timeline[start:end] += audio[: end - start]
        peak = float(np.max(np.abs(timeline))) if timeline.size else 0
        if peak > 0.98:
            timeline *= 0.98 / peak
        speech = temp / "dublagem.wav"
        sf.write(speech, timeline, SAMPLE_RATE, subtype="PCM_16")
        progress("Mesclando a dublagem com o vídeo…", 94)
        # Nunca grava por cima do vídeo dublado que já existe: se algo falhar no meio, o antigo continua inteiro.
        fresh = output.with_name(f"{output.stem}.novo{output.suffix}")
        mux_dub(video, speech, fresh, original_volume, lambda ratio: progress("Montando imagem e áudio…", 94 + round(ratio * 6)))
    replace_output(video, fresh, output)
    progress("Dublagem concluída.", 100)
    return output
