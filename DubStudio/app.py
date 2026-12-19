from __future__ import annotations

import os
import re
import sys
import time
import traceback
from pathlib import Path

# Mantém modelos e caches pesados dentro da pasta do aplicativo.
PROJECT_DIR = Path(__file__).resolve().parent
MODEL_CACHE = PROJECT_DIR / "models" / "cache"
MODEL_CACHE.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("HF_HOME", str(MODEL_CACHE / "huggingface"))
os.environ.setdefault("TORCH_HOME", str(MODEL_CACHE / "torch"))
os.environ.setdefault("XDG_CACHE_HOME", str(MODEL_CACHE))
os.environ.setdefault("PYTHONNOUSERSITE", "1")

from PySide6.QtCore import QObject, QThread, QUrl, Signal, Slot, QRectF, QSizeF, QTimer
from PySide6.QtGui import QAction, QColor, QPalette, QFont, QDesktopServices, QKeySequence
from PySide6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QMainWindow, QMessageBox, QProgressBar, QPushButton, QSlider, QLineEdit,
    QSpinBox, QDoubleSpinBox, QStackedWidget, QVBoxLayout, QWidget,
    QGraphicsView, QGraphicsScene, QGraphicsTextItem, QStyle, QScrollArea,
)
from PySide6.QtCore import Qt

from dubstudio import glossary_store
from dubstudio.chess_terms import GLOSSARY_PATH, load_glossary, postprocess_cues
from dubstudio.settings import ENGINES, SOURCE_LANGUAGES, VOICES, WHISPER_MODELS, load_settings, save_settings
from dubstudio.ui.batch_dialog import BatchDialog
from dubstudio.ui.glossary_dialog import GlossaryDialog
from dubstudio.ui.quick_correction import QuickCorrectionDialog
from dubstudio.ui.settings_dialog import SettingsDialog
from dubstudio.ui.style import APP_STYLE
from dubstudio.dubbing import Timing, dub, speech_windows
from dubstudio.live_voice import LiveVoiceWorker
from dubstudio.subtitles import backup_subtitle, load_subtitles, save_srt
from dubstudio.transcriber import transcribe
from dubstudio.translator import detect_subtitle_language, translate_file
from dubstudio.gemini_translator import translate_file_gemini


