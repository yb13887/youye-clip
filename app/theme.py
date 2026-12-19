"""莫奈色系浅色主题 QSS（奶油底 + 睡莲青 + 淡紫/雾蓝）。"""

QSS = """
* { outline: none; }
QMainWindow, QWidget { background: #F5EFE3; color: #3E4A46; }
QWidget#Sidebar { background: #FBF8F1; border-right: 1px solid #E7DFD0; }
QLabel#Brand { font-size: 18px; font-weight: 800; color: #3D5A54; background: transparent; border: 0; letter-spacing: 1px; }
QLabel#BrandSub { font-size: 11px; color: #9A917F; }

QListWidget#Nav { background: transparent; border: 0; font-size: 13px; }
QListWidget#Nav::item { padding: 9px 10px; border-radius: 8px; color: #5E6C66; }
QListWidget#Nav::item:hover { background: #F0EADB; color: #3D5A54; }
QListWidget#Nav::item:selected { background: #DCE9E3; color: #2F5D55; font-weight: 600; }

QGroupBox {
    border: 1px solid #E7DFD0; border-radius: 10px; margin-top: 14px;
    padding: 12px 10px 8px 10px; background: #FFFDF8;
}
QGroupBox::title {
    subcontrol-origin: margin; left: 12px; padding: 0 6px;
    color: #8A7F6C; font-size: 11px; font-weight: 600; background: transparent;
}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {
    background: #FFFDF8; border: 1px solid #D9CFBC; border-radius: 7px;
    padding: 5px 8px; color: #3E4A46;
    selection-background-color: #B7D2C9; selection-color: #23302C;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
    border-color: #86AEA4;
}
QComboBox::drop-down { width: 20px; border-left: 1px solid #EDE5D5; background: #F8F3E8; }
QComboBox QAbstractItemView {
    background: #FFFDF8; border: 1px solid #D9CFBC; selection-background-color: #DCE9E3;
    selection-color: #2F5D55;
}

QSpinBox, QDoubleSpinBox { padding-right: 26px; min-height: 26px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 22px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 22px; }

QPushButton {
    background: #FFFDF8; border: 1px solid #D9CFBC; border-radius: 7px;
    padding: 6px 14px; color: #46544F; font-size: 12px;
}
QPushButton:hover:!disabled { border-color: #86AEA4; color: #2F5D55; background: #F6FAF8; }
QPushButton:pressed { background: #EDE6D6; }
QPushButton:disabled { color: #B9AF9E; border-color: #EDE6D6; background: #F9F5EC; }
QPushButton#Primary { background: #7FA39C; border-color: #7FA39C; color: #ffffff; font-weight: 600; }
QPushButton#Primary:hover:!disabled { background: #6B918A; border-color: #6B918A; color: #ffffff; }
QPushButton#Primary:disabled { background: #B9CFC8; border-color: #B9CFC8; color: #F4F8F6; }
QPushButton#Danger { color: #B45A5A; }

QTableWidget {
    background: #FFFDF8; alternate-background-color: #FBF7EE;
    gridline-color: #F0E9DB; border: 1px solid #E7DFD0; border-radius: 10px;
    selection-background-color: #DCE9E3; selection-color: #2F3F3A;
}
QHeaderView::section {
    background: #F1EADB; color: #6B6152; border: 0; border-bottom: 1px solid #E7DFD0;
    padding: 6px 8px; font-size: 11px;
}
QTableWidget::item { padding: 3px 6px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #D8CFBD; border-radius: 5px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #BFB39C; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; }
QScrollBar::handle:horizontal { background: #D8CFBD; border-radius: 5px; min-width: 24px; }
QScrollBar::handle:horizontal:hover { background: #BFB39C; }

QDockWidget { color: #8A7F6C; font-size: 11px; }
QDockWidget::title { background: #F1EADB; padding: 4px 10px; border-top: 1px solid #E7DFD0; }
QPlainTextEdit { background: #FFFDF8; border: 1px solid #E7DFD0; border-radius: 0; color: #46544F; }

QSlider::groove:horizontal { height: 5px; background: #E8E0D0; border-radius: 3px; }
QSlider::handle:horizontal { background: #7FA39C; width: 13px; margin: -5px 0; border-radius: 7px; }
QSlider::sub-page:horizontal { background: #A9C6BE; border-radius: 3px; }

QCheckBox { spacing: 6px; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #B7AD9B; border-radius: 4px; background: #FFFDF8; }
QCheckBox::indicator:checked { background: #7FA39C; border-color: #6B918A; }

QMessageBox { background: #FFFDF8; }
QToolTip { background: #46544F; color: #FBF8F1; border: 0; padding: 4px 6px; }
QSplitter::handle { background: #E7DFD0; }
QScrollArea { border: 0; background: transparent; }
QPushButton#BalanceChip {
    background: #EAF2EE; color: #3F6E66; border: 1px solid #C9DDD5;
    border-radius: 11px; padding: 4px 8px; font-size: 11px; text-align: center;
}
QPushButton#BalanceChip:hover { background: #DDEBE5; border-color: #86AEA4; }
QWidget#VideoSurface { background: #0b0f14; border-radius: 8px; }
QListWidget { background: #FFFDF8; border: 1px solid #E7DFD0; border-radius: 8px; color: #46544F; }
QListWidget::item { padding: 5px 8px; border-radius: 5px; }
QListWidget::item:hover { background: #F0EADB; }
QListWidget::item:selected { background: #DCE9E3; color: #2F5D55; }
QMenu { background: #FFFDF8; border: 1px solid #D9CFBC; padding: 4px; }
QMenu::item { padding: 5px 18px; border-radius: 5px; color: #46544F; }
QMenu::item:selected { background: #DCE9E3; color: #2F5D55; }
QLabel { background: transparent; border: 0; }
"""
