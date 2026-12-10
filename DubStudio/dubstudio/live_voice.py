from __future__ import annotations

import hashlib
import queue
import tempfile
from pathlib import Path

import soundfile as sf
from PySide6.QtCore import QThread, Signal

from .chess_terms import speakable
from .dubbing import MAX_VOICE_SPEED, SAMPLE_RATE, _fit_audio, synthesize
from .subtitles import Cue


class LiveVoiceWorker(QThread):
    ready = Signal(int, str)
    failed = Signal(str)
    activity = Signal(str)

    def __init__(self, cache_dir: Path, voice: str, speed: float, chess: bool = False,
                 max_voice_speed: float = MAX_VOICE_SPEED):
        super().__init__()
        self.max_voice_speed = max_voice_speed
        self.chess = chess
        self.cache_dir = cache_dir
        self.voice = voice
        self.speed = speed
        self.requests: queue.Queue[tuple[int, Cue, float] | None] = queue.Queue()
        self.queued: set[int] = set()

    def request(self, index: int, cue: Cue, window: float | None = None):
        """Pede a fala; window é o tempo disponível até a próxima (speech_windows)."""
        if index not in self.queued:
            self.queued.add(index)
            self.requests.put((index, cue, window or cue.duration))

    def prioritize(self, items: list[tuple[int, Cue, float]]):
        """Remove trabalhos pendentes da posição antiga e prioriza a busca atual."""
        with self.requests.mutex:
            self.requests.queue.clear()
        self.queued.clear()
        for index, cue, window in items:
            self.request(index, cue, window)

    def stop(self):
        self.requests.put(None)

    def _spoken(self, cue: Cue) -> str:
        """Texto enviado à voz: a notação de xadrez é escrita por extenso."""
        return speakable(cue.text) if self.chess else cue.text

    def _path(self, cue: Cue, window: float) -> Path:
        key = hashlib.sha1(f"{self.voice}|{self.speed}|{self.max_voice_speed}|{window:.3f}|{self._spoken(cue)}".encode("utf-8")).hexdigest()
        return self.cache_dir / f"{key}.wav"

    def run(self):
        try:
            from kokoro import KPipeline
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            pipeline = KPipeline(lang_code="p", repo_id="hexgrad/Kokoro-82M")
            with tempfile.TemporaryDirectory(prefix="live_voice_", dir=str(self.cache_dir)) as folder:
                temp = Path(folder)
                while True:
                    item = self.requests.get()
                    if item is None:
                        return
                    index, cue, window = item
                    output = self._path(cue, window)
                    if not output.exists():
                        self.activity.emit(f"Preparando voz: {cue.text[:55]}…")
                        audio = synthesize(pipeline, self._spoken(cue), self.voice, self.speed, window, self.max_voice_speed)
                        if audio is not None:
                            audio = _fit_audio(audio, window, temp, index)
                            sf.write(output, audio, SAMPLE_RATE, subtype="PCM_16")
                    if output.exists():
                        self.ready.emit(index, str(output))
        except Exception as exc:
            self.failed.emit(str(exc))
