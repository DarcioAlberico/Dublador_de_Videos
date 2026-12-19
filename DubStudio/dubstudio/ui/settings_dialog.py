"""Janela de preferências: transcrição, tradução, voz, tempo da dublagem e fila."""
from __future__ import annotations

import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from ..settings import DEVICES, ENGINES, SOURCE_LANGUAGES, VOICES, WHISPER_MODELS, Settings

SAMPLE_TEXT = "As brancas jogam cavalo éfe três, e as pretas respondem com o roque pequeno."


def _combo(items: list[tuple[str, str]], current: str) -> QComboBox:
    box = QComboBox()
    for label, value in items:
        box.addItem(label, value)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("muted")
    label.setWordWrap(True)
    return label


_PIPELINE = None
_PIPELINE_LOCK = threading.Lock()
_RUNNING: set["VoiceSampleThread"] = set()   # amostras que continuam depois de a janela fechar


def _sample_pipeline():
    """Carrega o Kokoro uma vez só; as amostras seguintes saem em poucos segundos."""
    global _PIPELINE
    with _PIPELINE_LOCK:
        if _PIPELINE is None:
            from kokoro import KPipeline
            _PIPELINE = KPipeline(lang_code="p", repo_id="hexgrad/Kokoro-82M")
        return _PIPELINE


