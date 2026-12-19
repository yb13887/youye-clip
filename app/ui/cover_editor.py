"""封面编辑器：选帧、编辑标题、对齐、拖动定位（4:3 画布，文字不出画）。"""
from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QFrame, QPlainTextEdit, QScrollArea, QSizePolicy, QSlider, QSpinBox,
    QVBoxLayout, QWidget,
)

from app.cover import COVER_SIZE, PAD, cached_frame, clamp_pos, crop_4_3, render_cover
from app.ui.widgets import ColorButton, muted

COVER_W, COVER_H = COVER_SIZE


class _FrameWorker(QThread):
    done = Signal(int, str)
    failed = Signal(int, str)

    def __init__(self, ffmpeg: Path, video: Path, at: float, token: int, parent=None):
        super().__init__(parent)
        self.ffmpeg, self.video, self.at, self.token = ffmpeg, video, at, token

    def run(self) -> None:  # noqa: D401
        try:
            path = cached_frame(self.ffmpeg, self.video, self.at)
            self.done.emit(self.token, str(path))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(self.token, str(exc))


class CoverCanvas(QWidget):
    """4:3 画布：图片等比铺满可用区域，标题只能落在图片内。"""

    posChanged = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._frame = QPixmap()
        self._title = "标题预览"
        self._pos = (0.5, 0.5)
        self._align = "center"
        self._style = {"font": "Source Han Sans SC", "font_size": 68, "text_color": "#FFFFFF",
                       "outline_size": 4, "outline_color": "#000000",
                       "shadow_size": 1, "shadow_color": "#000000"}
        self._drag = None

    # ---------- 数据 ----------
    def set_frame(self, pixmap: QPixmap) -> None:
        self._frame = pixmap
        self.update()

    def set_title(self, title: str) -> None:
        self._title = title or "标题预览"
        self._clamp()
        self.update()

    def title(self) -> str:
        return self._title

    def set_align(self, align: str) -> None:
        self._align = align or "center"
        self.update()

    def set_style(self, style: dict) -> None:
        self._style.update({k: v for k, v in style.items() if v is not None})
        self._clamp()
        self.update()

    def pos(self) -> tuple[float, float]:
        return self._pos

    def set_pos(self, x: float, y: float) -> None:
        self._pos = (x, y)
        self._clamp()
        self.update()
        self.posChanged.emit(*self._pos)

    # ---------- 几何 ----------
    def _frame_rect(self) -> QRectF:
        w, h = max(1, self.width()), max(1, self.height())
        if w * 3 / 4 <= h:
            fw, fh = float(w), w * 3 / 4
        else:
            fw, fh = h * 4 / 3, float(h)
        return QRectF((w - fw) / 2, (h - fh) / 2, fw, fh)

    def _font(self) -> QFont:
        rect = self._frame_rect()
        font = QFont(str(self._style["font"]))
        font.setPixelSize(max(10, int(float(self._style.get("font_size") or 68)
                                      * COVER_H / 1080 * rect.width() / COVER_W)))
        return font

    def _lines(self) -> tuple[list[str], float]:
        rect = self._frame_rect()
        font = self._font()
        fm = QFontMetrics(font)
        pad = int(rect.width() * PAD)
        max_w = max(10, rect.width() - pad * 2)
        lines: list[str] = []
        for para in self._title.split("\n"):
            if len(lines) >= 3:
                break
            cur = ""
            if not para:
                lines.append("")
                continue
            for ch in para:
                if fm.horizontalAdvance(cur + ch) <= max_w:
                    cur += ch
                else:
                    lines.append(cur)
                    cur = ch
                    if len(lines) >= 3:
                        break
            if cur and len(lines) < 3:
                lines.append(cur)
        if not lines:
            lines = [""]
        width = max((fm.horizontalAdvance(ln) for ln in lines), default=10)
        return lines, width

    def _block_size(self) -> tuple[float, float]:
        fm = QFontMetrics(self._font())
        lines, width = self._lines()
        return width, fm.height() * 1.1 * max(1, len(lines))

    def _block_rect(self) -> QRectF:
        rect = self._frame_rect()
        bw, bh = self._block_size()
        cx = rect.x() + self._pos[0] * rect.width()
        cy = rect.y() + self._pos[1] * rect.height()
        return QRectF(cx - bw / 2, cy - bh / 2, bw, bh)

    def _clamp(self) -> None:
        rect = self._frame_rect()
        bw, bh = self._block_size()
        x, y = clamp_pos(self._pos, bw, bh, rect.width(), rect.height())
        self._pos = (x, y)

    # ---------- 交互 ----------
    def mousePressEvent(self, e) -> None:
        if self._block_rect().contains(e.position()):
            rect = self._frame_rect()
            self._drag = e.position() - QPointF(rect.x() + self._pos[0] * rect.width(),
                                                rect.y() + self._pos[1] * rect.height())
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e) -> None:
        if self._drag is not None:
            rect = self._frame_rect()
            p = e.position() - self._drag
            self.set_pos((p.x() - rect.x()) / rect.width(),
                         (p.y() - rect.y()) / rect.height())
        else:
            self.setCursor(Qt.OpenHandCursor if self._block_rect().contains(e.position())
                           else Qt.ArrowCursor)

    def mouseReleaseEvent(self, e) -> None:
        self._drag = None

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._clamp()

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#0b0f14"))
        rect = self._frame_rect()
        if not self._frame.isNull():
            p.drawPixmap(rect, self._frame, QRectF(self._frame.rect()))

        font = self._font()
        lines, width = self._lines()
        fm = QFontMetrics(font)
        line_h = fm.height() * 1.1
        block_h = line_h * max(1, len(lines))
        left = rect.x() + self._pos[0] * rect.width() - width / 2
        top = rect.y() + self._pos[1] * rect.height() - block_h / 2
        scale = rect.width() / COVER_W
        outline = max(1.0, float(self._style.get("outline_size") or 0) * COVER_H / 1080 * 2 * scale)
        shadow = max(1.0, float(self._style.get("shadow_size") or 0) * COVER_H / 1080 * 2 * scale)

        for i, line in enumerate(lines):
            lw = fm.horizontalAdvance(line)
            if self._align == "left":
                x = left
            elif self._align == "right":
                x = left + width - lw
            else:
                x = left + (width - lw) / 2
            y = top + i * line_h + fm.ascent()

            path = QPainterPath()
            path.addText(x, y, font, line)
            if float(self._style.get("shadow_size") or 0) > 0:
                p.save()
                p.translate(shadow, shadow)
                p.fillPath(path, QColor(str(self._style["shadow_color"])))
                p.restore()
            if float(self._style.get("outline_size") or 0) > 0:
                pen = QPen(QColor(str(self._style["outline_color"])))
                pen.setWidthF(outline)
                pen.setJoinStyle(Qt.RoundJoin)
                p.strokePath(path, pen)
            p.fillPath(path, QColor(str(self._style["text_color"])))
        p.end()


