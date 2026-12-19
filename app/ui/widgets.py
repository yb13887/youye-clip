"""共用小控件：日志视图、可排序表格、可勾选表格、状态标签。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QLayout, QLineEdit,
    QPlainTextEdit, QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem, QWidget,
)


class LogView(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(3000)
        self.setFont(QFont("Consolas", 9))

    def add(self, text: str) -> None:
        self.appendPlainText(text.rstrip())
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())


class Badge(QLabel):
    def __init__(self, text: str = "", kind: str = "idle", parent=None):
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignCenter)
        self.set_kind(kind)

    def set_kind(self, kind: str) -> None:
        colors = {
            "ok": ("#dcfce7", "#166534"),
            "bad": ("#fee2e2", "#991b1b"),
            "idle": ("#e5e7eb", "#4b5563"),
            "busy": ("#fef3c7", "#92400e"),
        }
        bg, fg = colors.get(kind, colors["idle"])
        self.setStyleSheet(
            f"QLabel {{ background:{bg}; color:{fg}; border-radius:9px; padding:2px 10px;"
            f" font-size:11px; }}"
        )


class DataTable(QTableWidget):
    """只读数据表。"""

    def __init__(self, headers: list[str], parent=None):
        super().__init__(0, len(headers), parent)
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.horizontalHeader().setStretchLastSection(True)

    def set_rows(self, rows: list[list]) -> None:
        self.setRowCount(0)
        self.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                item = QTableWidgetItem("" if val is None else str(val))
                if c == 0:
                    item.setData(Qt.UserRole, row[0] if row else None)
                self.setItem(r, c, item)


class CheckTable(QTableWidget):
    """第一列是复选框的候选表。"""

    def __init__(self, headers: list[str], parent=None):
        super().__init__(0, len(headers), parent)
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAlternatingRowColors(True)
        self.horizontalHeader().setStretchLastSection(True)
        self._checks: list[QCheckBox] = []

    def clear_rows(self) -> None:
        self.setRowCount(0)
        self._checks = []

    def add_row(self, values: list[str], checked: bool = False, editable: dict[int, str] | None = None) -> QCheckBox:
        r = self.rowCount()
        self.insertRow(r)
        box = QCheckBox()
        box.setChecked(checked)
        wrap = QWidget()
        lay = QHBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignCenter)
        lay.addWidget(box)
        self.setCellWidget(r, 0, wrap)
        for c, val in enumerate(values, start=1):
            item = QTableWidgetItem(str(val))
            if editable and c in editable:
                item.setFlags(item.flags() | Qt.ItemIsEditable)
            else:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            if c == 1:
                item.setTextAlignment(Qt.AlignCenter)
            self.setItem(r, c, item)
        self._checks.append(box)
        return box

    def checked_rows(self) -> list[int]:
        return [i for i, box in enumerate(self._checks) if box.isChecked()]

    def set_all(self, value: bool) -> None:
        for box in self._checks:
            box.setChecked(value)


def muted(text: str, size: int = 11) -> QLabel:
    lab = QLabel(text)
    lab.setStyleSheet(f"color:#9A917F; font-size:{size}px;")
    return lab


class ColorButton(QPushButton):
    """点一下弹取色器，显示当前色块和十六进制值。"""

    colorChanged = Signal(str)

    def __init__(self, color: str = "#000000", parent=None):
        super().__init__(parent)
        self._color = color if color.startswith("#") else "#000000"
        self.clicked.connect(self._pick)
        self._refresh()

    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        self._color = color if color.startswith("#") else "#000000"
        self._refresh()
        self.colorChanged.emit(self._color)

    def _pick(self) -> None:
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog
        c = QColorDialog.getColor(QColor(self._color), self, "选择颜色")
        if c.isValid():
            self.set_color(c.name())

    def _refresh(self) -> None:
        from PySide6.QtGui import QColor
        q = QColor(self._color)
        # 深色底配白字，浅色底配黑字
        lum = 0.299 * q.red() + 0.587 * q.green() + 0.114 * q.blue()
        fg = "#111111" if lum > 140 else "#ffffff"
        self.setText(f"  {self._color.upper()}  ")
        self.setStyleSheet(
            f"QPushButton {{ background:{self._color}; color:{fg}; border:1px solid #2a333f;"
            f" border-radius:6px; padding:4px 10px; font-size:12px; }}"
        )


def dim_color() -> QColor:
    return QColor("#9A917F")


class SubtitlePreview(QWidget):
    """16:9 预览：用一张底图 + 按 ASS 几何画白字/描边/阴影。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(200)
        self._family = "Source Han Sans SC"
        self._size = 68
        self._margin_v = 160
        self._outline = 4
        self._outline_color = "#000000"
        self._shadow = 1
        self._shadow_color = "#000000"
        self._text_color = "#FFFFFF"
        self._text = "这里是爱喝奶茶穿的也像奶茶的口口口口口"
        self._bg = QPixmap(str(Path(__file__).resolve().parents[2] / "assets" / "preview-bg.jpg"))
        self._resizing = False

    # ---------- 数据 ----------
    def set_style(self, family=None, size=None, margin_v=None, outline=None, outline_color=None,
                  shadow=None, shadow_color=None, text_color=None) -> None:
        if family:
            self._family = family
        if size is not None:
            self._size = size
        if margin_v is not None:
            self._margin_v = margin_v
        if outline is not None:
            self._outline = outline
        if outline_color:
            self._outline_color = outline_color
        if shadow is not None:
            self._shadow = shadow
        if shadow_color:
            self._shadow_color = shadow_color
        if text_color:
            self._text_color = text_color
        self.update()

    # ---------- 16:9 ----------
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._resizing:
            return
        target = int(self.width() * 9 / 16)
        if target > 0 and abs(self.height() - target) > 1:
            self._resizing = True
            self.setFixedHeight(target)
            self._resizing = False

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QFont, QPixmap, QPainter, QPainterPath, QPen

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        if not self._bg.isNull():
            p.drawPixmap(self.rect(), self._bg)
        else:
            p.fillRect(self.rect(), QColor("#ffffff"))

        scale = w / 1920.0
        font = QFont(self._family)
        font.setPixelSize(max(10, int(self._size * scale)))
        path = QPainterPath()
        path.addText(0, 0, font, self._text)
        b = path.boundingRect()
        x = (w - b.width()) / 2 - b.left()
        y = h - self._margin_v * scale - b.bottom()
        p.translate(x, y)

        if self._shadow > 0:
            p.save()
            off = max(1.0, self._shadow * scale)
            p.translate(off, off)
            p.fillPath(path, QColor(self._shadow_color))
            p.restore()

        if self._outline > 0:
            pen = QPen(QColor(self._outline_color))
            pen.setWidthF(max(1.0, self._outline * scale * 2))
            pen.setJoinStyle(Qt.RoundJoin)
            p.strokePath(path, pen)

        p.fillPath(path, QColor(self._text_color))
        p.end()

