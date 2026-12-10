APP_STYLE = """
QWidget { background: #100d18; color: #eeeaf7; font: 10pt "Segoe UI"; }
QMainWindow, QDialog { background: #0d0a13; }
QFrame#card { background: #191326; border: 1px solid #33244b; border-radius: 14px; }
QLabel, QCheckBox, QRadioButton { background: transparent; }
QLabel#title { font-size: 22pt; font-weight: 700; color: #f6f0ff; }
QLabel#muted { color: #a79bb9; }
QLabel#heading { font-size: 12pt; font-weight: 600; color: #f6f0ff; }
QLabel#ok { color: #7ee2a8; }
QLabel#warn { color: #ffb86b; }
QPushButton { background: #302442; border: 1px solid #4a3565; border-radius: 8px; padding: 8px 14px; }
QPushButton:hover { background: #3e2d57; border-color: #8355b7; }
QPushButton#primary { background: #7c3aed; border-color: #985cff; font-weight: 600; }
QPushButton#primary:hover { background: #8b4cf5; }
QPushButton#danger { background: #3a1f2b; border-color: #6b2f45; }
QPushButton#danger:hover { background: #4d2638; border-color: #b04a6e; }
QPushButton:disabled { color: #736980; background: #201a29; border-color: #2a2234; }
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit, QTextEdit {
    background: #21182f; border: 1px solid #48345f; border-radius: 7px; padding: 6px;
    selection-background-color: #7c3aed;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #985cff; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #5a4378; border-radius: 4px; background: #21182f; }
QCheckBox::indicator:checked { background: #7c3aed; border-color: #985cff; }
QProgressBar { background: #21182f; border: 0; border-radius: 6px; height: 12px; text-align: center; }
QProgressBar::chunk { background: #8b5cf6; border-radius: 6px; }
QSlider::groove:horizontal { height: 5px; background: #30263d; border-radius: 2px; }
QSlider::handle:horizontal { background: #a878ff; width: 15px; margin: -5px 0; border-radius: 7px; }
QTabWidget::pane { border: 1px solid #33244b; border-radius: 10px; background: #191326; top: -1px; }
QTabBar::tab { background: #1b1529; border: 1px solid #33244b; padding: 8px 16px; margin-right: 3px;
    border-top-left-radius: 8px; border-top-right-radius: 8px; color: #b7abc9; }
QTabBar::tab:selected { background: #191326; color: #f6f0ff; border-bottom-color: #191326; }
QTabBar::tab:hover { color: #f6f0ff; }
QTableWidget { background: #150f20; alternate-background-color: #1a1327; gridline-color: #2c2140;
    border: 1px solid #33244b; border-radius: 8px; selection-background-color: #4b2d7a; }
QHeaderView::section { background: #221a33; color: #cfc3e3; border: 0; border-right: 1px solid #2c2140;
    padding: 6px; font-weight: 600; }
QTableCornerButton::section { background: #221a33; border: 0; }
QMenuBar { background: #0d0a13; padding: 2px 8px; }
QMenuBar::item { padding: 5px 10px; border-radius: 6px; }
QMenuBar::item:selected { background: #302442; }
QMenu { background: #191326; border: 1px solid #4a3565; padding: 4px; }
QMenu::item { padding: 6px 22px; border-radius: 6px; }
QMenu::item:selected { background: #4b2d7a; }
QMenu::separator { height: 1px; background: #33244b; margin: 4px 8px; }
QGroupBox { border: 1px solid #33244b; border-radius: 10px; margin-top: 14px; padding: 12px 10px 10px 10px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #cfc3e3; font-weight: 600; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #3a2d52; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #5a4378; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #3a2d52; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QToolTip { background: #221a33; color: #eeeaf7; border: 1px solid #4a3565; padding: 5px; }
"""
