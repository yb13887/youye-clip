"""内嵌 VLC 播放器（ctypes 调 libvlc，渲染到 QWidget 的 HWND）。"""
from __future__ import annotations

import ctypes
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


class VlcPlayer(QWidget):
    position_changed = Signal(float, float)   # (当前秒, 总秒)
    finished = Signal()

    def __init__(self, vlc_dir: str, parent=None, vout: str = ""):
        super().__init__(parent)
        self.setMinimumHeight(240)
        self.setObjectName("VideoSurface")
        self.setStyleSheet("background:#0b0f14;")
        self.setAutoFillBackground(True)
        from PySide6.QtGui import QColor, QPalette
        pal = self.palette()
        pal.setColor(QPalette.Window, QColor("#0b0f14"))
        self.setPalette(pal)
        self._lib = None
        self._instance = None
        self._player = None
        self._media = None
        self._duration = 0.0
        self._want_play = False
        self._hint = QLabel("未加载视频", self)
        self._hint.setStyleSheet("color:#5b6674; background:#000; font-size:12px;")
        self._hint.setGeometry(0, 0, 10, 10)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._hint)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)

        self._vout = (vout or "").strip()
        self._init_lib(vlc_dir)

    # ---------- 初始化 ----------
    def _init_lib(self, vlc_dir: str) -> None:
        if not vlc_dir:
            self._hint.setText("未配置 VLC 目录：在「设置」里指向含 libvlc.dll 的文件夹")
            return
        dll = Path(vlc_dir) / "libvlc.dll"
        if not dll.is_file():
            self._hint.setText(f"找不到 libvlc.dll：{dll}")
            return
        try:
            import os
            os.environ.setdefault("VLC_PLUGIN_PATH", str(Path(vlc_dir) / "plugins"))
            ctypes.windll.kernel32.SetDllDirectoryW(str(vlc_dir))
            lib = ctypes.CDLL(str(dll))
            lib.libvlc_new.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)]
            lib.libvlc_new.restype = ctypes.c_void_p
            lib.libvlc_release.argtypes = [ctypes.c_void_p]
            lib.libvlc_media_add_option.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.libvlc_media_new_path.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            lib.libvlc_media_new_path.restype = ctypes.c_void_p
            lib.libvlc_media_player_new_from_media.argtypes = [ctypes.c_void_p]
            lib.libvlc_media_player_new_from_media.restype = ctypes.c_void_p
            lib.libvlc_media_player_set_hwnd.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            lib.libvlc_media_player_play.argtypes = [ctypes.c_void_p]
            lib.libvlc_media_player_pause.argtypes = [ctypes.c_void_p]
            lib.libvlc_media_player_stop.argtypes = [ctypes.c_void_p]
            lib.libvlc_media_player_set_time.argtypes = [ctypes.c_void_p, ctypes.c_longlong]
            lib.libvlc_media_player_get_time.argtypes = [ctypes.c_void_p]
            lib.libvlc_media_player_get_time.restype = ctypes.c_longlong
            lib.libvlc_media_player_get_length.argtypes = [ctypes.c_void_p]
            lib.libvlc_media_player_get_length.restype = ctypes.c_longlong
            lib.libvlc_media_release.argtypes = [ctypes.c_void_p]
            self._lib = lib
            args = [b"--no-video-title-show", b"--quiet", b"--avcodec-hw=none"]
            if self._vout:
                args.append(f"--vout={self._vout}".encode())
            arr = (ctypes.c_char_p * len(args))(*args)
            self._instance = lib.libvlc_new(len(args), arr)
        except OSError as exc:
            self._hint.setText(f"VLC 加载失败：{exc}")

    @property
    def available(self) -> bool:
        return self._lib is not None and self._instance is not None

    # ---------- 播放控制 ----------
    def load(self, path: str) -> bool:
        if not self.available:
            return False
        self._stop()
        media = self._lib.libvlc_media_new_path(self._instance, str(path).encode("utf-8"))
        if not media:
            return False
        # 不要自动加载同名字幕文件，避免和外挂字幕重复显示
        self._lib.libvlc_media_add_option(media, b":no-sub-autodetect-file")
        player = self._lib.libvlc_media_player_new_from_media(media)
        self._lib.libvlc_media_release(media)
        if not player:
            return False
        self._lib.libvlc_media_player_set_hwnd(player, ctypes.c_void_p(int(self.winId())))
        self._player = player
        self._hint.hide()
        return True

    def play(self) -> None:
        if not self._player:
            return
        self._want_play = True
        # 窗口不可见或还没有尺寸时不启动，避免在隐藏窗口上创建 D3D 表面导致驱动崩溃
        if not self.isVisible() or self.width() < 32 or self.height() < 32:
            return
        self._start_pending()

    def _start_pending(self) -> None:
        if not self._player or not self._want_play:
            return
        if not self.isVisible() or self.width() < 32 or self.height() < 32:
            return
        self._want_play = False
        self._lib.libvlc_media_player_play(self._player)
        self._timer.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._want_play:
            QTimer.singleShot(250, self._start_pending)

    def pause(self) -> None:
        self._want_play = False
        if self._player:
            self._lib.libvlc_media_player_pause(self._player)

    def stop(self) -> None:
        self._want_play = False
        self._stop()
        self._hint.show()

    def _stop(self) -> None:
        self._timer.stop()
        if self._player:
            self._lib.libvlc_media_player_stop(self._player)
            self._player = None
        self._duration = 0.0
        self._want_play = False

    def seek(self, sec: float) -> None:
        if self._player:
            self._lib.libvlc_media_player_set_time(self._player, int(max(0, sec) * 1000))

    def position(self) -> float:
        if not self._player:
            return 0.0
        return max(0.0, self._lib.libvlc_media_player_get_time(self._player) / 1000.0)

    def duration(self) -> float:
        if not self._player:
            return 0.0
        if self._duration <= 0:
            self._duration = max(0.0, self._lib.libvlc_media_player_get_length(self._player) / 1000.0)
        return self._duration

    def _tick(self) -> None:
        pos = self.position()
        dur = self.duration()
        self.position_changed.emit(pos, dur)
        if dur > 0 and pos >= dur - 0.3:
            self._timer.stop()
            self.finished.emit()
