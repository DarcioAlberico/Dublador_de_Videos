"""Fila de dublagem: escolhe uma pasta e dubla todos os vídeos dela, um por vez."""
from __future__ import annotations

import time
import traceback
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..media import check_dub
from ..pipeline import (
    Cancelled, JobOptions, dub_is_outdated, existing_transcript, existing_translation, find_videos,
    output_path, process_video,
)
from ..settings import ENGINES, VOICES, Settings

COL_CHECK, COL_NAME, COL_STATE, COL_PROGRESS = range(4)


def describe(video: Path, suffix: str) -> str:
    if dub_is_outdated(video, suffix):
        return "↻ Legenda mudou depois da dublagem"
    if output_path(video, suffix).exists():
        return "✔ Dublado"
    if existing_translation(video):
        return "Traduzido"
    if existing_transcript(video):
        return "Transcrito"
    return "Pendente"


class BatchThread(QThread):
    item_started = Signal(int)
    item_status = Signal(int, str)
    item_progress = Signal(int, int)
    item_done = Signal(int, str)
    item_skipped = Signal(int, str)
    item_failed = Signal(int, str)

    def __init__(self, jobs: list[tuple[int, Path]], options: JobOptions, skip_done: bool):
        super().__init__()
        self.jobs, self.options, self.skip_done = jobs, options, skip_done
        self.stop_requested = False

    def run(self):
        for row, video in self.jobs:
            if self.stop_requested:
                break
            suffix = self.options.output_suffix
            outdated = self.options.reuse_translation and dub_is_outdated(video, suffix)
            if self.skip_done and output_path(video, suffix).exists() and not outdated:
                self.item_skipped.emit(row, "Já dublado")
                continue
            self.item_started.emit(row)
            try:
                result = process_video(
                    video, self.options,
                    lambda text, r=row: self.item_status.emit(r, text),
                    lambda pct, r=row: self.item_progress.emit(r, int(pct)),
                    lambda: self.stop_requested,
                )
                self.item_done.emit(row, str(result))
            except Cancelled:
                self.item_skipped.emit(row, "Interrompido")
                break
            except Exception as exc:
                traceback.print_exc()
                self.item_failed.emit(row, str(exc))


class CheckThread(QThread):
    """Confere os vídeos já dublados com os originais (duração, imagem e áudio)."""

    checked = Signal(int, str)  # linha, problema ("" = certo)

    def __init__(self, jobs: list[tuple[int, Path]], suffix: str):
        super().__init__()
        self.jobs, self.suffix = jobs, suffix

    def run(self):
        for row, video in self.jobs:
            if self.isInterruptionRequested():
                break
            try:
                problem = check_dub(video, output_path(video, self.suffix)) or ""
            except Exception as exc:
                problem = str(exc)
            self.checked.emit(row, problem)