class CoverEditor(QDialog):
    ALIGNS = [("居中", "center"), ("左对齐", "left"), ("右对齐", "right")]

    def __init__(self, ffmpeg: Path, clip: Path, title: str, out_path: Path,
                 font_dir: Path, style: dict, parent=None, preset: bool = False,
                 offset: float = 0.0, length: float | None = None,
                 pos: tuple[float, float] = (0.5, 0.5), at: float = 5.0):
        super().__init__(parent)
        self.setWindowTitle("封面预设" if preset else "编辑封面")
        self.setMinimumSize(600, 480)
        self.setSizeGripEnabled(True)
        self.resize(980, 900)
        self.ffmpeg = Path(ffmpeg)
        self.clip = Path(clip)
        self.out_path = Path(out_path)
        self.font_dir = Path(font_dir)
        self.style = dict(style)
        self.preset = preset
        self.result: dict | None = None
        self.offset = float(offset)
        self.duration = float(length) if length else self._probe_duration()
        self._token = 0
        self._worker = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        self.canvas = CoverCanvas()
        self.canvas.set_title(title)
        self.canvas.set_align(str(self.style.get("align") or "center"))
        self.canvas.set_style(self.style)
        self.canvas.set_pos(*pos)
        lay.addWidget(self.canvas, 1)
        lay.setStretch(0, 1)

        trow = QHBoxLayout()
        trow.addWidget(QLabel("标题"))
        self.title_edit = QPlainTextEdit()
        self.title_edit.setFixedHeight(58)
        self.title_edit.setPlainText(title)
        self.title_edit.setPlaceholderText("封面标题，可回车手动换行（最多 3 行）")
        self.title_edit.textChanged.connect(self._title_changed)
        trow.addWidget(self.title_edit, 1)
        lay.addLayout(trow)

        row = QHBoxLayout()
        row.addWidget(QLabel("选帧"))
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, max(1, int(self.duration * 10)))
        self.slider.blockSignals(True)
        self.slider.setValue(max(0, min(self.slider.maximum(), int(at * 10))))
        self.slider.blockSignals(False)
        self.slider.valueChanged.connect(self._schedule_frame)
        self.time_label = muted(f"{self.slider.value() / 10:.1f}s", 11)
        row.addWidget(self.slider, 1)
        row.addWidget(self.time_label)
        lay.addLayout(row)

        form = QGroupBox("样式（只影响这张封面）")
        fl = QFormLayout(form)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(24, 160)
        self.size_spin.setValue(int(self.style.get("font_size") or 68))
        self.size_spin.setSuffix(" px")
        self.size_spin.valueChanged.connect(self._sync)
        self.align_box = QComboBox()
        for label, value in self.ALIGNS:
            self.align_box.addItem(label, value)
        idx = self.align_box.findData(str(self.style.get("align") or "center"))
        self.align_box.setCurrentIndex(max(0, idx))
        self.align_box.currentIndexChanged.connect(self._sync_align)
        self.text_btn = ColorButton(str(self.style.get("text_color") or "#FFFFFF"))
        self.outline_spin = QSpinBox()
        self.outline_spin.setRange(0, 12)
        self.outline_spin.setValue(int(self.style.get("outline_size") or 0))
        self.outline_btn = ColorButton(str(self.style.get("outline_color") or "#000000"))
        self.shadow_spin = QSpinBox()
        self.shadow_spin.setRange(0, 12)
        self.shadow_spin.setValue(int(self.style.get("shadow_size") or 0))
        self.shadow_btn = ColorButton(str(self.style.get("shadow_color") or "#000000"))
        for w in (self.text_btn, self.outline_btn, self.shadow_btn):
            w.setMaximumWidth(200)
            w.colorChanged.connect(self._sync)
        for w in (self.outline_spin, self.shadow_spin):
            w.valueChanged.connect(self._sync)
        fl.addRow("字号", self.size_spin)
        fl.addRow("对齐", self.align_box)
        fl.addRow("文字颜色", self.text_btn)
        fl.addRow("描边粗细", self.outline_spin)
        fl.addRow("描边颜色", self.outline_btn)
        fl.addRow("阴影大小", self.shadow_spin)
        fl.addRow("阴影颜色", self.shadow_btn)
        lay.addWidget(form)

        lay.addWidget(muted("拖动标题可改位置（限制在画面内）；标题框里回车可手动换行。", 11))

        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText("保存预设" if preset else "生成封面")
        box.button(QDialogButtonBox.Cancel).setText("取消")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._load_frame)
        self._load_frame()

    def _probe_duration(self) -> float:
        probe = Path(str(self.ffmpeg).replace("ffmpeg.exe", "ffprobe.exe"))
        p = subprocess.run([str(probe), "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(self.clip)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            return float(p.stdout.strip().splitlines()[0])
        except (ValueError, IndexError):
            return 10.0

    def _title_changed(self) -> None:
        self.canvas.set_title(self.title_edit.toPlainText())

    def _schedule_frame(self, value: int) -> None:
        self.time_label.setText(f"{value / 10:.1f}s")
        self._timer.start()

    def _load_frame(self) -> None:
        self._token += 1
        token = self._token
        self._worker = _FrameWorker(self.ffmpeg, self.clip, self.offset + self.slider.value() / 10,
                                    token, self)
        self._worker.done.connect(self._frame_ready)
        self._worker.failed.connect(self._frame_failed)
        self._worker.start()

    def _frame_ready(self, token: int, path: str) -> None:
        if token != self._token:
            return
        try:
            img = crop_4_3(Image.open(path).convert("RGB"))
            tmp = Path(path).with_suffix(".crop.png")
            img.save(tmp)
            self.canvas.set_frame(QPixmap(str(tmp)))
            self.time_label.setText(f"{self.slider.value() / 10:.1f}s")
        except Exception as exc:  # noqa: BLE001
            self.time_label.setText(f"取帧失败：{exc}")

    def _frame_failed(self, token: int, message: str) -> None:
        if token == self._token:
            self.time_label.setText(f"取帧失败：{message}")

    def _sync(self, *_args) -> None:
        self.style.update({
            "font_size": self.size_spin.value(),
            "text_color": self.text_btn.color(),
            "outline_size": self.outline_spin.value(),
            "outline_color": self.outline_btn.color(),
            "shadow_size": self.shadow_spin.value(),
            "shadow_color": self.shadow_btn.color(),
        })
        self.canvas.set_style(self.style)

    def _sync_align(self, *_args) -> None:
        self.style["align"] = self.align_box.currentData()
        self.canvas.set_align(str(self.style["align"]))

    def _save(self) -> None:
        align = str(self.align_box.currentData())
        if self.preset:
            self.result = {
                "font": self.style.get("font"),
                "font_size": self.size_spin.value(),
                "text_color": self.text_btn.color(),
                "outline_size": self.outline_spin.value(),
                "outline_color": self.outline_btn.color(),
                "shadow_size": self.shadow_spin.value(),
                "shadow_color": self.shadow_btn.color(),
                "align": align,
                "pos_x": self.canvas.pos()[0],
                "pos_y": self.canvas.pos()[1],
                "at": self.slider.value() / 10,
            }
            self.accept()
            return
        try:
            render_cover(self.ffmpeg, self.clip, self.canvas.title(), self.out_path,
                         self.font_dir, self.style, at=self.offset + self.slider.value() / 10,
                         pos=self.canvas.pos(), align=align)
        except Exception as exc:  # noqa: BLE001
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "生成失败", str(exc))
            return
        self.accept()
