"""Janela pequena para acrescentar uma correção ao glossário sem abrir o editor completo."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout,
)

from .. import glossary_store


class QuickCorrectionDialog(QDialog):
    def __init__(self, parent=None, example: str = "", path: Path | None = None, can_reapply: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Adicionar correção ao glossário")
        self.resize(620, 300)
        self.path = path
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        title = QLabel("Adicionar correção")
        title.setObjectName("heading")
        layout.addWidget(title)
        note = QLabel("Toda vez que a tradução escrever a expressão da esquerda, ela vira a da direita. "
                      "Maiúsculas no começo da frase são mantidas.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)

        form = QFormLayout()
        self.wrong = QLineEdit()
        self.wrong.setPlaceholderText("ex.: cavaleiro")
        self.right = QLineEdit()
        self.right.setPlaceholderText("ex.: cavalo")
        self.example = QLineEdit(example)
        self.example.setPlaceholderText("Frase para testar (opcional)")
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        self.preview.setObjectName("ok")
        form.addRow("Errado", self.wrong)
        form.addRow("Certo", self.right)
        form.addRow("Testar em", self.example)
        form.addRow("", self.preview)
        layout.addLayout(form)
        self.reapply = QCheckBox("Reaplicar o glossário à legenda aberta depois de salvar")
        self.reapply.setVisible(can_reapply)
        self.reapply.setChecked(can_reapply)
        layout.addWidget(self.reapply)
        layout.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton("Adicionar")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self.save)
        buttons.addWidget(cancel)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)
        for edit in (self.wrong, self.right, self.example):
            edit.textChanged.connect(self.update_preview)
        self.update_preview()

    def update_preview(self):
        wrong, right = self.wrong.text().strip(), self.right.text().strip()
        self.save_button.setEnabled(bool(wrong and right))
        text = self.example.text().strip()
        if not (text and wrong and right):
            self.preview.setText("")
            return
        from ..chess_terms import _replace

        result = _replace(text, {wrong: right})
        self.preview.setText("→ " + result if result != text else "(a expressão não aparece nesta frase)")

    def save(self):
        try:
            glossary_store.add_correction(self.wrong.text(), self.right.text(), self.path)
        except Exception as exc:
            QMessageBox.warning(self, "Glossário", str(exc))
            return
        self.accept()
