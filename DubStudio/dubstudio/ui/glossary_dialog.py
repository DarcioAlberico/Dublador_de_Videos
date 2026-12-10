"""Editor do glossário de xadrez: correções, termos do Gemini, concordância,
regras importadas, dicas de transcrição e um teste ao vivo do resultado."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from .. import glossary_store
from ..chess_terms import GLOSSARY_PATH, postprocess_cues, speakable
from ..subtitles import Cue

LIST_SEPARATOR = ", "


class EditableTable(QWidget):
    """Tabela com busca, botões de adicionar/remover e aviso de alteração."""

    changed = Signal()

    def __init__(self, headers: list[str], *, read_only: bool = False, checkable: bool = False,
                 placeholder: str = "Buscar…", hint: str = ""):
        super().__init__()
        self.read_only = read_only
        self.checkable = checkable
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(placeholder)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        top.addWidget(self.search, 1)
        self.count = QLabel()
        self.count.setObjectName("muted")
        top.addWidget(self.count)
        if not read_only:
            self.add_button = QPushButton("+ Adicionar")
            self.add_button.clicked.connect(self.add_empty_row)
            self.remove_button = QPushButton("Remover")
            self.remove_button.setObjectName("danger")
            self.remove_button.clicked.connect(self.remove_selected)
            top.addWidget(self.add_button)
            top.addWidget(self.remove_button)
        layout.addLayout(top)
        if hint:
            label = QLabel(hint)
            label.setObjectName("muted")
            label.setWordWrap(True)
            layout.addWidget(label)
        columns = ([""] if checkable else []) + headers
        self.table = QTableWidget(0, len(columns))
        self.table.setHorizontalHeaderLabels(columns)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        header = self.table.horizontalHeader()
        for index in range(len(columns)):
            header.setSectionResizeMode(index, QHeaderView.Stretch)
        if checkable:
            header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        if read_only:
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemChanged.connect(self._item_changed)
        layout.addWidget(self.table, 1)
        self._loading = False

    @property
    def offset(self) -> int:
        return 1 if self.checkable else 0

    def set_rows(self, rows: list[list[str]], checked: list[bool] | None = None):
        self._loading = True
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        for index, row in enumerate(rows):
            self._append(row, checked[index] if checked else True)
        self._loading = False
        self._filter()

    def _append(self, row: list[str], checked: bool = True) -> int:
        position = self.table.rowCount()
        self.table.insertRow(position)
        if self.checkable:
            box = QTableWidgetItem()
            box.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            box.setCheckState(Qt.Checked if checked else Qt.Unchecked)
            self.table.setItem(position, 0, box)
        for column, value in enumerate(row):
            item = QTableWidgetItem(value)
            if self.read_only:
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(position, column + self.offset, item)
        return position

    def rows(self) -> list[list[str]]:
        result = []
        for row in range(self.table.rowCount()):
            values = []
            for column in range(self.offset, self.table.columnCount()):
                item = self.table.item(row, column)
                values.append(item.text().strip() if item else "")
            result.append(values)
        return result

    def checked(self) -> list[bool]:
        if not self.checkable:
            return []
        return [self.table.item(r, 0).checkState() == Qt.Checked for r in range(self.table.rowCount())]

    def add_empty_row(self, values: list[str] | None = None):
        self.search.clear()
        position = self._append(values or [""] * (self.table.columnCount() - self.offset))
        self.table.scrollToItem(self.table.item(position, self.offset))
        self.table.setCurrentCell(position, self.offset)
        if not values:
            self.table.editItem(self.table.item(position, self.offset))
        self._update_count()
        self.changed.emit()
        return position

    def remove_selected(self):
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self._update_count()
            self.changed.emit()

    def _item_changed(self, *_):
        if not self._loading:
            self.changed.emit()

    def _filter(self, *_):
        needle = self.search.text().strip().lower()
        for row in range(self.table.rowCount()):
            texts = [self.table.item(row, c).text().lower() for c in range(self.offset, self.table.columnCount())
                     if self.table.item(row, c)]
            self.table.setRowHidden(row, bool(needle) and not any(needle in t for t in texts))
        self._update_count()

    def _update_count(self):
        total = self.table.rowCount()
        visible = sum(not self.table.isRowHidden(r) for r in range(total))
        self.count.setText(f"{total} itens" if visible == total else f"{visible} de {total}")


class GlossaryDialog(QDialog):
    """Janela do glossário. `path` permite abrir outro arquivo (usado nos testes)."""

    saved = Signal()

    def __init__(self, parent=None, path: Path | None = None, source_language: str = "en"):
        super().__init__(parent)
        self.path = path or GLOSSARY_PATH
        self.setWindowTitle("Glossário de xadrez")
        self.resize(1000, 700)
        self.dirty = False
        self.raw = glossary_store.load_raw(self.path)
        self.imported = glossary_store.load_imported(self.path)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        title = QLabel("Glossário de xadrez")
        title.setObjectName("heading")
        layout.addWidget(title)
        intro = QLabel(
            "As correções valem para a próxima tradução (IA local e Gemini). Os termos orientam o Gemini; "
            "a aba Testar mostra na hora como uma frase vai ficar na legenda e na voz."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._build_corrections()
        self._build_terms()
        self._build_verbs()
        self._build_imported()
        self._build_hints()
        self._build_test(source_language)

        bottom = QHBoxLayout()
        self.state = QLabel()
        self.state.setObjectName("muted")
        bottom.addWidget(self.state, 1)
        open_file = QPushButton("Abrir arquivo JSON")
        open_file.setToolTip(str(self.path))
        open_file.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path))))
        bottom.addWidget(open_file)
        self.save_button = QPushButton("Salvar")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self.save)
        bottom.addWidget(self.save_button)
        close = QPushButton("Fechar")
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        QShortcut(QKeySequence.Save, self, activated=self.save)

        self.preview_timer = QTimer(self, singleShot=True, interval=250, timeout=self.update_preview)
        for table in (self.corrections, self.terms, self.verbs, self.imported_table, self.hints):
            table.changed.connect(self._mark_dirty)
        self._set_dirty(False)
        self.update_preview()

    # ---------- abas ----------
    def _build_corrections(self):
        self.corrections = EditableTable(
            ["Tradução errada", "Correção"], placeholder="Buscar correção…",
            hint="Trocadas automaticamente depois da tradução, palavra inteira, mantendo maiúsculas. "
                 "Só coloque o que nunca está certo num vídeo de xadrez (ex.: cavaleiro → cavalo). "
                 "Frases com artigo resolvem gênero: \"o arquivo aberto\" → \"a coluna aberta\".",
        )
        self.corrections.set_rows([[k, v] for k, v in self.raw.get("correcoes_automaticas", {}).items()])
        self.tabs.addTab(self.corrections, "Correções")

    def _build_terms(self):
        self.terms = EditableTable(
            ["Português", "Inglês", "Espanhol", "Nunca usar", "Nota"], placeholder="Buscar termo…",
            hint="Vão para o prompt do Gemini como terminologia obrigatória. Separe várias formas com vírgula.",
        )
        rows = [[t.get("pt", ""), LIST_SEPARATOR.join(t.get("en", [])), LIST_SEPARATOR.join(t.get("es", [])),
                 LIST_SEPARATOR.join(t.get("nunca", [])), t.get("nota", "")] for t in self.raw.get("termos", [])]
        self.terms.set_rows(rows)
        self.tabs.addTab(self.terms, "Termos (Gemini)")

    def _build_verbs(self):
        imported = len(self.imported.get("verbos_plural", {}))
        self.verbs = EditableTable(
            ["Singular", "Plural"], placeholder="Buscar verbo…",
            hint=f"Concordância de \"as brancas/as pretas\": \"o branco joga\" vira \"as brancas jogam\". "
                 f"Já existem {imported} verbos importados do Substituicoes.txt; acrescente aqui os que faltarem "
                 "(os seus têm prioridade).",
        )
        self.verbs.set_rows([[k, v] for k, v in self.raw.get("verbos_plural", {}).items()])
        self.tabs.addTab(self.verbs, "Concordância")

    def _build_imported(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 10, 10)
        self.imported_table = EditableTable(
            ["Tradução errada", "Correção"], read_only=True, checkable=True, placeholder="Buscar regra importada…",
            hint="Regras extraídas do glossario/Substituicoes.txt. Desmarque uma regra para desativá-la; "
                 "para mudar a correção, crie uma com a mesma palavra na aba Correções (ela tem prioridade).",
        )
        disabled = {k.lower() for k in self.raw.get("importadas_desativadas", [])}
        items = list(self.imported.get("correcoes_importadas", {}).items())
        self.imported_table.set_rows([[k, v] for k, v in items], [k.lower() not in disabled for k, _ in items])
        layout.addWidget(self.imported_table, 1)
        row = QHBoxLayout()
        reimport = QPushButton("Reimportar do Substituicoes.txt")
        reimport.clicked.connect(self.reimport)
        row.addWidget(reimport)
        folder = QPushButton("Abrir pasta glossario")
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path.parent / "glossario"))))
        row.addWidget(folder)
        row.addStretch()
        layout.addLayout(row)
        self.tabs.addTab(page, "Importadas")

    def _build_hints(self):
        self.hints = EditableTable(
            ["Idioma (código)", "Dica de vocabulário para o WhisperX"], placeholder="Buscar…",
            hint="Usada quando o idioma original é escolhido na lista (en, es, fr...). Ajuda a transcrição a "
                 "escrever nomes de peças e lances corretamente.",
        )
        self.hints.set_rows([[k, v] for k, v in self.raw.get("dica_transcricao", {}).items()])
        self.hints.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tabs.addTab(self.hints, "Transcrição")

    def _build_test(self, source_language: str):
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.test_source = QComboBox()
        for label, code in [("Inglês", "en"), ("Espanhol", "es"), ("Francês", "fr"), ("Alemão", "de"),
                            ("Italiano", "it"), ("Português", "pt")]:
            self.test_source.addItem(label, code)
        index = self.test_source.findData(source_language)
        self.test_source.setCurrentIndex(max(0, index))
        self.test_source.currentIndexChanged.connect(self.update_preview)
        form.addRow("Notação do idioma original", self.test_source)
        layout.addLayout(form)
        layout.addWidget(QLabel("Frase traduzida (cole aqui uma fala da legenda):"))
        self.test_input = QPlainTextEdit()
        self.test_input.setPlainText("O branco joga Nf3 e o preto responde com o cavaleiro no arquivo c, Qxd5+ e O-O.")
        self.test_input.setMaximumHeight(90)
        self.test_input.textChanged.connect(lambda: self.preview_timer.start())
        layout.addWidget(self.test_input)
        layout.addWidget(QLabel("Na legenda (depois do glossário):"))
        self.test_subtitle = QPlainTextEdit(readOnly=True)
        self.test_subtitle.setMaximumHeight(90)
        layout.addWidget(self.test_subtitle)
        layout.addWidget(QLabel("Na voz (como será falado):"))
        self.test_voice = QPlainTextEdit(readOnly=True)
        self.test_voice.setMaximumHeight(90)
        layout.addWidget(self.test_voice)
        quick = QHBoxLayout()
        quick.addWidget(QLabel("Corrigir:"))
        self.quick_wrong = QLineEdit(placeholderText="palavra errada")
        self.quick_right = QLineEdit(placeholderText="correção")
        add = QPushButton("+ Adicionar correção")
        add.clicked.connect(self.quick_add)
        self.quick_right.returnPressed.connect(self.quick_add)
        quick.addWidget(self.quick_wrong, 1)
        quick.addWidget(QLabel("→"))
        quick.addWidget(self.quick_right, 1)
        quick.addWidget(add)
        layout.addLayout(quick)
        layout.addStretch()
        self.tabs.addTab(page, "Testar")

    # ---------- dados ----------
    def current_glossary(self) -> dict:
        glossary = dict(self.raw)
        glossary["correcoes_automaticas"] = {w: r for w, r in self.corrections.rows() if w and r}
        split = lambda text: [w.strip() for w in text.split(",") if w.strip()]
        glossary["termos"] = [
            {"pt": pt, "en": split(en), "es": split(es), "nunca": split(never), "nota": note}
            for pt, en, es, never, note in self.terms.rows() if pt
        ]
        verbs = {s: p for s, p in self.verbs.rows() if s and p}
        if verbs or "verbos_plural" in self.raw:
            glossary["verbos_plural"] = verbs
        disabled = [row[0] for row, on in zip(self.imported_table.rows(), self.imported_table.checked()) if not on]
        if disabled or "importadas_desativadas" in self.raw:
            glossary["importadas_desativadas"] = disabled
        glossary["dica_transcricao"] = {lang: text for lang, text in self.hints.rows() if lang and text}
        return glossary

    def problems(self) -> list[str]:
        issues = []
        wrongs = [w.lower() for w, r in self.corrections.rows() if w]
        duplicated = sorted({w for w in wrongs if wrongs.count(w) > 1})
        if duplicated:
            issues.append("Correções repetidas: " + ", ".join(duplicated[:5]))
        incomplete = [w or r for w, r in self.corrections.rows() if bool(w) != bool(r)]
        if incomplete:
            issues.append("Correções sem os dois lados preenchidos: " + ", ".join(incomplete[:5]))
        return issues

    def update_preview(self):
        try:
            glossary = glossary_store.merged(self.current_glossary(), self.imported)
            text = self.test_input.toPlainText().strip()
            result = postprocess_cues([Cue(0, 1, text)], self.test_source.currentData(), glossary)[0].text if text else ""
            self.test_subtitle.setPlainText(result)
            self.test_voice.setPlainText(speakable(result))
        except Exception as exc:  # um erro de digitação não pode derrubar a janela
            self.test_subtitle.setPlainText(f"Erro: {exc}")
            self.test_voice.clear()

    def quick_add(self):
        wrong, right = self.quick_wrong.text().strip(), self.quick_right.text().strip()
        if not wrong or not right:
            return
        for row in range(self.corrections.table.rowCount()):
            item = self.corrections.table.item(row, 0)
            if item and item.text().strip().lower() == wrong.lower():
                self.corrections.table.item(row, 1).setText(right)
                break
        else:
            self.corrections.add_empty_row([wrong, right])
        self.quick_wrong.clear()
        self.quick_right.clear()
        self.update_preview()

    def reimport(self):
        if self.dirty and QMessageBox.question(self, "Reimportar", "Salvar as alterações antes de reimportar?") == QMessageBox.Yes:
            self.save()
        try:
            summary = glossary_store.run_import()
        except Exception as exc:
            QMessageBox.critical(self, "Reimportar", f"Não foi possível reimportar:\n{exc}")
            return
        self.imported = glossary_store.load_imported(self.path)
        disabled = {row[0].lower() for row, on in zip(self.imported_table.rows(), self.imported_table.checked()) if not on}
        items = list(self.imported.get("correcoes_importadas", {}).items())
        self.imported_table.set_rows([[k, v] for k, v in items], [k.lower() not in disabled for k, _ in items])
        self.update_preview()
        QMessageBox.information(self, "Reimportar", summary or "Importação concluída.")

    # ---------- salvar ----------
    def _mark_dirty(self):
        self._set_dirty(True)
        self.preview_timer.start()

    def _set_dirty(self, dirty: bool):
        self.dirty = dirty
        self.state.setText("● Alterações não salvas" if dirty else "Tudo salvo")
        self.state.setObjectName("warn" if dirty else "muted")
        self.state.style().unpolish(self.state)
        self.state.style().polish(self.state)

    def save(self) -> bool:
        issues = self.problems()
        if issues:
            QMessageBox.warning(self, "Glossário", "Corrija antes de salvar:\n\n" + "\n".join(issues))
            return False
        try:
            glossary = self.current_glossary()
            disk = glossary_store.load_raw(self.path)
            outside = disk != self.raw
            if outside:
                # O arquivo mudou enquanto a janela estava aberta: junta em vez de sobrescrever.
                glossary = glossary_store.merge_edits(self.raw, glossary, disk)
            glossary_store.save_glossary(glossary, self.path)
        except Exception as exc:
            QMessageBox.critical(self, "Glossário", f"Não foi possível salvar:\n{exc}")
            return False
        self.raw = glossary_store.load_raw(self.path)
        if outside:
            self._reload_tables()
        self._set_dirty(False)
        if outside:
            self.state.setText("Salvo — juntei com mudanças feitas fora desta janela")
        self.saved.emit()
        return True

    def _reload_tables(self):
        """Mostra o arquivo como ficou depois de juntar, sem marcar alterações."""
        tables = (self.corrections, self.terms, self.verbs, self.imported_table, self.hints)
        for table in tables:
            table.blockSignals(True)
        self.corrections.set_rows([[k, v] for k, v in self.raw.get("correcoes_automaticas", {}).items()])
        self.terms.set_rows([[t.get("pt", ""), LIST_SEPARATOR.join(t.get("en", [])), LIST_SEPARATOR.join(t.get("es", [])),
                              LIST_SEPARATOR.join(t.get("nunca", [])), t.get("nota", "")] for t in self.raw.get("termos", [])])
        self.verbs.set_rows([[k, v] for k, v in self.raw.get("verbos_plural", {}).items()])
        disabled = {k.lower() for k in self.raw.get("importadas_desativadas", [])}
        items = list(self.imported.get("correcoes_importadas", {}).items())
        self.imported_table.set_rows([[k, v] for k, v in items], [k.lower() not in disabled for k, _ in items])
        self.hints.set_rows([[k, v] for k, v in self.raw.get("dica_transcricao", {}).items()])
        for table in tables:
            table.blockSignals(False)
        self.update_preview()

    def closeEvent(self, event):
        if self.dirty:
            answer = QMessageBox.question(
                self, "Glossário", "Salvar as alterações antes de fechar?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            )
            if answer == QMessageBox.Cancel or (answer == QMessageBox.Save and not self.save()):
                event.ignore()
                return
        event.accept()
