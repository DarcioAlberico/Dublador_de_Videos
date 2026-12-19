"""Janela Revisar legenda: original e tradução lado a lado, avisos e edição antes de dublar."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..chess_terms import speakable
from ..review import ALERT_LABELS, Row, check_rows, describe_alerts, pair_rows, save_reviewed
from ..subtitles import Cue, load_subtitles

COL_TIME, COL_ORIGINAL, COL_TEXT, COL_ALERTS = range(4)
WARN_COLOR, REMOVED_COLOR, EDITED_COLOR = QColor("#ffb86b"), QColor("#8a6f7c"), QColor("#7ee2a8")


def clock(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes:02d}:{secs:02d}"


class ReviewDialog(QDialog):
    play_requested = Signal(float, float)   # início e fim da fala, em segundos
    saved = Signal(str)                     # caminho da legenda PT-BR gravada
    closed = Signal()

    def __init__(self, translated: Path, original: Path | None = None, language: str | None = None,
                 parent=None, timing=None):
        super().__init__(parent)
        self.setWindowTitle(f"Revisar legenda — {translated.name}")
        self.resize(1180, 720)
        self.translated_path, self.original_path = Path(translated), Path(original) if original else None
        self.language, self.timing = language, timing
        translated_cues = load_subtitles(self.translated_path)
        self.original_cues = load_subtitles(self.original_path) if self.original_path else []
        self.rows: list[Row] = check_rows(pair_rows(self.original_cues, translated_cues), language, timing)
        self.initial = [cue.text for cue in translated_cues]
        self.removed: set[int] = set()
        self.saved_state = self._state()
        self._filling = False
        self._build()
        self._fill()

    # ---------- montagem ----------
    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        title = QLabel("Revisar legenda")
        title.setObjectName("heading")
        layout.addWidget(title)
        note = QLabel("Dê dois cliques na tradução para editar. A dublagem lê exatamente o que estiver aqui. "
                      "Ao salvar, a versão anterior fica guardada numa cópia .bak.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)

        filters = QHBoxLayout()
        self.filter = QComboBox()
        self.filter.addItem("Todas as falas", "")
        self.filter.addItem("Com algum aviso", "*")
        for code, label in ALERT_LABELS.items():
            self.filter.addItem(f"Aviso: {label}", code)
        self.filter.addItem("Editadas", "#editadas")
        self.filter.addItem("Marcadas para remover", "#removidas")
        self.filter.currentIndexChanged.connect(self.apply_filter)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar no original ou na tradução")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        filters.addWidget(self.filter)
        filters.addWidget(self.search, 1)
        layout.addLayout(filters)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Tempo", "Original", "Tradução (editável)", "Avisos"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_TIME, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_ORIGINAL, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_TEXT, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_ALERTS, QHeaderView.Interactive)
        header.resizeSection(COL_ALERTS, 210)
        self.table.itemChanged.connect(self._edited)
        self.table.currentCellChanged.connect(lambda *_: self._show_spoken())
        layout.addWidget(self.table, 1)

        self.spoken = QLabel()
        self.spoken.setObjectName("muted")
        self.spoken.setWordWrap(True)
        layout.addWidget(self.spoken)

        buttons = QHBoxLayout()
        self.play_button = QPushButton("▶ Ver no vídeo")
        self.play_button.setToolTip("Toca este trecho no player (F5)")
        self.play_button.clicked.connect(self.play_current)
        self.next_button = QPushButton("Próximo aviso")
        self.next_button.setToolTip("Vai para a próxima fala com aviso (F4)")
        self.next_button.clicked.connect(self.next_alert)
        self.remove_button = QPushButton("Remover / manter fala")
        self.remove_button.setToolTip("Para falas inventadas num silêncio: somem das duas legendas ao salvar")
        self.remove_button.clicked.connect(self.toggle_removed)
        self.restore_button = QPushButton("Desfazer fala")
        self.restore_button.setToolTip("Volta as falas selecionadas ao texto que estava no arquivo")
        self.restore_button.clicked.connect(self.restore_selected)
        self.summary = QLabel()
        self.summary.setObjectName("muted")
        self.save_button = QPushButton("Salvar legenda")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self.save)
        close = QPushButton("Fechar")
        close.clicked.connect(self.close)
        for button in (self.play_button, self.next_button, self.remove_button, self.restore_button):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(self.save_button)
        buttons.addWidget(close)
        layout.addWidget(self.summary)
        layout.addLayout(buttons)
        for button in (self.play_button, self.next_button, self.remove_button, self.restore_button,
                       self.save_button, close):
            button.setAutoDefault(False)   # Enter termina a edição da célula, não aperta botão
        for keys, slot in (("F5", self.play_current), ("F4", self.next_alert), ("Ctrl+S", self.save)):
            QShortcut(QKeySequence(keys), self, activated=slot)

    def _fill(self):
        self._filling = True
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(self.rows))
        for r, row in enumerate(self.rows):
            values = [clock(row.translated.start), row.original.text if row.original else "—", row.translated.text, ""]
            for c, value in enumerate(values):
                item = QTableWidgetItem(value)
                if c != COL_TEXT:
                    item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                self.table.setItem(r, c, item)
            self._paint(r)
        self.table.resizeRowsToContents()
        self.table.setUpdatesEnabled(True)
        self._filling = False
        if self.rows:
            self.table.setCurrentCell(0, COL_TEXT)
        self._update_summary()

    def showEvent(self, event):
        super().showEvent(event)
        self.table.resizeRowsToContents()   # só agora as colunas têm a largura final

    def _paint(self, r: int):
        row, removed = self.rows[r], r in self.removed
        alerts = self.table.item(r, COL_ALERTS)
        alerts.setText("será removida" if removed else describe_alerts(row.alerts))
        alerts.setToolTip(alerts.text())
        alerts.setForeground(REMOVED_COLOR if removed else WARN_COLOR)
        text = self.table.item(r, COL_TEXT)
        font = text.font()
        font.setStrikeOut(removed)
        text.setFont(font)
        if removed:
            text.setForeground(REMOVED_COLOR)
        elif self._is_edited(r):
            text.setForeground(EDITED_COLOR)
        else:
            text.setData(Qt.ForegroundRole, None)

    # ---------- edição ----------
    def _state(self):
        return [row.translated.text for row in self.rows], set(self.removed)

    def is_dirty(self) -> bool:
        return self._state() != self.saved_state

    def _is_edited(self, r: int) -> bool:
        return self.rows[r].translated.text != self.initial[r]

    def _set_text(self, r: int, text: str):
        cue = self.rows[r].translated
        self.rows[r].translated = Cue(cue.start, cue.end, text)

    def _refresh(self, changed: list[int]):
        check_rows(self.rows, self.language, self.timing)
        self._filling = True
        for r in changed:
            self.table.item(r, COL_TEXT).setText(self.rows[r].translated.text)
            self._paint(r)
        self._filling = False
        self._show_spoken()
        self._update_summary()

    def _edited(self, item: QTableWidgetItem):
        if self._filling or item.column() != COL_TEXT:
            return
        self._set_text(item.row(), " ".join(item.text().split()))
        self._refresh([item.row()])
        self.table.resizeRowToContents(item.row())

    def selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectionModel().selectedRows()
                       if not self.table.isRowHidden(index.row())})

    def toggle_removed(self):
        rows = self.selected_rows()
        if not rows:
            return
        if all(r in self.removed for r in rows):
            self.removed.difference_update(rows)
        else:
            self.removed.update(rows)
        self._refresh(rows)

    def restore_selected(self):
        rows = self.selected_rows()
        for r in rows:
            self._set_text(r, self.initial[r])
        self.removed.difference_update(rows)
        self._refresh(rows)

    # ---------- navegação ----------
    def apply_filter(self, *_):
        kind, needle = self.filter.currentData(), self.search.text().strip().casefold()
        for r, row in enumerate(self.rows):
            if kind == "":
                visible = True
            elif kind == "*":
                visible = bool(row.alerts)
            elif kind == "#editadas":
                visible = self._is_edited(r)
            elif kind == "#removidas":
                visible = r in self.removed
            else:
                visible = kind in row.alerts
            if visible and needle:
                visible = needle in row.translated.text.casefold() or bool(
                    row.original and needle in row.original.text.casefold())
            self.table.setRowHidden(r, not visible)
        self._update_summary()

    def next_alert(self):
        start = self.table.currentRow()
        for r in list(range(start + 1, len(self.rows))) + list(range(0, start + 1)):
            if self.rows[r].alerts and r not in self.removed and not self.table.isRowHidden(r):
                self.table.setCurrentCell(r, COL_TEXT)
                self.table.scrollToItem(self.table.item(r, COL_TEXT), QAbstractItemView.PositionAtCenter)
                return

    def play_current(self):
        r = self.table.currentRow()
        if 0 <= r < len(self.rows):
            cue = self.rows[r].translated
            self.play_requested.emit(cue.start, cue.end)

    def _show_spoken(self):
        r = self.table.currentRow()
        if 0 <= r < len(self.rows):
            self.spoken.setText("A voz lê: " + (speakable(self.rows[r].translated.text) or "(nada)"))

    def _update_summary(self):
        alerts = sum(bool(row.alerts) for r, row in enumerate(self.rows) if r not in self.removed)
        edited = sum(self._is_edited(r) for r in range(len(self.rows)))
        visible = sum(not self.table.isRowHidden(r) for r in range(self.table.rowCount()))
        text = f"{visible} de {len(self.rows)} falas • {alerts} com aviso • {edited} editadas"
        if self.removed:
            text += f" • {len(self.removed)} a remover"
        self.summary.setText(text)

    # ---------- gravação ----------
    def save(self) -> bool:
        # A célula ainda em edição só entra na tabela quando perde o foco.
        self.table.setFocus()
        if not self.is_dirty():
            self.summary.setText("Nada mudou desde a última gravação.")
            return True
        empty = [r for r, row in enumerate(self.rows) if r not in self.removed and not row.translated.text]
        if empty:
            QMessageBox.warning(self, "Revisar legenda", (
                f"A fala de {clock(self.rows[empty[0]].translated.start)} está sem texto. "
                "Escreva a tradução ou marque para remover."))
            return False
        translated = [row.translated for r, row in enumerate(self.rows) if r not in self.removed]
        gone = {self.rows[r].original_index for r in self.removed} - {None}
        originals = [cue for i, cue in enumerate(self.original_cues) if i not in gone]
        try:
            save_reviewed(self.translated_path, translated)
            if gone:
                save_reviewed(self.original_path, originals)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Revisar legenda", f"Não consegui salvar:\n{exc}")
            return False
        current, had_removed = self.table.currentRow(), bool(self.removed)
        self.original_cues = originals
        self.rows = check_rows(pair_rows(originals, translated), self.language, self.timing)
        self.initial = [cue.text for cue in translated]
        self.removed = set()
        self.saved_state = self._state()
        if had_removed:
            self._fill()
            self.table.setCurrentCell(min(current, len(self.rows) - 1), COL_TEXT)
        else:
            self._refresh(list(range(len(self.rows))))
        self.apply_filter()
        self.summary.setText(f"Salvo às {time.strftime('%H:%M')} em {self.translated_path.name}.")
        self.saved.emit(str(self.translated_path))
        return True

    def closeEvent(self, event):
        self.table.setFocus()
        if self.is_dirty():
            answer = QMessageBox.question(
                self, "Revisar legenda", "Há mudanças não salvas. Salvar antes de fechar?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            )
            if answer == QMessageBox.Cancel or (answer == QMessageBox.Save and not self.save()):
                event.ignore()
                return
        event.accept()
        self.closed.emit()

    def reject(self):
        # Esc passa por aqui: usa a mesma pergunta do botão Fechar.
        self.close()