class VoiceSampleThread(QThread):
    """Gera uma frase de exemplo com a voz escolhida sem travar a janela."""

    ready = Signal(str)
    failed = Signal(str)

    def __init__(self, voice: str, speed: float, text: str):
        super().__init__()
        self.voice, self.speed, self.text = voice, speed, text
        _RUNNING.add(self)
        self.finished.connect(lambda: _RUNNING.discard(self))

    def run(self):
        try:
            import numpy as np
            import soundfile as sf

            pipeline = _sample_pipeline()
            pieces = [np.asarray(a, dtype=np.float32) for _, _, a in pipeline(self.text, voice=self.voice, speed=self.speed)]
            if not pieces:
                raise RuntimeError("a voz não gerou áudio para este texto")
            # Nome novo a cada vez: o player não reaproveita um arquivo antigo com o mesmo nome.
            path = Path(tempfile.gettempdir()) / f"dubstudio_amostra_{int(time.time() * 1000)}.wav"
            for old in path.parent.glob("dubstudio_amostra_*.wav"):
                try:
                    old.unlink()
                except OSError:
                    pass  # a amostra anterior ainda está aberta no player; sai na próxima vez
            sf.write(path, np.concatenate(pieces), 24000, subtype="PCM_16")
            self.ready.emit(str(path))
        except Exception as exc:
            self.failed.emit(str(exc))


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferências")
        self.resize(720, 600)
        self.original = settings
        self.sample_thread: VoiceSampleThread | None = None
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.audio.setVolume(1.0)
        self.player.errorOccurred.connect(lambda _e, text: self.sample_status.setText(f"Não consegui tocar: {text}"))
        self.player.playbackStateChanged.connect(self._sample_state)
        self.sample_started = 0.0
        self.sample_timer = QTimer(self)
        self.sample_timer.setInterval(500)
        self.sample_timer.timeout.connect(self._sample_tick)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        title = QLabel("Preferências")
        title.setObjectName("heading")
        layout.addWidget(title)
        layout.addWidget(_note("Ficam salvas em configuracoes.json, na pasta do programa, e valem ao abrir o DubStudio."))
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._build_transcription(settings)
        self._build_translation(settings)
        self._build_voice(settings)
        self._build_timing(settings)
        self._build_batch(settings)

        buttons = QHBoxLayout()
        reset = QPushButton("Restaurar padrões")
        reset.clicked.connect(self.restore_defaults)
        buttons.addWidget(reset)
        buttons.addStretch()
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Salvar")
        save.setObjectName("primary")
        save.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _page(self, title: str) -> QFormLayout:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(16, 16, 16, 16)
        form.setVerticalSpacing(12)
        self.tabs.addTab(page, title)
        return form

    def _build_transcription(self, s: Settings):
        form = self._page("Transcrição")
        self.whisper_model = _combo([(m, m) for m in WHISPER_MODELS], s.whisper_model)
        self.source_language = _combo(SOURCE_LANGUAGES, s.source_language)
        self.device = _combo(DEVICES, s.device)
        form.addRow("Modelo WhisperX", self.whisper_model)
        form.addRow("", _note("medium é o equilíbrio entre qualidade e memória; large-v3 pode faltar memória em vídeos longos."))
        form.addRow("Idioma original", self.source_language)
        form.addRow("", _note("Escolher o idioma (em vez de detectar) ativa a dica de vocabulário de xadrez na transcrição."))
        form.addRow("Processar em", self.device)

    def _build_translation(self, s: Settings):
        form = self._page("Tradução")
        self.engine = _combo(ENGINES, s.translation_engine)
        self.gemini_model = QLineEdit(s.gemini_model)
        self.chess_mode = QCheckBox("Vídeo de xadrez (glossário, notação brasileira e lances por extenso)")
        self.chess_mode.setChecked(s.chess_mode)
        form.addRow("Motor padrão", self.engine)
        form.addRow("Modelo do Gemini", self.gemini_model)
        form.addRow("", _note("A chave do Gemini não é salva: digite-a na tela principal ou defina GEMINI_API_KEY no Windows."))
        form.addRow("Assunto", self.chess_mode)

    def _build_voice(self, s: Settings):
        form = self._page("Voz")
        self.voice = _combo(VOICES, s.voice)
        self.speed = QDoubleSpinBox(minimum=0.7, maximum=1.4, singleStep=0.05, value=s.speed)
        self.original_volume = QSpinBox(minimum=0, maximum=100, value=s.original_volume, suffix=" %")
        self.player_volume = QSpinBox(minimum=0, maximum=100, value=s.player_volume, suffix=" %")
        sample = QHBoxLayout()
        self.sample_text = QLineEdit(SAMPLE_TEXT)
        self.sample_button = QPushButton("▶ Testar voz")
        self.sample_button.clicked.connect(self.play_sample)
        sample.addWidget(self.sample_text, 1)
        sample.addWidget(self.sample_button)
        self.sample_status = _note("")
        form.addRow("Voz", self.voice)
        form.addRow("Velocidade", self.speed)
        form.addRow("Amostra", sample)
        form.addRow("", self.sample_status)
        form.addRow("Áudio original ao fundo", self.original_volume)
        form.addRow("", _note("Na voz ao vivo e no MP4 exportado pela tela principal. 0 % = só a dublagem."))
        form.addRow("Volume do player", self.player_volume)

    def _build_timing(self, s: Settings):
        form = self._page("Tempo da dublagem")
        self.use_pauses = QCheckBox("A fala pode ocupar a pausa até a próxima legenda")
        self.use_pauses.setChecked(s.use_pauses)
        self.max_voice_speed = QDoubleSpinBox(minimum=1.0, maximum=1.6, singleStep=0.05, value=s.max_voice_speed, suffix=" ×")
        self.gap_seconds = QDoubleSpinBox(minimum=0.0, maximum=1.0, singleStep=0.02, value=s.gap_seconds, suffix=" s")
        self.tail_seconds = QDoubleSpinBox(minimum=0.0, maximum=5.0, singleStep=0.25, value=s.tail_seconds, suffix=" s")
        form.addRow("", self.use_pauses)
        form.addRow("Voz mais rápida até", self.max_voice_speed)
        form.addRow("", _note("Quando a fala não cabe, a voz é gerada mais rápida até este limite; o resto é acelerado no áudio."))
        form.addRow("Silêncio entre falas", self.gap_seconds)
        form.addRow("Última fala pode passar", self.tail_seconds)
        form.addRow("", _note("Quanto a última fala do vídeo pode passar do fim da legenda dela."))

    def _build_batch(self, s: Settings):
        form = self._page("Dublar pasta")
        self.batch_skip_done = QCheckBox("Pular vídeos que já têm versão dublada")
        self.batch_skip_done.setChecked(s.batch_skip_done)
        self.batch_reuse = QCheckBox("Reaproveitar transcrição já existente (aula.en.srt)")
        self.batch_reuse.setChecked(s.batch_reuse_transcript)
        self.batch_reuse_translation = QCheckBox("Dublar a legenda PT-BR já existente, sem traduzir de novo")
        self.batch_reuse_translation.setChecked(s.batch_reuse_translation)
        self.batch_original_volume = QSpinBox(minimum=0, maximum=100, value=s.batch_original_volume, suffix=" %")
        self.output_suffix = QLineEdit(s.output_suffix)
        form.addRow("", self.batch_skip_done)
        form.addRow("", self.batch_reuse)
        form.addRow("", self.batch_reuse_translation)
        form.addRow("Áudio original ao fundo", self.batch_original_volume)
        form.addRow("Sufixo do arquivo", self.output_suffix)
        form.addRow("", _note("Aula.mp4 vira Aula_DUBLADO.mp4. Vídeos com este sufixo não entram na fila."))

    def result_settings(self) -> Settings:
        return replace(
            self.original,
            whisper_model=self.whisper_model.currentData(),
            source_language=self.source_language.currentData(),
            device=self.device.currentData(),
            translation_engine=self.engine.currentData(),
            gemini_model=self.gemini_model.text().strip() or "gemini-3.5-flash",
            chess_mode=self.chess_mode.isChecked(),
            voice=self.voice.currentData(),
            speed=round(self.speed.value(), 2),
            original_volume=self.original_volume.value(),
            player_volume=self.player_volume.value(),
            use_pauses=self.use_pauses.isChecked(),
            max_voice_speed=round(self.max_voice_speed.value(), 2),
            gap_seconds=round(self.gap_seconds.value(), 2),
            tail_seconds=round(self.tail_seconds.value(), 2),
            batch_skip_done=self.batch_skip_done.isChecked(),
            batch_reuse_transcript=self.batch_reuse.isChecked(),
            batch_reuse_translation=self.batch_reuse_translation.isChecked(),
            batch_original_volume=self.batch_original_volume.value(),
            output_suffix=self.output_suffix.text().strip() or "_DUBLADO",
        ).clamp()

    def restore_defaults(self):
        keep = {"last_folder": self.original.last_folder}
        fresh = SettingsDialog(Settings(**keep))
        for name in ("whisper_model", "source_language", "device", "engine", "voice"):
            getattr(self, name).setCurrentIndex(getattr(fresh, name).currentIndex())
        for name in ("speed", "original_volume", "player_volume", "max_voice_speed", "gap_seconds",
                     "tail_seconds", "batch_original_volume"):
            getattr(self, name).setValue(getattr(fresh, name).value())
        for name in ("chess_mode", "use_pauses", "batch_skip_done", "batch_reuse", "batch_reuse_translation"):
            getattr(self, name).setChecked(getattr(fresh, name).isChecked())
        self.gemini_model.setText(fresh.gemini_model.text())
        self.output_suffix.setText(fresh.output_suffix.text())
        fresh.deleteLater()

    def play_sample(self):
        if self.sample_thread and self.sample_thread.isRunning():
            return
        self.player.stop()
        self.sample_button.setEnabled(False)
        self.sample_button.setText("Gerando…")
        self.sample_started = time.monotonic()
        self._sample_tick()
        self.sample_timer.start()
        self.sample_thread = VoiceSampleThread(self.voice.currentData(), self.speed.value(), self.sample_text.text() or SAMPLE_TEXT)
        self.sample_thread.ready.connect(self._sample_ready)
        self.sample_thread.failed.connect(self._sample_failed)
        self.sample_thread.start()

    def _sample_tick(self):
        seconds = int(time.monotonic() - self.sample_started)
        first = _PIPELINE is None
        hint = " — a primeira vez carrega a voz e pode levar até 1 minuto" if first else ""
        self.sample_status.setText(f"Gerando amostra… {seconds} s{hint}")

    def _sample_done(self):
        self.sample_timer.stop()
        self.sample_button.setEnabled(True)
        self.sample_button.setText("▶ Testar voz")

    def _sample_ready(self, path: str):
        self._sample_done()
        self.sample_status.setText("Tocando amostra.")
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def _sample_state(self, state):
        if state == QMediaPlayer.StoppedState and self.sample_status.text() == "Tocando amostra.":
            self.sample_status.setText("Amostra tocada. Mude a voz ou a velocidade e teste de novo.")

    def _sample_failed(self, message: str):
        self._sample_done()
        self.sample_status.setText(f"Não foi possível gerar a amostra: {message}")

    def done(self, result):
        self.player.stop()
        self.sample_timer.stop()
        if self.sample_thread and self.sample_thread.isRunning():
            # Não trava a janela esperando: a amostra termina sozinha e é descartada.
            self.sample_thread.ready.disconnect()
            self.sample_thread.failed.disconnect()
        super().done(result)