class VideoCanvas(QGraphicsView):
    """Renderiza vídeo e legenda na mesma cena, evitando o overlay nativo do Windows."""

    fullscreenRequested = Signal()

    def __init__(self):
        super().__init__()
        self.setStyleSheet("background:#050407;border:0;border-radius:9px")
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scene = QGraphicsScene(self)
        self.scene.setSceneRect(0, 0, 1280, 720)
        self.setScene(self.scene)
        self.video_item = QGraphicsVideoItem()
        self.video_item.setSize(QSizeF(1280, 720))
        self.scene.addItem(self.video_item)
        self.subtitle_item = QGraphicsTextItem()
        self.subtitle_item.setZValue(10)
        self.subtitle_item.setDefaultTextColor(Qt.white)
        font = QFont("Segoe UI", 20, QFont.Bold)
        self.subtitle_item.setFont(font)
        self.subtitle_item.setTextWidth(1120)
        self.subtitle_item.setPos(80, 570)
        self.scene.addItem(self.subtitle_item)
        self.setSubtitle("")

    def setSubtitle(self, text: str):
        if not text:
            self.subtitle_item.setHtml("")
            return
        import html
        safe = html.escape(text)
        self.subtitle_item.setHtml(
            "<div align='center'><span style='color:white;background-color:rgba(0,0,0,175);"
            "padding:5px;'>" + safe + "</span></div>"
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fitInView(self.scene.sceneRect(), Qt.KeepAspectRatio)

    def mouseDoubleClickEvent(self, event):
        self.fullscreenRequested.emit()
        event.accept()


class Worker(QObject):
    done = Signal(object)
    failed = Signal(str)
    status = Signal(str)
    progress = Signal(int)

    def __init__(self, function):
        super().__init__()
        self.function = function

    @Slot()
    def run(self):
        try:
            self.done.emit(self.function(self))
        except Exception as exc:
            traceback.print_exc()
            self.failed.emit(str(exc))


class JumpSlider(QSlider):
    """Barra de tempo que aceita clique direto, além de arrastar."""

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            value = QStyle.sliderValueFromPosition(
                self.minimum(), self.maximum(), round(event.position().x()), max(1, self.width())
            )
            self.setValue(value)
            self.sliderMoved.emit(value)
            event.accept()
            return
        super().mousePressEvent(event)


class DubStudio(QMainWindow):
    def __init__(self):
        super().__init__()
        self.video: Path | None = None
        self.subtitle: Path | None = None
        self.thread: QThread | None = None
        self.cues = []
        self.live_worker: LiveVoiceWorker | None = None
        self.live_ready: dict[int, Path] = {}
        self.live_spoken: set[int] = set()
        self.last_position = 0
        self.pending_live_play = False
        self.playlist: list[Path] = []
        self.playlist_index = -1
        self.subtitle_files: list[Path | None] = [None]
        self.video_fullscreen = False
        self.process_started = 0.0
        self.review_dialog = None
        self.review_stop_at: int | None = None   # fim do trecho tocado pela janela de revisão (ms)
        self.settings = load_settings()
        self.setWindowTitle("DubStudio Local")
        self.resize(1280, 800)
        self.setMinimumSize(820, 600)
        self._build()
        self._build_menu()
        self._apply_settings()

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(24, 18, 24, 22)
        outer.setSpacing(14)

        head = QHBoxLayout()
        brand = QLabel("DubStudio <span style='color:#a66cff'>Local</span>")
        self.brand_label = brand
        brand.setObjectName("title")
        head.addWidget(brand)
        head.addStretch()
        privacy = QLabel("● 100% local • seus arquivos não saem do computador")
        self.privacy_label = privacy
        privacy.setObjectName("muted")
        head.addWidget(privacy)
        outer.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        outer.addLayout(body, 1)

        player_card = QFrame(objectName="card")
        player_layout = QVBoxLayout(player_card)
        player_layout.setContentsMargins(12, 12, 12, 12)
        lesson_bar = QHBoxLayout()
        self.lesson_label = QLabel("Nenhuma aula selecionada")
        self.lesson_label.setObjectName("muted")
        self.lesson_label.setWordWrap(True)
        lesson_bar.addWidget(self.lesson_label, 1)
        self.previous_button = QPushButton("◀ Aula")
        self.previous_button.clicked.connect(lambda: self.change_lesson(-1))
        self.next_button = QPushButton("Próxima ▶")
        self.next_button.clicked.connect(lambda: self.change_lesson(1))
        lesson_bar.addWidget(self.previous_button)
        lesson_bar.addWidget(self.next_button)
        player_layout.addLayout(lesson_bar)
        self.video_canvas = VideoCanvas()
        self.video_canvas.fullscreenRequested.connect(self.toggle_video_fullscreen)
        player_layout.addWidget(self.video_canvas, 1)
        controls = QHBoxLayout()
        self.play_button = QPushButton("▶")
        self.play_button.setFixedWidth(50)
        self.play_button.clicked.connect(self.toggle_play)
        controls.addWidget(self.play_button)
        self.timeline = JumpSlider(Qt.Horizontal)
        self.timeline.sliderMoved.connect(lambda p: self.player.setPosition(p))
        controls.addWidget(self.timeline, 1)
        self.time_label = QLabel("00:00 / 00:00")
        controls.addWidget(self.time_label)
        self.mute_button = QPushButton("🔊")
        self.mute_button.setCheckable(True)
        self.mute_button.setFixedWidth(46)
        self.mute_button.toggled.connect(self.toggle_mute)
        controls.addWidget(self.mute_button)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setFixedWidth(95)
        controls.addWidget(self.volume)
        controls.addWidget(QLabel("Original"))
        self.original_player_volume = QSlider(Qt.Horizontal)
        self.original_player_volume.setRange(0, 100)
        self.original_player_volume.setValue(18)
        self.original_player_volume.setToolTip("Volume do áudio original quando a dublagem estiver ativada")
        self.original_player_volume.setFixedWidth(90)
        controls.addWidget(self.original_player_volume)
        self.fullscreen_button = QPushButton("⛶")
        self.fullscreen_button.setToolTip("Tela cheia (F11)")
        self.fullscreen_button.setFixedWidth(46)
        self.fullscreen_button.clicked.connect(self.toggle_video_fullscreen)
        controls.addWidget(self.fullscreen_button)
        player_layout.addLayout(controls)
        media_options = QHBoxLayout()
        media_options.addWidget(QLabel("Velocidade"))
        self.playback_speed = QComboBox()
        for label, value in [("0,5×", .5), ("1×", 1.0), ("1,25×", 1.25), ("1,5×", 1.5), ("2×", 2.0), ("3×", 3.0)]:
            self.playback_speed.addItem(label, value)
        self.playback_speed.setCurrentIndex(1)
        self.playback_speed.currentIndexChanged.connect(lambda: self.player.setPlaybackRate(self.playback_speed.currentData()))
        media_options.addWidget(self.playback_speed)
        media_options.addWidget(QLabel("Áudio"))
        self.audio_tracks = QComboBox()
        self.audio_tracks.currentIndexChanged.connect(self.select_audio_track)
        media_options.addWidget(self.audio_tracks, 1)
        media_options.addWidget(QLabel("Legenda"))
        self.subtitle_tracks = QComboBox()
        self.subtitle_tracks.currentIndexChanged.connect(self.select_subtitle_track)
        media_options.addWidget(self.subtitle_tracks, 1)
        player_layout.addLayout(media_options)
        body.addWidget(player_card, 3)

        panel = QFrame(objectName="card")
        panel.setMinimumWidth(330)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(panel)
        scroll.setFixedWidth(375)
        scroll.setStyleSheet("QScrollArea { background:transparent; border:0; }")
        self.side_panel = scroll
        side = QVBoxLayout(panel)
        side.setContentsMargins(20, 20, 20, 20)
        side.setSpacing(12)
        side.addWidget(QLabel("<b>1. Arquivos</b>"))
        self.video_label = QLabel("Nenhum vídeo selecionado")
        self.video_label.setObjectName("muted")
        self.video_label.setWordWrap(True)
        side.addWidget(self.video_label)
        choose_video = QPushButton("Selecionar vídeo")
        choose_video.clicked.connect(self.select_video)
        side.addWidget(choose_video)
        choose_folder = QPushButton("Selecionar pasta de aulas")
        choose_folder.clicked.connect(self.select_folder)
        side.addWidget(choose_folder)
        self.subtitle_label = QLabel("Legenda: não selecionada")
        self.subtitle_label.setObjectName("muted")
        self.subtitle_label.setWordWrap(True)
        side.addWidget(self.subtitle_label)
        choose_sub = QPushButton("Importar SRT / VTT")
        choose_sub.clicked.connect(self.select_subtitle)
        side.addWidget(choose_sub)

        side.addSpacing(8)
        side.addWidget(QLabel("<b>2. Gerar legenda com WhisperX</b>"))
        transcribe_form = QFormLayout()
        self.transcribe_form = transcribe_form
        self.whisper_model = QComboBox()
        self.whisper_model.addItems(WHISPER_MODELS)
        self.source_language = QComboBox()
        for label, code in SOURCE_LANGUAGES:
            self.source_language.addItem(label, code)
        self.target_language = QComboBox()
        self.target_language.addItem("Português (Brasil)", "pt")
        self.target_language.addItem("Manter idioma original", "")
        self.translation_engine = QComboBox()
        for label, code in ENGINES:
            self.translation_engine.addItem(label, code)
        self.gemini_key = QLineEdit(os.getenv("GEMINI_API_KEY", ""))
        self.gemini_key.setEchoMode(QLineEdit.Password)
        self.gemini_key.setPlaceholderText("Chave GEMINI_API_KEY")
        self.gemini_key.setToolTip("A chave é usada somente nesta execução e não é salva pelo aplicativo")
        self.gemini_key.setVisible(False)
        self.gemini_notice = QLabel("Gemini envia o texto da legenda à internet; o nível gratuito tem limites.")
        self.gemini_notice.setObjectName("muted")
        self.gemini_notice.setWordWrap(True)
        self.gemini_notice.setVisible(False)
        self.translation_engine.currentIndexChanged.connect(self._translation_engine_changed)
        self.chess_mode = QCheckBox("Xadrez")
        self.chess_mode.setChecked(True)
        self.chess_mode.setToolTip(
            "Usa o glossário de xadrez: cavalo em vez de cavaleiro, dama em vez de rainha, "
            "notação brasileira (Cf3) e lances lidos por extenso pela voz. "
            "Para a dica de vocabulário do WhisperX, escolha o idioma original na lista."
        )
        edit_glossary = QPushButton("Glossário…")
        edit_glossary.setToolTip("Abre o editor do glossário de xadrez; as mudanças valem na próxima tradução")
        edit_glossary.clicked.connect(self.open_glossary)
        chess_row = QHBoxLayout()
        chess_row.addWidget(self.chess_mode, 1)
        chess_row.addWidget(edit_glossary)
        transcribe_form.addRow("Modelo", self.whisper_model)
        transcribe_form.addRow("Idioma original", self.source_language)
        transcribe_form.addRow("Legenda final", self.target_language)
        transcribe_form.addRow("Tradução", self.translation_engine)
        transcribe_form.addRow("Chave Gemini", self.gemini_key)
        transcribe_form.addRow("Assunto", chess_row)
        side.addLayout(transcribe_form)
        side.addWidget(self.gemini_notice)
        self.transcribe_button = QPushButton("Gerar e traduzir SRT")
        self.transcribe_button.setToolTip("Transcreve o vídeo, preserva o idioma original e cria a versão PT-BR")
        self.transcribe_button.clicked.connect(self.start_transcription)
        side.addWidget(self.transcribe_button)
        self.translate_button = QPushButton("Traduzir SRT → PT-BR")
        self.translate_button.setToolTip("Traduz a legenda carregada mantendo os mesmos timecodes")
        self.translate_button.clicked.connect(self.start_translation)
        side.addWidget(self.translate_button)
        self.review_button = QPushButton("Revisar legenda…")
        self.review_button.setToolTip("Original e tradução lado a lado, com avisos do que conferir antes de dublar")
        self.review_button.clicked.connect(self.open_review)
        side.addWidget(self.review_button)

        side.addSpacing(8)
        side.addWidget(QLabel("<b>3. Dublagem PT-BR</b>"))
        dub_form = QFormLayout()
        self.voice = QComboBox()
        for label, voice_id in VOICES:
            self.voice.addItem(label, voice_id)
        self.voice.setToolTip("As vozes PT priorizam pronúncia; vozes premium oferecem mais timbre e podem ter leve sotaque")
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.7, 1.4)
        self.speed.setSingleStep(0.05)
        self.speed.setValue(1.0)
        self.original_audio = QSpinBox()
        self.original_audio.setRange(0, 100)
        self.original_audio.setValue(18)
        self.original_audio.setSuffix(" %")
        self.original_audio.valueChanged.connect(self.update_original_volume)
        self.original_audio.valueChanged.connect(self.original_player_volume.setValue)
        self.original_player_volume.valueChanged.connect(self.original_audio.setValue)
        dub_form.addRow("Voz", self.voice)
        dub_form.addRow("Velocidade", self.speed)
        dub_form.addRow("Áudio original", self.original_audio)
        side.addLayout(dub_form)
        self.live_button = QPushButton("▶ Ativar voz ao vivo")
        self.live_button.setToolTip("Lê a legenda sincronizada durante a reprodução")
        self.live_button.setObjectName("primary")
        self.live_button.setCheckable(True)
        self.live_button.clicked.connect(self.toggle_live_dubbing)
        side.addWidget(self.live_button)
        self.dub_button = QPushButton("Exportar MP4")
        self.dub_button.setToolTip("Opcional: cria uma cópia com a dublagem incorporada")
        self.dub_button.clicked.connect(self.start_dubbing)
        side.addWidget(self.dub_button)
        batch_button = QPushButton("Dublar pasta inteira…")
        batch_button.setToolTip("Fila: transcreve, traduz e dubla todos os vídeos de uma pasta")
        batch_button.clicked.connect(self.open_batch)
        side.addWidget(batch_button)
        side.addStretch()
        body.addWidget(scroll)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        progress_row = QHBoxLayout()
        progress_row.addWidget(self.progress, 1)
        self.eta_label = QLabel("0% • aguardando")
        self.eta_label.setObjectName("muted")
        self.eta_label.setMinimumWidth(210)
        progress_row.addWidget(self.eta_label)
        outer.addLayout(progress_row)
        self.status = QLabel("Pronto. Selecione um vídeo para começar.")
        self.status.setObjectName("muted")
        outer.addWidget(self.status)

        self.audio = QAudioOutput()
        self.audio.setVolume(0.8)
        self.player = QMediaPlayer()
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video_canvas.video_item)
        self.player.positionChanged.connect(self._position)
        self.player.durationChanged.connect(lambda d: self.timeline.setRange(0, d))
        self.player.playbackStateChanged.connect(self._state)
        self.player.tracksChanged.connect(self.refresh_audio_tracks)
        self.volume.valueChanged.connect(lambda v: self.audio.setVolume(v / 100) if not self.live_button.isChecked() else None)
        self.dub_audio = QAudioOutput()
        self.dub_audio.setVolume(1.0)
        self.dub_player = QMediaPlayer()
        self.dub_player.setAudioOutput(self.dub_audio)
        self.process_timer = QTimer(self)
        self.process_timer.setInterval(1000)
        self.process_timer.timeout.connect(self._update_process_time)

    def _set_progress(self, value: int):
        self.progress.setValue(value)
        self._update_process_time()

    def _update_process_time(self):
        if not self.process_started:
            return
        elapsed = max(0, time.monotonic() - self.process_started)
        value = self.progress.value()
        elapsed_text = self._format_duration(elapsed)
        if 0 < value < 100:
            remaining = elapsed * (100 - value) / value
            eta = f"~{self._format_duration(remaining)} restantes"
        elif value >= 100:
            eta = "concluído"
        else:
            eta = "calculando…"
        self.eta_label.setText(f"{value}% • {elapsed_text} decorrido • {eta}")

    @staticmethod
    def _format_duration(seconds: float) -> str:
        total = max(0, round(seconds))
        hours, rest = divmod(total, 3600)
        minutes, secs = divmod(rest, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"

    def toggle_video_fullscreen(self):
        self.video_fullscreen = not self.video_fullscreen
        hidden = self.video_fullscreen
        for widget in (
            self.brand_label, self.privacy_label, self.side_panel, self.progress,
            self.eta_label, self.status, self.lesson_label, self.previous_button, self.next_button,
        ):
            widget.setVisible(not hidden)
        if hidden:
            self.fullscreen_button.setText("⛶")
            self.fullscreen_button.setToolTip("Sair da tela cheia (Esc)")
            self.showFullScreen()
        else:
            self.fullscreen_button.setText("⛶")
            self.fullscreen_button.setToolTip("Tela cheia (F11)")
            self.showNormal()
        self.video_canvas.fitInView(self.video_canvas.scene.sceneRect(), Qt.KeepAspectRatio)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F11:
            self.toggle_video_fullscreen()
            event.accept()
            return
        if event.key() == Qt.Key_Escape and self.video_fullscreen:
            self.toggle_video_fullscreen()
            event.accept()
            return
        if event.key() == Qt.Key_Space:
            self.toggle_play()
            event.accept()
            return
        super().keyPressEvent(event)

    def select_video(self):
        name, _ = QFileDialog.getOpenFileName(self, "Selecionar vídeo", "", "Vídeos (*.mp4 *.mkv *.avi *.mov *.webm *.m4v);;Todos (*.*)")
        if not name:
            return
        self.playlist = [Path(name)]
        self.playlist_index = 0
        self.load_video(Path(name))

    def load_video(self, path: Path):
        if self.live_button.isChecked():
            self.live_button.setChecked(False)
            self.toggle_live_dubbing(False)
        self.dub_player.stop()
        self.video = path
        self.video_label.setText(self.video.name)
        parent = self.video.parent.name
        position = f"{self.playlist_index + 1}/{len(self.playlist)} • " if self.playlist else ""
        self.lesson_label.setText(f"{position}{parent} / {self.video.name}")
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.refresh_subtitle_tracks()
        preferred = next((p for p in self.subtitle_files if p and p.name.lower().endswith(".pt-br.srt")), None)
        if not preferred:
            preferred = next((p for p in self.subtitle_files if p), None)
        if preferred:
            self._set_subtitle(preferred)
            self.subtitle_tracks.setCurrentIndex(self.subtitle_files.index(preferred))
        else:
            self.subtitle = None
            self.cues = []
            self.subtitle_label.setText("Legenda: não selecionada")
            self.video_canvas.setSubtitle("")
        self.status.setText("Vídeo carregado.")

    def select_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Selecionar pasta de aulas")
        if not folder:
            return
        extensions = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v"}
        def natural_key(path: Path):
            return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(path))]
        self.playlist = sorted((p for p in Path(folder).rglob("*") if p.is_file() and p.suffix.lower() in extensions), key=natural_key)
        if not self.playlist:
            QMessageBox.information(self, "Nenhum vídeo", "Não encontrei vídeos nessa pasta ou nas subpastas.")
            return
        self.playlist_index = 0
        self.load_video(self.playlist[0])

    def change_lesson(self, offset: int):
        if not self.playlist:
            return
        target = self.playlist_index + offset
        if 0 <= target < len(self.playlist):
            self.playlist_index = target
            self.load_video(self.playlist[target])

    def select_subtitle(self):
        name, _ = QFileDialog.getOpenFileName(self, "Selecionar legenda", "", "Legendas (*.srt *.vtt)")
        if name:
            try:
                load_subtitles(name)
                self._set_subtitle(Path(name))
            except Exception as exc:
                QMessageBox.critical(self, "Legenda inválida", str(exc))

    def _set_subtitle(self, path: Path):
        self.subtitle = path
        self.cues = load_subtitles(path)
        count = len(self.cues)
        self.subtitle_label.setText(f"Legenda: {path.name} • {count} falas")
        if path not in self.subtitle_files:
            self.subtitle_files.append(path)
            self.subtitle_tracks.addItem(path.name, str(path))
        self.subtitle_tracks.blockSignals(True)
        self.subtitle_tracks.setCurrentIndex(self.subtitle_files.index(path))
        self.subtitle_tracks.blockSignals(False)
        if self.live_button.isChecked():
            self.toggle_live_dubbing(False)

    def refresh_subtitle_tracks(self):
        self.subtitle_tracks.blockSignals(True)
        self.subtitle_tracks.clear()
        self.subtitle_files = [None]
        self.subtitle_tracks.addItem("Desativada")
        if self.video:
            candidates = sorted(set(self.video.parent.glob(self.video.stem + "*.srt")) | set(self.video.parent.glob(self.video.stem + "*.vtt")))
            for path in candidates:
                suffix = path.name[len(self.video.stem):].lstrip("._-") or "sem idioma"
                self.subtitle_files.append(path)
                self.subtitle_tracks.addItem(suffix, str(path))
        self.subtitle_tracks.blockSignals(False)

    def select_subtitle_track(self, index: int):
        if index <= 0 or index >= len(self.subtitle_files):
            self.video_canvas.setSubtitle("")
            return
        path = self.subtitle_files[index]
        if path:
            self._set_subtitle(path)

    def refresh_audio_tracks(self):
        self.audio_tracks.blockSignals(True)
        self.audio_tracks.clear()
        tracks = self.player.audioTracks()
        for index, metadata in enumerate(tracks):
            language = metadata.stringValue(QMediaMetaData.Key.Language) or "idioma não informado"
            title = metadata.stringValue(QMediaMetaData.Key.Title)
            self.audio_tracks.addItem(f"{index + 1}. {title or language}", index)
        if tracks:
            active = max(0, self.player.activeAudioTrack())
            self.audio_tracks.setCurrentIndex(active)
        self.audio_tracks.blockSignals(False)

    def select_audio_track(self, index: int):
        if index >= 0:
            self.player.setActiveAudioTrack(index)

    def toggle_mute(self, muted: bool):
        self.audio.setMuted(muted)
        self.mute_button.setText("🔇" if muted else "🔊")

    def update_original_volume(self, value: int):
        if self.live_button.isChecked():
            self.audio.setVolume(value / 100)

    def start_transcription(self):
        if not self.video:
            QMessageBox.information(self, "Selecione um vídeo", "Escolha o vídeo antes de gerar a legenda.")
            return
        if self.target_language.currentData() and not self._confirm_new_translation(
            self.video.with_name(self.video.stem + ".pt-BR.srt")
        ):
            return
        video = self.video
        model = self.whisper_model.currentText()
        language = self.source_language.currentData() or None
        target = self.target_language.currentData()
        translation_engine = self.translation_engine.currentData()
        gemini_key = self.gemini_key.text()
        chess = self.chess_mode.isChecked()
        preferred_device = self.settings.device

        def task(worker):
            import torch
            device = preferred_device
            if device == "auto":
                device = "cuda" if torch.cuda.is_available() else "cpu"
            elif device == "cuda" and not torch.cuda.is_available():
                device = "cpu"
            if device == "cpu":
                worker.status.emit("A transcrição usará a CPU (mais lenta).")
            transcription_percent = (lambda p: worker.progress.emit(round(p * .55))) if target else worker.progress.emit
            original, detected = transcribe(video, model, language, device, worker.status.emit, transcription_percent, chess=chess)
            if target:
                if detected != target:
                    archived = video.with_name(video.stem + f".{detected}.srt")
                    backup_subtitle(archived)
                    original.replace(archived)
                    return self._translate_with_selected_engine(
                        archived, video.with_name(video.stem + ".pt-BR.srt"), detected,
                        worker.status.emit, lambda p: worker.progress.emit(55 + round(p * .45)),
                        translation_engine, gemini_key, chess,
                    )
            named = video.with_name(video.stem + f".{detected}.srt")
            backup_subtitle(named)
            original.replace(named)
            return named
        self._run(task, self._transcription_done)

    def _transcription_done(self, result):
        self._set_subtitle(Path(result))
        self.status.setText(f"Legenda salva: {result}")
        self._set_progress(100)

    def start_translation(self):
        if not self.subtitle:
            QMessageBox.information(self, "Selecione uma legenda", "Importe ou gere uma legenda antes de traduzir.")
            return
        source = self.source_language.currentData()
        if not source:
            try:
                source = detect_subtitle_language(load_subtitles(self.subtitle))
            except Exception as exc:
                QMessageBox.critical(self, "Detecção de idioma", str(exc))
                return
            index = self.source_language.findData(source)
            detected_name = self.source_language.itemText(index) if index >= 0 else source
            self.status.setText(f"Idioma detectado na legenda: {detected_name}.")
            if source == "pt":
                QMessageBox.information(self, "Legenda em português", "A legenda carregada já parece estar em português.")
                return
        source_path = self.subtitle
        output = self.video.with_name(self.video.stem + ".pt-BR.srt") if self.video else source_path.with_name(source_path.stem + ".pt-BR.srt")
        if not self._confirm_new_translation(output):
            return
        translation_engine = self.translation_engine.currentData()
        gemini_key = self.gemini_key.text()
        chess = self.chess_mode.isChecked()

        def task(worker):
            return self._translate_with_selected_engine(
                source_path, output, source, worker.status.emit, worker.progress.emit,
                translation_engine, gemini_key, chess,
            )
        self._run(task, self._transcription_done)

    def _confirm_new_translation(self, output: Path) -> bool:
        """Traduzir de novo troca a legenda PT-BR, que pode ter sido revisada: pergunta antes."""
        if not output.exists():
            return True
        return QMessageBox.question(
            self, "Traduzir de novo",
            f"{output.name} já existe e pode ter sido revisada.\n"
            "Traduzir de novo e substituir? A versão atual fica guardada numa cópia .bak.",
        ) == QMessageBox.Yes

    def _translation_engine_changed(self):
        online = self.translation_engine.currentData() == "gemini"
        self.transcribe_form.setRowVisible(self.gemini_key, online)
        self.gemini_notice.setVisible(online)

    def _translate_with_selected_engine(
        self, source_path, output, source, status, percent, engine="local", gemini_key="", chess=False
    ):
        backup_subtitle(output)
        if engine == "gemini":
            return translate_file_gemini(
                source_path, output, source, gemini_key, status, percent, chess=chess,
                model=self.settings.gemini_model,
            )
        return translate_file(source_path, output, source, "pt", status, percent, chess=chess)

    # ---------- menus, preferências e janelas auxiliares ----------
    def _build_menu(self):
        bar = self.menuBar()

        def action(menu, text, slot, shortcut=None, tip=None):
            item = QAction(text, self)
            if shortcut:
                item.setShortcut(QKeySequence(shortcut))
            if tip:
                item.setStatusTip(tip)
                item.setToolTip(tip)
            item.triggered.connect(slot)
            menu.addAction(item)
            return item

        files = bar.addMenu("&Arquivo")
        action(files, "Abrir vídeo…", self.select_video, "Ctrl+O")
        action(files, "Abrir pasta de aulas…", self.select_folder, "Ctrl+Shift+O")
        action(files, "Importar legenda SRT / VTT…", self.select_subtitle, "Ctrl+L")
        files.addSeparator()
        action(files, "Abrir pasta do vídeo", self.open_video_folder)
        files.addSeparator()
        action(files, "Sair", self.close, "Ctrl+Q")

        tools = bar.addMenu("&Ferramentas")
        action(tools, "Dublar pasta inteira…", self.open_batch, "Ctrl+B")
        tools.addSeparator()
        action(tools, "Revisar legenda…", self.open_review, "Ctrl+R",
               tip="Original e tradução lado a lado, com avisos do que conferir antes de dublar")
        action(tools, "Exportar pacote de revisão por IA…", self.export_review_pack,
               tip="Tabelas e instruções para uma IA revisar as legendas de uma pasta de aulas")
        action(tools, "Importar revisão da IA…", self.import_review_pack,
               tip="Aplica as respostas do pacote de revisão sobre as legendas")
        tools.addSeparator()
        action(tools, "Glossário de xadrez…", self.open_glossary, "Ctrl+G")
        action(tools, "Adicionar correção rápida…", self.quick_correction, "Ctrl+Shift+G")
        action(tools, "Reaplicar glossário à legenda aberta", self.reapply_glossary,
               tip="Corrige a legenda PT-BR aberta com o glossário atual, sem traduzir de novo")
        action(tools, "Reimportar Substituicoes.txt", self.reimport_substitutions)
        tools.addSeparator()
        action(tools, "Exportar traduções (CSV / TMX)…", lambda: self.open_export(0), "Ctrl+E",
               tip="Pares original → tradução das legendas para o PGN Tradutor Pro (CSV) ou memória de tradução (TMX)")
        action(tools, "Exportar glossário para o PGN Tradutor Pro…", lambda: self.open_export(1),
               tip="Glossário de xadrez num CSV que o editor de glossário do PGN Tradutor Pro importa")
        tools.addSeparator()
        action(tools, "Limpar cache da voz ao vivo", self.clear_live_cache)

        options = bar.addMenu("&Configurações")
        action(options, "Preferências…", self.open_settings, "Ctrl+,")
        action(options, "Abrir configuracoes.json", lambda: self._open_path(Path(__file__).with_name("configuracoes.json")))

        help_menu = bar.addMenu("A&juda")
        action(help_menu, "Atalhos de teclado", self.show_shortcuts)
        action(help_menu, "Leia-me", lambda: self._open_path(PROJECT_DIR / "README.md"))
        action(help_menu, "Sobre o DubStudio Local", self.show_about)

    def _apply_settings(self):
        s = self.settings

        def pick(box, value):
            index = box.findData(value)
            if index < 0:
                index = box.findText(value)
            if index >= 0:
                box.setCurrentIndex(index)

        pick(self.whisper_model, s.whisper_model)
        pick(self.source_language, s.source_language)
        pick(self.translation_engine, s.translation_engine)
        pick(self.voice, s.voice)
        self.chess_mode.setChecked(s.chess_mode)
        self.speed.setValue(s.speed)
        self.original_audio.setValue(s.original_volume)
        self.volume.setValue(s.player_volume)
        self.audio.setVolume(s.player_volume / 100)
        self._translation_engine_changed()

    def _collect_settings(self):
        from dataclasses import replace
        self.settings = replace(
            self.settings,
            whisper_model=self.whisper_model.currentText(),
            source_language=self.source_language.currentData() or "",
            translation_engine=self.translation_engine.currentData(),
            chess_mode=self.chess_mode.isChecked(),
            voice=self.voice.currentData(),
            speed=round(self.speed.value(), 2),
            original_volume=self.original_audio.value(),
            player_volume=self.volume.value(),
        )
        return self.settings

    def _save_settings(self):
        try:
            save_settings(self._collect_settings())
        except OSError as exc:
            self.status.setText(f"Não foi possível salvar as preferências: {exc}")

    def open_settings(self):
        dialog = SettingsDialog(self._collect_settings(), self)
        if dialog.exec():
            self.settings = dialog.result_settings()
            self._apply_settings()
            self._save_settings()
            self.status.setText("Preferências salvas.")
            if self.live_button.isChecked():
                self.live_button.setChecked(False)
                self.toggle_live_dubbing(False)
                self.status.setText("Preferências salvas. Ative a voz ao vivo de novo para usar a nova voz.")

    def open_batch(self):
        if self.thread is not None:
            QMessageBox.information(self, "Dublar pasta", "Espere o processo atual terminar antes de abrir a fila.")
            return
        if self.live_button.isChecked():
            self.live_button.setChecked(False)
            self.toggle_live_dubbing(False)
        folder = None
        if self.playlist and len(self.playlist) > 1:
            folder = self._common_folder(self.playlist)
        elif self.video:
            folder = self.video.parent
        dialog = BatchDialog(self._collect_settings(), self, folder=folder, gemini_key=self.gemini_key.text())
        dialog.exec()
        if dialog.settings.last_folder:
            from dataclasses import replace
            self.settings = replace(self.settings, last_folder=dialog.settings.last_folder)
            self._save_settings()
        if self.video:
            self.refresh_subtitle_tracks()

    @staticmethod
    def _common_folder(paths: list[Path]) -> Path:
        return Path(os.path.commonpath([str(p.parent) for p in paths]))

    def open_glossary(self):
        try:
            GlossaryDialog(self, source_language=self.source_language.currentData() or "en").exec()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Glossário de xadrez", f"Não consegui abrir {GLOSSARY_PATH.name}:\n{exc}")

    def _current_subtitle_text(self) -> str:
        seconds = self.player.position() / 1000
        return next((cue.text for cue in self.cues if cue.start <= seconds < cue.end), "")

    def _subtitle_is_portuguese(self) -> bool:
        return bool(self.subtitle and self.subtitle.name.lower().endswith(".pt-br.srt"))

    def quick_correction(self):
        dialog = QuickCorrectionDialog(self, example=self._current_subtitle_text(),
                                       can_reapply=self._subtitle_is_portuguese())
        if dialog.exec():
            self.status.setText("Correção adicionada ao glossário.")
            if dialog.reapply.isChecked():
                self.reapply_glossary()

    def reapply_glossary(self):
        if not self._subtitle_is_portuguese():
            QMessageBox.information(self, "Reaplicar glossário", "Abra uma legenda traduzida (aula.pt-BR.srt) primeiro.")
            return
        try:
            cues = load_subtitles(self.subtitle)
            fixed = postprocess_cues(cues, "pt", load_glossary())
        except Exception as exc:
            QMessageBox.warning(self, "Reaplicar glossário", str(exc))
            return
        changed = sum(a.text != b.text for a, b in zip(cues, fixed))
        if not changed:
            self.status.setText("O glossário não mudou nenhuma fala desta legenda.")
            return
        backup = backup_subtitle(self.subtitle)
        save_srt(fixed, self.subtitle)
        self._set_subtitle(self.subtitle)
        self.status.setText(f"Glossário reaplicado: {changed} falas corrigidas (cópia anterior em {backup.name}). "
                            "Exporte o MP4 de novo para atualizar a dublagem.")

    # ---------- revisão da legenda ----------
    def open_review(self):
        if self.review_dialog is not None:
            self.review_dialog.raise_()
            self.review_dialog.activateWindow()
            return
        if self.thread is not None:
            QMessageBox.information(self, "Revisar legenda", "Espere o processo atual terminar.")
            return
        if not self._subtitle_is_portuguese():
            QMessageBox.information(self, "Revisar legenda", "Abra uma aula que tenha a legenda traduzida (aula.pt-BR.srt).")
            return
        from dubstudio.translation_pairs import find_original
        from dubstudio.ui.review_dialog import ReviewDialog
        original, language = find_original(self.subtitle) or (None, None)
        try:
            dialog = ReviewDialog(self.subtitle, original, language, self, self._timing())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Revisar legenda", str(exc))
            return
        video = self.video
        dialog.play_requested.connect(lambda start, end: self._play_excerpt(video, start, end))
        dialog.saved.connect(self._review_saved)
        dialog.closed.connect(self._review_closed)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        self.review_dialog = dialog
        dialog.show()

    def _play_excerpt(self, video: Path | None, start: float, end: float):
        if video is None or self.video != video:
            self.status.setText("O player está em outra aula; volte para a aula em revisão para ver o trecho.")
            return
        self.review_stop_at = None
        self.player.setPosition(round(start * 1000))
        self.review_stop_at = round(end * 1000) + 300
        self.player.play()

    def _review_saved(self, path: str):
        if self.subtitle == Path(path):
            self._set_subtitle(self.subtitle)
        self.status.setText("Legenda revisada salva. Exporte o MP4 (ou use Dublar pasta inteira) para atualizar a dublagem.")

    def _review_closed(self):
        self.review_dialog = None
        self.review_stop_at = None

    def _lessons_folder(self) -> str:
        if self.playlist:
            return str(self._common_folder(self.playlist))
        return str(self.video.parent) if self.video else self.settings.last_folder

    def export_review_pack(self):
        from dubstudio.review import export_pack
        folder = QFileDialog.getExistingDirectory(self, "Pasta das aulas com as duas legendas", self._lessons_folder())
        if not folder:
            return
        target = QFileDialog.getExistingDirectory(self, "Pasta (vazia) para o pacote de revisão")
        if not target:
            return
        try:
            report = export_pack(folder, target)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Pacote de revisão", str(exc))
            return
        skipped = "\n\nFicaram de fora:\n" + "\n".join(report.skipped[:8]) if report.skipped else ""
        if not report.lessons:
            QMessageBox.information(self, "Pacote de revisão",
                                    "Não encontrei aulas com aula.en.srt e aula.pt-BR.srt nessa pasta." + skipped)
            return
        QMessageBox.information(self, "Pacote de revisão", (
            f"{report.lessons} aulas, {report.cues} falas, {report.parts} tabelas.\n\n"
            "Peça à IA para seguir INSTRUCOES.md e gravar as respostas na pasta respostas. "
            "Depois use Ferramentas → Importar revisão da IA." + skipped))
        self._open_path(Path(target))

    def import_review_pack(self):
        from dubstudio.review import import_pack
        if self.review_dialog is not None:
            QMessageBox.information(self, "Importar revisão", "Feche a janela Revisar legenda antes de importar.")
            return
        target = QFileDialog.getExistingDirectory(self, "Pasta do pacote de revisão")
        if not target:
            return
        try:
            results, _ = import_pack(target, write=False)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Importar revisão", str(exc))
            return
        ready = [r for r in results if r.state == "pronta"]
        problems = [f"{r.lesson}: {r.warnings[0] if r.warnings else r.state}"
                    for r in results if r.state in ("incompleta", "mudou", "erro")]
        pending = "\n\nAinda não dá para aplicar:\n" + "\n".join(problems[:8]) if problems else ""
        if not ready:
            QMessageBox.information(self, "Importar revisão", "Nenhuma aula nova para aplicar." + pending)
            return
        if QMessageBox.question(self, "Importar revisão", (
            f"{len(ready)} aulas prontas: {sum(r.changed for r in ready)} falas traduzidas e "
            f"{sum(r.original_changed for r in ready)} originais corrigidas, "
            f"{sum(len(r.removed) for r in ready)} falas inventadas removidas.\n\n"
            "Aplicar? As legendas atuais ficam guardadas em cópias .bak." + pending)
        ) != QMessageBox.Yes:
            return
        results, suggestions = import_pack(target)
        applied = sum(r.state == "aplicada" for r in results)
        failed = [f"{r.lesson}: {r.warnings[-1]}" for r in results if r.state == "erro"]
        if self.subtitle and self.subtitle.exists():
            self._set_subtitle(self.subtitle)
        message = f"{applied} aulas atualizadas. Use Dublar pasta inteira para refazer a dublagem delas."
        if suggestions:
            message += f"\n\nA IA sugeriu {len(suggestions)} trocas para o glossário; confira nas respostas antes de adicionar."
        if failed:
            message += "\n\nCom erro:\n" + "\n".join(failed[:8])
        QMessageBox.information(self, "Importar revisão", message)

    def reimport_substitutions(self):
        try:
            summary = glossary_store.run_import()
        except Exception as exc:
            QMessageBox.warning(self, "Reimportar", str(exc))
            return
        QMessageBox.information(self, "Reimportar Substituicoes.txt", summary.strip() or "Concluído.")

    def open_export(self, tab: int = 0):
        from dubstudio.ui.export_dialog import ExportDialog
        folder = None
        if self.playlist:
            folder = self._common_folder(self.playlist)
        elif self.video:
            folder = self.video.parent
        ExportDialog(self, folder=folder, tab=tab).exec()

    def clear_live_cache(self):
        import shutil
        if self.live_button.isChecked():
            QMessageBox.information(self, "Cache da voz", "Desative a voz ao vivo antes de limpar o cache.")
            return
        cache = PROJECT_DIR / "models" / "cache" / "live_voice"
        size = sum(p.stat().st_size for p in cache.rglob("*") if p.is_file()) if cache.exists() else 0
        if QMessageBox.question(self, "Cache da voz", f"Apagar {size / 1e6:.0f} MB de falas já geradas?") == QMessageBox.Yes:
            shutil.rmtree(cache, ignore_errors=True)
            self.status.setText("Cache da voz ao vivo apagado.")

    def open_video_folder(self):
        if self.video:
            self._open_path(self.video.parent)

    def _open_path(self, path: Path):
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.information(self, "DubStudio", f"Ainda não existe: {path.name}")

    def show_shortcuts(self):
        QMessageBox.information(self, "Atalhos de teclado", (
            "Espaço — tocar / pausar\nF11 — tela cheia (Esc sai)\n"
            "Ctrl+O — abrir vídeo\nCtrl+Shift+O — abrir pasta de aulas\nCtrl+L — importar legenda\n"
            "Ctrl+R — revisar legenda (F4 próximo aviso, F5 ver no vídeo)\n"
            "Ctrl+B — dublar pasta inteira\nCtrl+E — exportar traduções (CSV / TMX)\n"
            "Ctrl+G — glossário\nCtrl+Shift+G — correção rápida\n"
            "Ctrl+, — preferências\nCtrl+Q — sair"
        ))

    def show_about(self):
        QMessageBox.about(self, "DubStudio Local", (
            "<b>DubStudio Local</b><br>Transcrição com WhisperX, tradução com NLLB (local) ou Gemini "
            "e dublagem com Kokoro, tudo no seu computador.<br><br>"
            f"Glossário: {GLOSSARY_PATH.name}<br>Preferências: configuracoes.json"
        ))

    def closeEvent(self, event):
        if self.thread is not None and QMessageBox.question(
            self, "DubStudio", "Um processo ainda está rodando. Fechar mesmo assim?"
        ) != QMessageBox.Yes:
            event.ignore()
            return
        if self.review_dialog is not None and not self.review_dialog.close():
            event.ignore()
            return
        if self.live_button.isChecked():
            self.toggle_live_dubbing(False)
        self._save_settings()
        super().closeEvent(event)

    def toggle_live_dubbing(self, enabled: bool):
        if enabled and (not self.subtitle or not self.cues):
            self.live_button.setChecked(False)
            QMessageBox.information(self, "Legenda necessária", "Carregue uma legenda traduzida para português primeiro.")
            return
        if enabled:
            was_playing = self.player.playbackState() == QMediaPlayer.PlayingState
            if was_playing:
                self.player.pause()
            cache = PROJECT_DIR / "models" / "cache" / "live_voice"
            self.live_ready.clear()
            self.live_spoken.clear()
            self.live_worker = LiveVoiceWorker(
                cache, self.voice.currentData(), self.speed.value(), self.chess_mode.isChecked(),
                self.settings.max_voice_speed,
            )
            self.live_worker.setParent(self)
            self.live_worker.ready.connect(self._live_ready)
            self.live_worker.activity.connect(self.status.setText)
            self.live_worker.failed.connect(lambda text: QMessageBox.critical(self, "Voz ao vivo", text))
            self.live_worker.start()
            self.live_button.setText("■ Desativar voz ao vivo")
            self.audio.setVolume(self.original_audio.value() / 100)
            self._prefetch_live(self.player.position())
            self.pending_live_play = was_playing
            self.status.setText("Preparando a primeira fala; o vídeo iniciará quando ela estiver pronta.")
        else:
            self.live_button.setText("▶ Ativar voz ao vivo")
            self.dub_player.stop()
            self.pending_live_play = False
            if self.live_worker:
                worker = self.live_worker
                worker.stop()
                # Libera o modelo Kokoro e a VRAM antes de outro motor pesado.
                worker.wait()
                worker.deleteLater()
                self.live_worker = None
            self.audio.setVolume(self.volume.value() / 100)

    def _timing(self) -> Timing:
        s = self.settings
        return Timing(s.use_pauses, s.gap_seconds, s.tail_seconds, s.max_voice_speed)

    def _cue_at(self, position: int) -> int | None:
        seconds = position / 1000
        for index, cue in enumerate(self.cues):
            if cue.start <= seconds < cue.end:
                return index
            if cue.start > seconds:
                return index
        return None

    def _prefetch_live(self, position: int):
        if not self.live_worker:
            return
        current = self._cue_at(position)
        if current is None:
            return
        windows = speech_windows(self.cues, timing=self._timing())
        for index in range(current, min(current + 6, len(self.cues))):
            self.live_worker.request(index, self.cues[index], windows[index])

    def _prioritize_live_position(self, position: int):
        if not self.live_worker:
            return
        current = self._cue_at(position)
        if current is None:
            return
        windows = speech_windows(self.cues, timing=self._timing())
        self.live_worker.prioritize([
            (index, self.cues[index], windows[index])
            for index in range(current, min(current + 6, len(self.cues)))
        ])

    @Slot(int, str)
    def _live_ready(self, index: int, path: str):
        self.live_ready[index] = Path(path)
        current = self._cue_at(self.player.position())
        if self.pending_live_play and current is not None and current in self.live_ready:
            self.pending_live_play = False
            self.player.play()
        self._play_live_at(self.player.position())

    def _play_live_at(self, position: int):
        if not self.live_button.isChecked() or self.player.playbackState() != QMediaPlayer.PlayingState:
            return
        index = self._cue_at(position)
        if index is None or index in self.live_spoken or index not in self.live_ready:
            return
        cue = self.cues[index]
        seconds = position / 1000
        if not (cue.start <= seconds < cue.end):
            return
        self.live_spoken.add(index)
        self.dub_player.setSource(QUrl.fromLocalFile(str(self.live_ready[index])))
        self.dub_player.setPosition(max(0, round((seconds - cue.start) * 1000)))
        self.dub_player.play()
        self.status.setText(f"Dublando: {cue.text}")

    def start_dubbing(self):
        if not self.video or not self.subtitle:
            QMessageBox.information(self, "Arquivos necessários", "Selecione um vídeo e uma legenda SRT ou VTT.")
            return
        default = self.video.with_name(self.video.stem + self.settings.output_suffix + ".mp4")
        name, _ = QFileDialog.getSaveFileName(self, "Salvar vídeo dublado", str(default), "Vídeo MP4 (*.mp4)")
        if not name:
            return
        video, subtitle, output = self.video, self.subtitle, Path(name)
        voice, speed = self.voice.currentData(), self.speed.value()
        original = self.original_audio.value() / 100
        chess = self.chess_mode.isChecked()
        timing = self._timing()

        def task(worker):
            return dub(
                video, subtitle, output, voice, speed, original,
                lambda text, pct: (worker.status.emit(text), worker.progress.emit(pct)), chess, timing,
            )
        self._run(task, self._dubbing_done)

    def _dubbing_done(self, result):
        self.status.setText(f"Vídeo dublado salvo: {result}")
        self._set_progress(100)
        QMessageBox.information(self, "Dublagem concluída", f"Arquivo criado com sucesso:\n{result}")

    def _run(self, function, on_done):
        self.transcribe_button.setEnabled(False)
        self.translate_button.setEnabled(False)
        self.dub_button.setEnabled(False)
        self.process_started = time.monotonic()
        self.progress.setValue(0)
        self.eta_label.setText("0% • 00:00 decorrido • calculando…")
        self.process_timer.start()
        self.thread = QThread(self)
        worker = Worker(function)
        worker.moveToThread(self.thread)
        self.thread.started.connect(worker.run)
        worker.status.connect(self.status.setText)
        worker.progress.connect(self._set_progress)
        worker.done.connect(on_done)
        worker.done.connect(self._finish_worker)
        worker.failed.connect(self._worker_failed)
        worker.failed.connect(self._finish_worker)
        worker.done.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        self.thread.finished.connect(self.thread.deleteLater)
        self._worker = worker
        self.thread.start()

    def _finish_worker(self, *_):
        self.transcribe_button.setEnabled(True)
        self.translate_button.setEnabled(True)
        self.dub_button.setEnabled(True)
        if self.thread:
            self.thread.quit()
            self.thread = None
        self.process_timer.stop()
        self._update_process_time()

    def _worker_failed(self, message: str):
        self.process_timer.stop()
        self.status.setText("O processo encontrou um erro.")
        QMessageBox.critical(self, "Não foi possível concluir", message)

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            if self.live_button.isChecked():
                current = self._cue_at(self.player.position())
                if current is not None and current not in self.live_ready:
                    self.pending_live_play = True
                    self._prefetch_live(self.player.position())
                    self.status.setText("Preparando a voz deste ponto; a reprodução começará automaticamente.")
                    return
            self.player.play()

    def _state(self, state):
        self.play_button.setText("⏸" if state == QMediaPlayer.PlayingState else "▶")
        if state != QMediaPlayer.PlayingState:
            self.dub_player.pause()
        elif self.live_button.isChecked():
            current = self._cue_at(self.player.position())
            if current is not None:
                self.live_spoken.discard(current)
            self._play_live_at(self.player.position())

    def _position(self, position: int):
        if self.review_stop_at is not None and position >= self.review_stop_at:
            self.review_stop_at = None
            self.player.pause()
        if self.live_button.isChecked():
            if abs(position - self.last_position) > 1200:
                self.dub_player.stop()
                current = self._cue_at(position)
                self.live_spoken = {i for i in self.live_spoken if current is not None and i < current}
                self._prioritize_live_position(position)
                seconds = position / 1000
                active = current is not None and self.cues[current].start <= seconds < self.cues[current].end
                if active and current not in self.live_ready and self.player.playbackState() == QMediaPlayer.PlayingState:
                    self.pending_live_play = True
                    self.player.pause()
                    self.status.setText("Gerando primeiro a fala do ponto escolhido…")
            self._prefetch_live(position)
            self._play_live_at(position)
        self.last_position = position
        if self.subtitle_tracks.currentIndex() > 0 and self.cues:
            seconds = position / 1000
            active = next((cue.text for cue in self.cues if cue.start <= seconds < cue.end), "")
            self.video_canvas.setSubtitle(active)
        else:
            self.video_canvas.setSubtitle("")
        if not self.timeline.isSliderDown():
            self.timeline.setValue(position)
        def clock(ms):
            seconds = ms // 1000
            return f"{seconds // 60:02d}:{seconds % 60:02d}"
        self.time_label.setText(f"{clock(position)} / {clock(self.player.duration())}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLE)
    window = DubStudio()
    window.show()
    sys.exit(app.exec())
