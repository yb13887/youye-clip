"""浅色主题 QSS。"""

QSS = """
* { outline: none; }
QMainWindow, QWidget { background: #f4f6f9; color: #1f2933; }
QWidget#Sidebar { background: #ffffff; border-right: 1px solid #dfe4ea; }
QLabel#Brand { font-size: 17px; font-weight: 700; color: #111827; background: transparent; border: 0; }
QLabel#BrandSub { font-size: 11px; color: #6b7a8c; }

QListWidget#Nav { background: transparent; border: 0; font-size: 13px; }
QListWidget#Nav::item { padding: 9px 10px; border-radius: 7px; color: #4b5563; }
QListWidget#Nav::item:hover { background: #eef2f7; color: #111827; }
QListWidget#Nav::item:selected { background: #e3ecfd; color: #1d4ed8; font-weight: 600; }

QGroupBox {
    border: 1px solid #dfe4ea; border-radius: 8px; margin-top: 14px;
    padding: 10px 10px 6px 10px; background: #ffffff;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #6b7a8c; font-size: 11px; }

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {
    background: #ffffff; border: 1px solid #cfd6df; border-radius: 6px;
    padding: 5px 8px; color: #1f2933; selection-background-color: #2563eb; selection-color: #ffffff;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
    border-color: #2563eb;
}
QComboBox::drop-down { width: 20px; border-left: 1px solid #e3e8ef; background: #f7f9fc; }
QComboBox QAbstractItemView {
    background: #ffffff; border: 1px solid #cfd6df; selection-background-color: #e3ecfd;
    selection-color: #1d4ed8;
}

QSpinBox, QDoubleSpinBox { padding-right: 26px; min-height: 26px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 22px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 22px; }

QPushButton {
    background: #ffffff; border: 1px solid #cfd6df; border-radius: 6px;
    padding: 6px 14px; color: #1f2933; font-size: 12px;
}
QPushButton:hover:!disabled { border-color: #2563eb; color: #1d4ed8; }
QPushButton:pressed { background: #eef2f7; }
QPushButton:disabled { color: #a3adba; border-color: #e3e8ef; background: #f8fafc; }
QPushButton#Primary { background: #2563eb; border-color: #2563eb; color: #ffffff; font-weight: 600; }
QPushButton#Primary:hover:!disabled { background: #1d4ed8; color: #ffffff; }
QPushButton#Danger { color: #b91c1c; }

QTableWidget {
    background: #ffffff; alternate-background-color: #fafbfd;
    gridline-color: #eef1f5; border: 1px solid #dfe4ea; border-radius: 8px;
    selection-background-color: #e3ecfd; selection-color: #1f2933;
}
QHeaderView::section {
    background: #eef2f7; color: #4b5563; border: 0; border-bottom: 1px solid #dfe4ea;
    padding: 6px 8px; font-size: 11px;
}
QTableWidget::item { padding: 3px 6px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #c9d2dd; border-radius: 5px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #aab6c4; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; }
QScrollBar::handle:horizontal { background: #c9d2dd; border-radius: 5px; min-width: 24px; }

QDockWidget { color: #6b7a8c; font-size: 11px; }
QDockWidget::title { background: #eef2f7; padding: 4px 10px; border-top: 1px solid #dfe4ea; }
QPlainTextEdit { background: #ffffff; border: 1px solid #dfe4ea; border-radius: 0; color: #33404f; }

QSlider::groove:horizontal { height: 5px; background: #dbe2ea; border-radius: 3px; }
QSlider::handle:horizontal { background: #2563eb; width: 13px; margin: -5px 0; border-radius: 7px; }
QSlider::sub-page:horizontal { background: #2563eb; border-radius: 3px; }

QCheckBox { spacing: 6px; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #aab4c0; border-radius: 3px; background: #ffffff; }
QCheckBox::indicator:checked { background: #2563eb; border-color: #2563eb; }

QMessageBox { background: #ffffff; }
QToolTip { background: #1f2933; color: #ffffff; border: 0; padding: 4px 6px; }
QSplitter::handle { background: #dfe4ea; }
QScrollArea { border: 0; background: transparent; }
QPushButton#BalanceChip {
    background: #eef3ff; color: #1d4ed8; border: 1px solid #c7d7f5;
    border-radius: 11px; padding: 4px 8px; font-size: 11px; text-align: center;
}
QPushButton#BalanceChip:hover { background: #e0eaff; border-color: #2563eb; }
QWidget#VideoSurface { background: #0b0f14; border-radius: 8px; }
QLabel { background: transparent; border: 0; }
"""
