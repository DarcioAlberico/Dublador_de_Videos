"""Exportar para o PGN Tradutor Pro: traduções das aulas (CSV/TMX) e glossário (CSV)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ..chess_terms import GLOSSARY_PATH, load_glossary
from ..glossary_export import GROUPS, build_rules, count_groups, write_glossary_csv
from ..translation_pairs import Pair, collect_pairs, write_csv, write_tmx

TAB_PAIRS, TAB_GLOSSARY = range(2)
TYPE_LABELS = {"automatic": "automática", "suggestion": "sugestão", "cleanup": "limpeza"}


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.setWordWrap(False)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.Interactive)
    header.setSectionResizeMode(0, QHeaderView.Stretch)
    header.setSectionResizeMode(1, QHeaderView.Stretch)
    for column in range(2, len(headers)):
        table.setColumnWidth(column, 110)
    return table


def _fill(table: QTableWidget, rows: list[list[str]]):
    table.setUpdatesEnabled(False)
    table.setRowCount(len(rows))
    for r, values in enumerate(rows):
        for c, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            table.setItem(r, c, item)
    table.setUpdatesEnabled(True)


def _filter_rows(table: QTableWidget, text: str):
    needle = text.strip().casefold()
    for r in range(table.rowCount()):
        visible = not needle or any(
            needle in (table.item(r, c).text().casefold() if table.item(r, c) else "")
            for c in range(table.columnCount())
        )
        table.setRowHidden(r, not visible)


class ExportDialog(QDialog):
    def __init__(self, parent=None, folder: Path | None = None, tab: int = TAB_PAIRS,
                 glossary_path: Path = GLOSSARY_PATH):
        super().__init__(parent)
        self.setWindowTitle("Exportar para o PGN Tradutor Pro")
        self.resize(1040, 700)
        self.glossary_path = glossary_path
        self.pairs: list[Pair] = []
        self.analyzed_folder: Path | None = None
        self.glossary: dict = {}

        layout = QVBoxLayout(self)
        intro = QLabel("Gera arquivos que o PGN Tradutor Pro importa: as traduções das aulas vão para o banco "
                       "(Ferramentas → Importar CSV) e o glossário para o editor de glossário (Importar CSV). "
                       "O TMX é uma memória de tradução para OmegaT, Trados, memoQ e afins.")
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._pairs_tab(folder), "Traduções das aulas")
        self.tabs.addTab(self._glossary_tab(), "Glossário")
        layout.addWidget(self.tabs, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close = QPushButton("Fechar")
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        layout.addLayout(footer)

        self.tabs.setCurrentIndex(tab)
        if folder:
            self.analyze()

    # ---------- Traduções ----------
    def _pairs_tab(self, folder: Path | None) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)

        row = QHBoxLayout()
        row.addWidget(QLabel("Pasta das aulas:"))
        self.folder_edit = QLineEdit(str(folder or ""))
        self.folder_edit.setPlaceholderText("Pasta com aula.en.srt e aula.pt-BR.srt (as subpastas também entram)")
        self.folder_edit.returnPressed.connect(self.analyze)
        row.addWidget(self.folder_edit, 1)
        choose = QPushButton("Escolher…")
        choose.clicked.connect(self.choose_folder)
        row.addWidget(choose)
        box.addLayout(row)

        options = QHBoxLayout()
        self.sentences = QCheckBox("Juntar as falas em frases completas")
        self.sentences.setChecked(True)
        self.sentences.setToolTip("A legenda corta frases no meio; juntas, elas viram pares úteis como memória de "
                                  "tradução. Desmarcado, cada fala da legenda vira um par.")
        self.sentences.toggled.connect(lambda _checked: self.analyze() if self.analyzed_folder else None)
        options.addWidget(self.sentences)
        options.addStretch(1)
        analyze = QPushButton("Analisar")
        analyze.clicked.connect(self.analyze)
        options.addWidget(analyze)
        box.addLayout(options)

        self.pairs_summary = QLabel("Escolha a pasta e clique em Analisar para ver os pares antes de exportar.")
        self.pairs_summary.setObjectName("muted")
        self.pairs_summary.setWordWrap(True)
        box.addWidget(self.pairs_summary)

        self.pairs_search = QLineEdit()
        self.pairs_search.setPlaceholderText("Filtrar pares…")
        self.pairs_search.textChanged.connect(lambda text: _filter_rows(self.pairs_table, text))
        box.addWidget(self.pairs_search)

        self.pairs_table = _table(["Original", "Tradução", "Idioma", "Aula"])
        self.pairs_table.setColumnWidth(2, 70)
        self.pairs_table.setColumnWidth(3, 200)
        box.addWidget(self.pairs_table, 1)

        formats = QHBoxLayout()
        formats.addWidget(QLabel("Formatos:"))
        self.csv_check = QCheckBox("CSV do banco de traduções")
        self.csv_check.setChecked(True)
        self.tmx_check = QCheckBox("TMX (memória de tradução)")
        self.tmx_check.setChecked(True)
        for check in (self.csv_check, self.tmx_check):
            check.toggled.connect(self._update_pairs_button)
            formats.addWidget(check)
        formats.addStretch(1)
        self.export_pairs_button = QPushButton("Exportar…")
        self.export_pairs_button.setObjectName("primary")
        self.export_pairs_button.clicked.connect(self.export_pairs)
        formats.addWidget(self.export_pairs_button)
        box.addLayout(formats)
        self._update_pairs_button()
        return page

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Pasta das aulas com legendas traduzidas", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)
            self.analyze()

    def analyze(self):
        text = self.folder_edit.text().strip()
        folder = Path(text) if text else None
        if not folder or not folder.is_dir():
            QMessageBox.information(self, "Exportar traduções", "Escolha uma pasta de aulas que exista.")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.pairs, report = collect_pairs(folder, self.sentences.isChecked())
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Exportar traduções", str(exc))
            return
        _fill(self.pairs_table, [[p.original, p.translation, p.source_language, p.source_file] for p in self.pairs])
        _filter_rows(self.pairs_table, self.pairs_search.text())
        QApplication.restoreOverrideCursor()
        self.analyzed_folder = folder
        if report.files:
            self.pairs_summary.setText(report.summary().replace("\n", "  ·  "))
        else:
            self.pairs_summary.setText("Nenhuma aula com as duas legendas (aula.en.srt e aula.pt-BR.srt) nesta pasta.")
        self._update_pairs_button()

    def _update_pairs_button(self, *_):
        self.export_pairs_button.setEnabled(bool(self.pairs) and (self.csv_check.isChecked() or self.tmx_check.isChecked()))

    def export_pairs(self):
        if not self.pairs or self.analyzed_folder is None:
            return
        want_csv, want_tmx = self.csv_check.isChecked(), self.tmx_check.isChecked()
        suffix = ".csv" if want_csv else ".tmx"
        filters = "CSV (*.csv)" if want_csv else "TMX (*.tmx)"
        name, _ = QFileDialog.getSaveFileName(self, "Salvar pares de tradução",
                                              str(self.analyzed_folder / f"pares_traducao{suffix}"), filters)
        if not name:
            return
        base = Path(name).with_suffix("")
        written = []
        try:
            if want_csv:
                written.append(write_csv(self.pairs, base.with_suffix(".csv")))
            if want_tmx:
                written.append(write_tmx(self.pairs, base.with_suffix(".tmx"), self.sentences.isChecked()))
        except OSError as exc:
            QMessageBox.warning(self, "Exportar traduções", f"Não consegui gravar o arquivo:\n{exc}")
            return
        steps = []
        if want_csv:
            steps.append("CSV: no PGN Tradutor Pro, Ferramentas → Importar CSV.")
        if want_tmx:
            steps.append("TMX: importe como memória de tradução no OmegaT, Trados, memoQ etc.")
        self._done("Exportar traduções", f"{len(self.pairs)} pares exportados.", written, steps)

    # ---------- Glossário ----------
    def _glossary_tab(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        try:
            self.glossary = load_glossary(self.glossary_path)
            counts = count_groups(self.glossary)
            problem = ""
        except Exception as exc:
            counts, problem = {}, f"Não consegui ler {self.glossary_path.name}: {exc}"

        heading = QLabel("O que exportar")
        heading.setObjectName("heading")
        box.addWidget(heading)
        self.group_checks: dict[str, QCheckBox] = {}
        tips = {
            "correcoes": "Entram como regras automáticas para traduções em português.",
            "termos": "Entram como sugestões só para o par do idioma (en>pt, es>pt): acham palavra que ficou sem traduzir.",
            "proibidas": "Entram como sugestões: fora do vídeo nem sempre estão erradas.",
            "importadas": "Vieram do Substituicoes.txt do próprio PGN Tradutor Pro; normalmente já estão lá.",
            "concordancia": "Duas regras automáticas por verbo, uma para as brancas e outra para as pretas.",
        }
        for key, label, default in GROUPS:
            check = QCheckBox(f"{label} — {counts.get(key, 0)}")
            check.setChecked(default)
            check.setToolTip(tips[key])
            check.toggled.connect(self.refresh_glossary)
            self.group_checks[key] = check
            box.addWidget(check)

        self.glossary_summary = QLabel(problem)
        self.glossary_summary.setObjectName("warn" if problem else "muted")
        self.glossary_summary.setWordWrap(True)
        box.addWidget(self.glossary_summary)

        self.glossary_search = QLineEdit()
        self.glossary_search.setPlaceholderText("Filtrar regras…")
        self.glossary_search.textChanged.connect(lambda text: _filter_rows(self.glossary_table, text))
        box.addWidget(self.glossary_search)

        self.glossary_table = _table(["Original", "Substituição", "Tipo", "Escopo"])
        box.addWidget(self.glossary_table, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        self.export_glossary_button = QPushButton("Exportar CSV…")
        self.export_glossary_button.setObjectName("primary")
        self.export_glossary_button.clicked.connect(self.export_glossary)
        row.addWidget(self.export_glossary_button)
        box.addLayout(row)
        if not problem:
            self.refresh_glossary()
        else:
            self.export_glossary_button.setEnabled(False)
        return page

    def selected_groups(self) -> set[str]:
        return {key for key, check in self.group_checks.items() if check.isChecked()}

    def refresh_glossary(self, *_):
        self.rules, dropped = build_rules(self.glossary, self.selected_groups())
        _fill(self.glossary_table, [[r.original, r.replacement, TYPE_LABELS.get(r.rule_type, r.rule_type), r.scope]
                                    for r in self.rules])
        _filter_rows(self.glossary_table, self.glossary_search.text())
        automatic = sum(r.rule_type == "automatic" for r in self.rules)
        text = f"{len(self.rules)} regras: {automatic} automáticas e {len(self.rules) - automatic} sugestões."
        if dropped:
            text += f" {dropped} repetidas ou vazias ficaram de fora."
        self.glossary_summary.setText(text)
        self.export_glossary_button.setEnabled(bool(self.rules))

    def export_glossary(self):
        name, _ = QFileDialog.getSaveFileName(self, "Salvar glossário",
                                              str(self.glossary_path.with_name("glossario_pgn_tradutor.csv")),
                                              "CSV (*.csv)")
        if not name:
            return
        try:
            path = write_glossary_csv(self.rules, Path(name).with_suffix(".csv"))
        except OSError as exc:
            QMessageBox.warning(self, "Exportar glossário", f"Não consegui gravar o arquivo:\n{exc}")
            return
        self._done("Exportar glossário", f"{len(self.rules)} regras exportadas.", [path],
                   ["No PGN Tradutor Pro, abra o Glossário e use Importar CSV. Ele mostra uma prévia "
                    "com as regras novas, as repetidas e os conflitos antes de gravar."])

    # ---------- comum ----------
    def _done(self, title: str, headline: str, files: list[Path], steps: list[str]):
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Information)
        box.setText(headline)
        box.setInformativeText("\n".join([*(str(f) for f in files), "", *steps]))
        open_folder = box.addButton("Abrir pasta", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() is open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(files[0].parent)))
