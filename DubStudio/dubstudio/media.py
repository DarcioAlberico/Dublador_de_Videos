from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable


def executable(name: str) -> str:
    local = Path(__file__).resolve().parent.parent / "bin" / f"{name}.exe"
    found = str(local) if local.exists() else shutil.which(name)
    if not found:
        raise RuntimeError(f"{name} não encontrado. Instale-o ou coloque o executável em bin/.")
    return found


def run(command: list[str], *, capture: bool = False) -> subprocess.CompletedProcess[str]:
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    return subprocess.run(
        command, check=True, text=True, encoding="utf-8", errors="replace",
        capture_output=capture, creationflags=flags,
    )


def duration(path: str | Path) -> float:
    result = run([
        executable("ffprobe"), "-v", "error", "-show_entries", "format=duration",
        "-of", "json", str(path),
    ], capture=True)
    return float(json.loads(result.stdout)["format"]["duration"])


def check_dub(video: str | Path, dubbed: str | Path, tolerance: float = 2.0) -> str | None:
    """Confere um vídeo dublado com o original. Devolve o problema encontrado, ou None se está tudo certo."""
    try:
        result = run([
            executable("ffprobe"), "-v", "error", "-show_entries", "format=duration:stream=codec_type",
            "-of", "json", str(dubbed),
        ], capture=True)
        data = json.loads(result.stdout)
        length = float(data["format"]["duration"])
    except (subprocess.CalledProcessError, KeyError, ValueError):
        return "arquivo incompleto ou ilegível"
    kinds = [stream.get("codec_type") for stream in data.get("streams", [])]
    if "video" not in kinds:
        return "sem imagem"
    if "audio" not in kinds:
        return "sem áudio"
    expected = duration(video)
    if abs(expected - length) > tolerance:
        return f"duração diferente do original ({length:.0f} s em vez de {expected:.0f} s)"
    return None


def extract_audio(video: str | Path, wav: str | Path) -> None:
    run([executable("ffmpeg"), "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", str(wav)])


STALL_SECONDS = 120


def mux_dub(
    video: str | Path, speech: str | Path, output: str | Path, original_volume: float,
    progress: Callable[[float], None] = lambda _: None,
) -> None:
    total = duration(video)
    if original_volume <= 0.005:
        # Sem o áudio original não há o que misturar. Além de mais rápido, evita um travamento do
        # FFmpeg 9 que, em alguns vídeos (Lesson 11 do curso de finais de torre), parava para sempre
        # ao misturar o áudio original com cópia direta do vídeo.
        audio = ["-map", "1:a:0", "-t", f"{total:.3f}"] if total > 0 else ["-map", "1:a:0", "-shortest"]
        command = [executable("ffmpeg"), "-y", "-i", str(video), "-i", str(speech), "-map", "0:v:0", *audio]
    else:
        command = [
            executable("ffmpeg"), "-y", "-i", str(video), "-i", str(speech),
            "-filter_complex", f"[0:a]volume={original_volume:.2f}[original];[original][1:a]amix=inputs=2:duration=first:normalize=0[mix]",
            "-map", "0:v:0", "-map", "[mix]", "-shortest",
        ]
    command += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                "-progress", "pipe:1", "-nostats", str(output)]
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", creationflags=flags)
    assert process.stdout is not None
    # Vigia: se o tempo de saída não avança por STALL_SECONDS, o FFmpeg travou; encerra em vez de esperar para sempre.
    state = {"time": -1, "changed": time.monotonic(), "stalled": False}
    done = threading.Event()

    def watchdog() -> None:
        while not done.wait(5):
            if time.monotonic() - state["changed"] > STALL_SECONDS:
                state["stalled"] = True
                process.kill()
                return

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        for line in process.stdout:
            key, _, value = line.strip().partition("=")
            if key in {"out_time_us", "out_time_ms"} and value.isdigit():
                if int(value) != state["time"]:
                    state["time"], state["changed"] = int(value), time.monotonic()
                if total > 0:
                    # FFmpeg usa microssegundos para ambos os nomes em versões recentes.
                    progress(min(1.0, int(value) / 1_000_000 / total))
        code = process.wait()
    finally:
        done.set()
    if state["stalled"]:
        raise RuntimeError(f"O FFmpeg travou ao montar o vídeo dublado (sem avanço por {STALL_SECONDS} s).")
    if code != 0:
        raise RuntimeError("O FFmpeg não conseguiu montar o vídeo dublado.")
    progress(1.0)