class _FlowLayout(QLayout):
    """自动换行的横向布局。"""

    def __init__(self, parent=None, spacing: int = 6):
        super().__init__(parent)
        self._items: list = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientations(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _do_layout(self, rect, test_only: bool) -> int:
        x, y = rect.x(), rect.y()
        line_h = 0
        width = rect.width()
        for item in self._items:
            hint = item.sizeHint()
            if x + hint.width() > rect.x() + width and line_h > 0:
                x = rect.x()
                y += line_h + self._spacing
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


class _CloseButton(QWidget):
    """自绘 ×，避免字体缺字显示成方块。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.clicked.emit()

    def paintEvent(self, event) -> None:  # noqa: N802
        from PySide6.QtGui import QColor, QPainter, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#B45A5A" if self._hover else "#C9BFAE"))
        pen.setWidthF(1.6)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(4, 4, 12, 12)
        p.drawLine(12, 4, 4, 12)
        p.end()


class _Chip(QWidget):
    removed = Signal(str)

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.text = text
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 2, 4, 2)
        lay.setSpacing(4)
        label = QLabel(text)
        label.setStyleSheet(
            "QLabel { color:#3F6E66; background: transparent; border: 0; font-size:12px; }")
        label.setMinimumWidth(label.fontMetrics().horizontalAdvance(text) + 4)
        close = _CloseButton()
        close.clicked.connect(lambda: self.removed.emit(self.text))
        lay.addWidget(label)
        lay.addWidget(close)
        self.setObjectName("TagChip")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "#TagChip { background:#EAF2EE; border:1px solid #C9DDD5; border-radius:10px; }")


class _TagField(QWidget):
    """输入框本体：气泡和输入框在同一行，超出自动换行。"""

    changed = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tags: list[str] = []
        self._chips: list[_Chip] = []
        self._drag_from = -1
        self._drag_start = None
        self._flash_cb = None
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

        self.edit = QLineEdit(self)
        self.edit.setFrame(False)
        self.edit.setPlaceholderText("输入标签后按回车确认")
        self.edit.setStyleSheet(
            "QLineEdit { border:0; background:transparent; padding:2px 4px; font-size:12px; }")
        self.edit.returnPressed.connect(self._commit)
        self.edit.textChanged.connect(self._on_text)
        self.edit.installEventFilter(self)

    # ---------- 数据 ----------
    def tags(self) -> list[str]:
        return list(self._tags)

    def set_tags(self, tags) -> None:
        self._tags = []
        for t in tags:
            t = str(t).strip()
            if t and t not in self._tags and len(self._tags) < 10:
                self._tags.append(t)
        self._rebuild()
        self.changed.emit(self.tags())

    def add_tag(self, text: str) -> bool:
        text = str(text).strip()
        if not text:
            return False
        if text in self._tags:
            self._flash(f"「{text}」已经在列表里")
            return False
        if len(self._tags) >= 10:
            self._flash("最多 10 个标签")
            return False
        self._tags.append(text)
        self._rebuild()
        self.changed.emit(self.tags())
        return True

    def _flash(self, message: str) -> None:
        if self._flash_cb:
            self._flash_cb(message)

    # ---------- 输入 ----------
    def _on_text(self, text: str) -> None:
        if any(sep in text for sep in (",", "，", ";", "；")):
            self._commit()
        elif text.endswith(" ") and text.strip():
            self._commit()

    def _commit(self) -> None:
        text = self.edit.text().strip(" ,，;；")
        self.edit.clear()
        if not text:
            return
        for part in [x.strip() for x in text.replace("，", ",").replace("；", ";").split(",")]:
            part = part.strip(" ;")
            if not part:
                continue
            if part in self._tags:
                self._flash(f"「{part}」已经在列表里")
                continue
            if len(self._tags) >= 10:
                self._flash("最多 10 个标签")
                break
            self._tags.append(part)
        self._rebuild()
        self.changed.emit(self.tags())

    def eventFilter(self, obj, event):  # noqa: N802
        from PySide6.QtCore import QEvent
        if obj is self.edit and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Backspace and not self.edit.text() and self._tags:
                self._tags.pop()
                self._rebuild()
                self.changed.emit(self.tags())
                return True
        if isinstance(obj, _Chip):
            if event.type() == QEvent.MouseButtonPress:
                self._drag_from = self._index_of(obj)
                self._drag_start = event.globalPosition().toPoint()
                obj.setCursor(Qt.ClosedHandCursor)
            elif event.type() == QEvent.MouseMove and self._drag_from >= 0:
                if (event.globalPosition().toPoint() - self._drag_start).manhattanLength() > 10:
                    obj.setStyleSheet(
                        "#TagChip { background:#DDEBE5; border:1px dashed #86AEA4; border-radius:10px; }")
            elif event.type() == QEvent.MouseButtonRelease and self._drag_from >= 0:
                target = self._chip_index_at(event.globalPosition().toPoint())
                src = self._drag_from
                self._drag_from = -1
                if target >= 0 and target != src:
                    tag = self._tags.pop(src)
                    self._tags.insert(target, tag)
                self._rebuild()
                self.changed.emit(self.tags())
            return False
        return super().eventFilter(obj, event)

    def _remove(self, text: str) -> None:
        if text in self._tags:
            self._tags.remove(text)
            self._rebuild()
            self.changed.emit(self.tags())

    # ---------- 布局 ----------
    def _rebuild(self) -> None:
        for chip in self._chips:
            chip.deleteLater()
        self._chips = []
        for tag in self._tags:
            chip = _Chip(tag, self)
            chip.removed.connect(self._remove)
            chip.installEventFilter(self)
            chip.show()
            self._chips.append(chip)
        self._relayout()

    def _index_of(self, chip) -> int:
        return self._chips.index(chip) if chip in self._chips else -1

    def _chip_index_at(self, global_pos) -> int:
        pos = self.mapFromGlobal(global_pos)
        for i, chip in enumerate(self._chips):
            if chip.geometry().contains(pos):
                return i
        return -1

    def _relayout(self) -> None:
        pad, gap, chip_h = 6, 6, 24
        width = max(120, self.width())
        x, y = pad, pad
        for chip in self._chips:
            chip.adjustSize()
            w = max(46, chip.sizeHint().width())
            if x + w > width - pad and x > pad:
                x = pad
                y += chip_h + gap
            chip.setGeometry(x, y + 1, w, chip_h)
            x += w + gap
        edit_w = max(140, width - x - pad)
        if x + 120 > width - pad and x > pad:
            x = pad
            y += chip_h + gap
            edit_w = width - pad * 2
        self.edit.setGeometry(x, y, edit_w, chip_h + 2)
        self.setMinimumHeight(y + chip_h + pad + 2)
        self.updateGeometry()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def paintEvent(self, event) -> None:  # noqa: N802
        from PySide6.QtGui import QColor, QPainter, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        focused = self.edit.hasFocus()
        p.setPen(QPen(QColor("#86AEA4" if focused else "#DDD3C0"), 1.4))
        p.setBrush(QColor("#FFFDF8"))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)
        p.end()


class TagInput(QWidget):
    """标签输入：气泡和输入框同一行；回车确认、退格删除、拖动排序。"""

    changed = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QVBoxLayout
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)

        self.field = _TagField(self)
        self.field.changed.connect(self.changed.emit)
        lay.addWidget(self.field)

        self.hint = QLabel("")
        self.hint.setStyleSheet("QLabel { color:#dc2626; background:transparent; border:0; font-size:11px; }")
        self.hint.setVisible(False)
        lay.addWidget(self.hint)
        self.field._flash_cb = self._flash
        self._hint_timer = None

    def _flash(self, message: str) -> None:
        from PySide6.QtCore import QTimer
        self.hint.setText(message)
        self.hint.setVisible(True)
        if self._hint_timer is None:
            self._hint_timer = QTimer(self)
            self._hint_timer.setSingleShot(True)
            self._hint_timer.timeout.connect(lambda: self.hint.setVisible(False))
        self._hint_timer.start(2200)

    def tags(self) -> list[str]:
        return self.field.tags()

    def set_tags(self, tags) -> None:
        self.field.set_tags(tags)

    def add_tag(self, text: str) -> bool:
        return self.field.add_tag(text)

    def text(self) -> str:
        return ", ".join(self.field.tags())


FlowLayout = _FlowLayout


class PortraitPreview(QWidget):
    """竖屏预览：合成模式看 16:9 背景+左侧视频；非合成模式看 9:16 原片。"""

    REF_W = 608          # 1080p 下 9:16 视频宽度
    REF_H = 1080

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self._bg_path = ""
        self._blur = 12
        self._mode = "composite"
        self._bg = QPixmap()
        self._bg_key = None
        self._portrait = QPixmap()
        self._size = 56
        self._margin_v = 110
        self._max_chars = 12
        self._offset_x = 0
        self._align = "center"
        self._avoid = False
        self._outline = 4
        self._outline_color = "#000000"
        self._shadow = 2
        self._shadow_color = "#000000"
        self._text_color = "#FFFFFF"
        self._text = "这里是爱喝奶茶穿的也像奶茶的口口口口口"
        self._font_family = ""

    # ---------- 数据 ----------
    def set_style(self, **kw) -> None:
        old_mode = self._mode
        for key, value in kw.items():
            if value is not None:
                setattr(self, f"_{key}", value)
        if self._mode != old_mode:
            self._apply_mode()
        self.update()

    # ---------- 尺寸 ----------
    def _ratio(self) -> float:
        """高度 / 宽度。"""
        return 9 / 16 if self._mode == "composite" else 16 / 9

    def _apply_mode(self) -> None:
        if self._mode == "composite":
            self.setMaximumWidth(16777215)
            self.setMinimumWidth(320)
        else:
            self.setMaximumWidth(400)
            self.setMinimumWidth(240)
        self._fit_height()
        self.updateGeometry()

    def _fit_height(self) -> None:
        target = int(self.width() * self._ratio())
        if target > 0 and abs(self.height() - target) > 1:
            self.setFixedHeight(target)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_height()

    # ---------- 素材 ----------
    def _assets_dir(self) -> Path:
        return Path(__file__).resolve().parents[2] / "assets"

    def _background(self) -> QPixmap:
        path = self._bg_path or str(self._assets_dir() / "preview-bg.jpg")
        key = (path, self._blur)
        if key == self._bg_key and not self._bg.isNull():
            return self._bg
        self._bg_key = key
        if not Path(path).is_file():
            self._bg = QPixmap()
            return self._bg
        try:
            from PIL import Image, ImageFilter
            img = Image.open(path).convert("RGB")
            w, h = img.size
            ratio = 16 / 9
            if w / h > ratio:
                nw = int(h * ratio)
                img = img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
            else:
                nh = int(w / ratio)
                img = img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
            img = img.resize((960, 540), Image.LANCZOS)
            if self._blur > 0:
                img = img.filter(ImageFilter.GaussianBlur(self._blur * 0.6))
            tmp = self._assets_dir().parent / "runs" / "_portrait_preview.png"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            img.save(tmp)
            self._bg = QPixmap(str(tmp))
        except Exception:  # noqa: BLE001
            self._bg = QPixmap()
        return self._bg

    def _portrait_pixmap(self) -> QPixmap:
        if self._portrait.isNull():
            path = self._assets_dir() / "preview-portrait.jpg"
            if path.is_file():
                self._portrait = QPixmap(str(path))
        return self._portrait

    # ---------- 排版 ----------
    def _wrap(self, fm, text: str, chars: int) -> list[str]:
        lines: list[str] = []
        cur = ""
        punct = "，。！？、；：,.!?;:）)]】"
        for ch in text:
            if len(cur) >= chars and ch not in punct:
                lines.append(cur)
                cur = ""
            cur += ch
            if len(lines) >= 3:
                break
        if cur and len(lines) < 3:
            lines.append(cur)
        return lines

    def _subtitle_geometry(self) -> tuple[int, int, int]:
        """返回 (视频区宽度, 正文字号, 单行字数)，按 1080p 参考尺寸算，再换算到控件。"""
        usable = max(120, self.REF_W - 120)
        size = min(self._size, max(20, int(usable / 6)))
        chars = max(5, min(self._max_chars, int(usable / max(1, size))))
        return self.REF_W, size, chars

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        fg_w = int(h * 9 / 16)

        if self._mode == "composite":
            bg = self._background()
            if not bg.isNull():
                p.drawPixmap(self.rect(), bg)
            else:
                p.fillRect(self.rect(), QColor("#F8F3E8"))
            video = self.rect().adjusted(0, 0, -(w - fg_w), 0)
            p.fillRect(video, QColor(20, 26, 38, 200))
            p.setPen(QPen(QColor(255, 255, 255, 60), 1))
            p.drawRect(video.adjusted(0, 0, -1, -1))
            label = "竖屏视频区"
        else:
            p.fillRect(self.rect(), QColor("#0b0f14"))
            video = self.rect()
            pm = self._portrait_pixmap()
            if not pm.isNull():
                p.drawPixmap(video, pm)
            else:
                p.fillRect(video, QColor("#1b2230"))
            label = "竖屏原片（不合成背景）"

        small = QFont(str(self._style_family()))
        small.setPixelSize(max(9, int(h * 0.024)))
        p.setFont(small)
        fm_label = QFontMetrics(small)
        tw = fm_label.horizontalAdvance(label) + 10
        th = fm_label.height() + 4
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 14, 20, 130))
        p.drawRoundedRect(video.x() + 4, video.y() + 4, tw, th, 4, 4)
        p.setPen(QColor(220, 228, 240, 210))
        p.drawText(video.x() + 9, video.y() + 4 + fm_label.ascent() + 2, label)

        if self._mode == "composite":
            size_ref, chars = self._size, self._max_chars
        else:
            _, size_ref, chars = self._subtitle_geometry()
        scale = h / self.REF_H
        font = QFont(str(self._style_family()))
        font.setPixelSize(max(8, int(size_ref * scale)))
        fm = QFontMetrics(font)
        lines = self._wrap(fm, self._text, chars)
        line_h = int(fm.height() * 1.06)
        total = line_h * len(lines)
        base_x = video.x() + 60 * scale
        top = video.y() + video.height() - self._margin_v * scale - total

        shift = self._offset_x * scale
        widths = [fm.horizontalAdvance(ln) for ln in lines]
        block_w = max(widths) if widths else 0
        margin = 60 * scale
        left_edge = video.x() + (video.width() if (self._avoid and self._mode == "composite") else margin)
        right_edge = video.x() + video.width() - margin
        if self._align == "left":
            block_x = left_edge + shift
        elif self._align == "right":
            block_x = right_edge - shift - block_w
        else:
            block_x = (left_edge + right_edge) / 2 + shift - block_w / 2
        for i, line in enumerate(lines):
            lw = fm.horizontalAdvance(line)
            if self._align == "left":
                x = block_x
            elif self._align == "right":
                x = block_x + block_w - lw
            else:
                x = block_x + (block_w - lw) / 2
            path = QPainterPath()
            path.addText(x, top + fm.ascent() + i * line_h, font, line)
            if self._shadow > 0:
                p.save()
                off = max(1.0, self._shadow * scale * 2)
                p.translate(off, off)
                p.fillPath(path, QColor(self._shadow_color))
                p.restore()
            if self._outline > 0:
                pen = QPen(QColor(self._outline_color))
                pen.setWidthF(max(1.0, self._outline * scale * 2))
                pen.setJoinStyle(Qt.RoundJoin)
                p.strokePath(path, pen)
            p.fillPath(path, QColor(self._text_color))
        p.end()

    def _style_family(self) -> str:
        if self._font_family:
            return self._font_family
        try:
            from app.store import Config
            cfg = Config()
            self._font_family = str(cfg.get("portrait_font") or cfg.get("ass_font")
                                    or "Microsoft YaHei")
        except Exception:  # noqa: BLE001
            self._font_family = "Microsoft YaHei"
        return self._font_family


class WheelGuard(QObject):
    """装到控件上，吞掉滚轮事件，避免误触改值。"""

    def eventFilter(self, obj, event):  # noqa: N802
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.Wheel:
            return True
        return super().eventFilter(obj, event)