class BatchDialog(QDialog):
    def __init__(self, settings: Settings, parent=None, folder: Path | None = None, gemini_key: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Dublar pasta inteira")
        self.resize(980, 720)
        self.settings = settings
        self.videos: list[Path] = []
        self.thread: BatchThread | None = None
        self.check_thread: CheckThread | None = None
        self.problems = 0
        self.started_at = 0.0
        self.finished_count = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        title = QLabel("Dublar pasta inteira")
        title.setObjectName("heading")
        layout.addWidget(title)
        note = QLabel("Cada vídeo é transcrito, traduzido e dublado em sequência. As legendas ficam ao lado do vídeo "
                      "(Aula.en.srt, Aula.pt-BR.srt) e o resultado em Aula" + settings.output_suffix + ".mp4.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)

        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit(str(folder or settings.last_folder or ""))
        self.folder_edit.setPlaceholderText("Pasta com as aulas")
        self.folder_edit.returnPressed.connect(self.refresh)
        choose = QPushButton("Escolher pasta…")
        choose.clicked.connect(self.choose_folder)
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(choose)
        layout.addLayout(folder_row)

        options = QGridLayout()
        options.setHorizontalSpacing(12)
        self.engine = QComboBox()
        for label, code in ENGINES:
            self.engine.addItem(label, code)
        self.engine.setCurrentIndex(max(0, self.engine.findData(settings.translation_engine)))
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self.voice = QComboBox()
        for label, code in VOICES:
            self.voice.addItem(label, code)
        self.voice.setCurrentIndex(max(0, self.voice.findData(settings.voice)))
        self.original_volume = QSpinBox(minimum=0, maximum=100, value=settings.batch_original_volume, suffix=" %")
        self.gemini_key = QLineEdit(gemini_key)
        self.gemini_key.setEchoMode(QLineEdit.Password)
        self.gemini_key.setPlaceholderText("Chave GEMINI_API_KEY (não é salva)")
        self.skip_done = QCheckBox("Pular os já dublados")
        self.skip_done.setChecked(settings.batch_skip_done)
        self.reuse = QCheckBox("Reaproveitar transcrições")
        self.reuse.setChecked(settings.batch_reuse_transcript)
        self.reuse_translation = QCheckBox("Dublar a legenda PT-BR já existente")
        self.reuse_translation.setToolTip(
            "Marcado: a aula.pt-BR.srt que já existe (revisada ou não) é dublada como está.\n"
            "Desmarcado: traduz tudo de novo e guarda a legenda anterior numa cópia .bak."
        )
        self.reuse_translation.setChecked(settings.batch_reuse_translation)
        self.chess = QCheckBox("Vídeo de xadrez")
        self.chess.setChecked(settings.chess_mode)
        options.addWidget(QLabel("Tradução"), 0, 0)
        options.addWidget(self.engine, 0, 1)
        options.addWidget(QLabel("Voz"), 0, 2)
        options.addWidget(self.voice, 0, 3)
        options.addWidget(QLabel("Áudio original"), 0, 4)
        options.addWidget(self.original_volume, 0, 5)
        options.addWidget(self.skip_done, 1, 1)
        options.addWidget(self.reuse, 1, 3)
        options.addWidget(self.chess, 1, 5)
        options.addWidget(self.reuse_translation, 2, 1, 1, 3)
        options.addWidget(self.gemini_key, 3, 1, 1, 5)
        options.setColumnStretch(1, 2)
        options.setColumnStretch(3, 2)
        layout.addLayout(options)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "Vídeo", "Situação", "Andamento"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_CHECK, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_STATE, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_PROGRESS, QHeaderView.Fixed)
        header.resizeSection(COL_PROGRESS, 170)
        self.table.cellDoubleClicked.connect(self._open_row)
        layout.addWidget(self.table, 1)

        select_row = QHBoxLayout()
        all_button = QPushButton("Marcar todos")
        all_button.clicked.connect(lambda: self._check_all(True))
        none_button = QPushButton("Desmarcar todos")
        none_button.clicked.connect(lambda: self._check_all(False))
        pending_button = QPushButton("Só os pendentes")
        pending_button.clicked.connect(self._check_pending)
        select_row.addWidget(all_button)
        select_row.addWidget(none_button)
        select_row.addWidget(pending_button)
        select_row.addStretch()
        self.summary = QLabel()
        self.summary.setObjectName("muted")
        select_row.addWidget(self.summary)
        layout.addLayout(select_row)

        self.overall = QProgressBar()
        self.overall.setFormat("%v de %m vídeos")
        layout.addWidget(self.overall)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumHeight(90)
        layout.addWidget(self.log)

        buttons = QHBoxLayout()
        self.open_folder = QPushButton("Abrir pasta")
        self.open_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder_edit.text())))
        buttons.addWidget(self.open_folder)
        self.check_button = QPushButton("Conferir dublados")
        self.check_button.setToolTip("Compara cada vídeo dublado com o original: duração, imagem e áudio")
        self.check_button.clicked.connect(self.check_dubs)
        buttons.addWidget(self.check_button)
        buttons.addStretch()
        self.stop_button = QPushButton("Parar após o atual")
        self.stop_button.setObjectName("danger")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.request_stop)
        self.start_button = QPushButton("▶ Dublar selecionados")
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.start)
        close = QPushButton("Fechar")
        close.clicked.connect(self.close)
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.start_button)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self._engine_changed()
        self.refresh()

    # ---------- lista ----------
    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Pasta com as aulas", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)
            self.refresh()

    def refresh(self):
        folder = Path(self.folder_edit.text().strip())
        suffix = self.settings.output_suffix
        self.videos = find_videos(folder, suffix) if folder.is_dir() else []
        self.table.setRowCount(0)
        for video in self.videos:
            row = self.table.rowCount()
            self.table.insertRow(row)
            state = describe(video, suffix)
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            check.setCheckState(Qt.Unchecked if state.startswith("✔") else Qt.Checked)
            self.table.setItem(row, COL_CHECK, check)
            self.table.setItem(row, COL_NAME, QTableWidgetItem(str(video.relative_to(folder))))
            self.table.setItem(row, COL_STATE, QTableWidgetItem(state))
            bar = QProgressBar()
            bar.setValue(100 if state.startswith("✔") else 0)
            self.table.setCellWidget(row, COL_PROGRESS, bar)
        self._update_summary()

    def _check_all(self, on: bool):
        for row in range(self.table.rowCount()):
            self.table.item(row, COL_CHECK).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self._update_summary()

    def _check_pending(self):
        for row in range(self.table.rowCount()):
            done = self.table.item(row, COL_STATE).text().startswith("✔")
            self.table.item(row, COL_CHECK).setCheckState(Qt.Unchecked if done else Qt.Checked)
        self._update_summary()

    def selected(self) -> list[tuple[int, Path]]:
        return [(row, video) for row, video in enumerate(self.videos)
                if self.table.item(row, COL_CHECK).checkState() == Qt.Checked]

    def _update_summary(self):
        done = sum(self.table.item(r, COL_STATE).text().startswith("✔") for r in range(self.table.rowCount()))
        self.summary.setText(f"{len(self.videos)} vídeos • {done} dublados • {len(self.selected())} selecionados")

    def _engine_changed(self):
        self.gemini_key.setVisible(self.engine.currentData() == "gemini")

    def _open_row(self, row: int, _column: int):
        result = output_path(self.videos[row], self.settings.output_suffix)
        if result.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(result)))

    # ---------- execução ----------
    def job_options(self) -> JobOptions:
        s = self.settings
        return JobOptions(
            whisper_model=s.whisper_model, source_language=s.source_language, device=s.device,
            engine=self.engine.currentData(), gemini_key=self.gemini_key.text(), gemini_model=s.gemini_model,
            chess=self.chess.isChecked(), voice=self.voice.currentData(), speed=s.speed,
            original_volume=self.original_volume.value() / 100, reuse_transcript=self.reuse.isChecked(),
            reuse_translation=self.reuse_translation.isChecked(),
            output_suffix=s.output_suffix,
            timing={"use_pauses": s.use_pauses, "gap_seconds": s.gap_seconds,
                    "tail_seconds": s.tail_seconds, "max_voice_speed": s.max_voice_speed},
        )

    def start(self):
        jobs = self.selected()
        if not jobs:
            QMessageBox.information(self, "Dublar pasta", "Marque pelo menos um vídeo.")
            return
        if self.engine.currentData() == "gemini" and not self.gemini_key.text().strip():
            import os
            if not os.getenv("GEMINI_API_KEY"):
                QMessageBox.warning(self, "Dublar pasta", "Informe a chave do Gemini ou escolha a IA local.")
                return
        self.settings = replace(self.settings, last_folder=self.folder_edit.text().strip())
        self.thread = BatchThread(jobs, self.job_options(), self.skip_done.isChecked())
        self.thread.item_started.connect(self._started)
        self.thread.item_status.connect(self._status)
        self.thread.item_progress.connect(self._progress)
        self.thread.item_done.connect(self._done)
        self.thread.item_skipped.connect(self._skipped)
        self.thread.item_failed.connect(self._failed)
        self.thread.finished.connect(self._all_finished)
        self.overall.setRange(0, len(jobs))
        self.overall.setValue(0)
        self.finished_count = 0
        self.started_at = time.monotonic()
        self._set_running(True)
        self._log(f"Iniciando {len(jobs)} vídeo(s).")
        self.thread.start()

    # ---------- conferência ----------
    def check_dubs(self):
        jobs = [(row, video) for row, video in enumerate(self.videos)
                if output_path(video, self.settings.output_suffix).exists()]
        if not jobs:
            QMessageBox.information(self, "Conferir dublados", "Ainda não há vídeos dublados nesta pasta.")
            return
        self.problems = 0
        self._set_running(True)
        self.stop_button.setEnabled(False)
        self.overall.setRange(0, len(jobs))
        self.overall.setValue(0)
        self.finished_count = 0
        self._log(f"Conferindo {len(jobs)} vídeo(s) dublado(s).")
        self.check_thread = CheckThread(jobs, self.settings.output_suffix)
        self.check_thread.checked.connect(self._checked)
        self.check_thread.finished.connect(self._check_finished)
        self.check_thread.start()

    def _checked(self, row: int, problem: str):
        if problem:
            self.problems += 1
            self._state(row, f"✖ {problem}")
            self.table.item(row, COL_CHECK).setCheckState(Qt.Checked)
            self._log(f"✖ {self._name(row)}: {problem}")
        else:
            self._state(row, describe(self.videos[row], self.settings.output_suffix))
        self._advance()

    def _check_finished(self):
        self._log(f"Conferência: {self.finished_count} vídeo(s), {self.problems} com problema."
                  + (" Desmarque “Pular os já dublados” para refazer os marcados." if self.problems else ""))
        self._set_running(False)
        self._update_summary()
        self.check_thread = None

    def request_stop(self):
        if self.thread:
            self.thread.stop_requested = True
            self.stop_button.setEnabled(False)
            self._log("Parando depois da etapa atual…")

    def _set_running(self, running: bool):
        self.start_button.setEnabled(not running)
        self.check_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        for widget in (self.engine, self.voice, self.original_volume, self.skip_done, self.reuse,
                       self.reuse_translation, self.chess,
                       self.folder_edit, self.gemini_key):
            widget.setEnabled(not running)

    def _name(self, row: int) -> str:
        return self.table.item(row, COL_NAME).text()

    def _state(self, row: int, text: str):
        self.table.item(row, COL_STATE).setText(text)

    def _bar(self, row: int) -> QProgressBar:
        return self.table.cellWidget(row, COL_PROGRESS)

    def _started(self, row: int):
        self.table.selectRow(row)
        self._state(row, "Processando…")
        self._log(f"▶ {self._name(row)}")

    def _status(self, row: int, text: str):
        self._state(row, text[:90])

    def _progress(self, row: int, value: int):
        self._bar(row).setValue(max(0, min(100, value)))

    def _advance(self):
        self.finished_count += 1
        self.overall.setValue(self.finished_count)

    def _done(self, row: int, path: str):
        self._state(row, "✔ Dublado")
        self._bar(row).setValue(100)
        self.table.item(row, COL_CHECK).setCheckState(Qt.Unchecked)
        self._log(f"✔ {self._name(row)} → {Path(path).name}")
        self._advance()

    def _skipped(self, row: int, reason: str):
        self._state(row, f"⏭ {reason}")
        self._log(f"⏭ {self._name(row)}: {reason}")
        self._advance()

    def _failed(self, row: int, message: str):
        self._state(row, f"✖ Erro: {message[:70]}")
        self._log(f"✖ {self._name(row)}: {message}")
        self._advance()

    def _all_finished(self):
        minutes = (time.monotonic() - self.started_at) / 60
        self._log(f"Fila concluída em {minutes:.1f} min.")
        self._set_running(False)
        self._update_summary()
        self.thread = None

    def _log(self, text: str):
        self.log.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")

    def closeEvent(self, event):
        if self.thread and self.thread.isRunning():
            answer = QMessageBox.question(
                self, "Dublar pasta",
                "A fila ainda está rodando. Parar depois do vídeo atual e fechar quando ele terminar?",
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self.request_stop()
            self.thread.wait()
        if self.check_thread and self.check_thread.isRunning():
            self.check_thread.requestInterruption()
            self.check_thread.wait()
        event.accept()
