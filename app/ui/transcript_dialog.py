"""台词编辑对话框：显示整段台词并可实时修改。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout,
)

from app.ui.widgets import muted


class TranscriptDialog(QDialog):
    def __init__(self, title: str, time_range: str, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("编辑台词")
        self.resize(720, 480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)

        head = QHBoxLayout()
        lab = QLabel(title)
        lab.setStyleSheet("font-size:14px; font-weight:600;")
        head.addWidget(lab)
        head.addStretch(1)
        head.addWidget(muted(time_range, 11))
        lay.addLayout(head)

        self.edit = QPlainTextEdit(text)
        self.edit.setPlaceholderText("这里可以改错别字、合并或拆分句子，保存后会用于生成字幕")
        lay.addWidget(self.edit, 1)

        self.count = muted("", 11)
        lay.addWidget(self.count)
        lay.addWidget(muted("改动过的词会被记录，同一个错词改正两次及以上会自动加入热词表", 11))
        self.edit.textChanged.connect(self._update_count)

        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText("保存")
        box.button(QDialogButtonBox.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

        self._original = text
        self._update_count()

    def _update_count(self) -> None:
        self.count.setText(f"{len(self.edit.toPlainText())} 字")

    def text(self) -> str:
        return self.edit.toPlainText().strip()
