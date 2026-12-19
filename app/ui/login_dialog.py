"""扫码登录对话框：程序内显示二维码并轮询。"""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from app.bili_login import BiliLogin, LoginError
from app.ui.widgets import muted


class LoginDialog(QDialog):
    def __init__(self, cookie_path: Path, parent=None, cfg=None):
        super().__init__(parent)
        self.setWindowTitle("扫码登录 B 站")
        self.setMinimumWidth(380)
        self.cookie_path = Path(cookie_path)
        self.cfg = cfg
        self.client = BiliLogin()
        self._done = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)

        self.qr = QLabel("正在获取二维码…")
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setFixedSize(280, 280)
        self.qr.setStyleSheet("QLabel { background:#ffffff; border:1px solid #E7DFD0; border-radius:8px; }")
        lay.addWidget(self.qr, 0, Qt.AlignHCenter)

        self.status = muted("请用哔哩哔哩客户端扫码", 12)
        self.status.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.status)

        row = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新二维码")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(self.btn_refresh)
        row.addWidget(self.btn_cancel)
        lay.addLayout(row)

        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self._poll)
        self.refresh()

    def refresh(self) -> None:
        self.timer.stop()
        self.qr.setText("正在获取二维码…")
        self.qr.setPixmap(QPixmap())
        try:
            url = self.client.generate()
        except Exception as exc:  # noqa: BLE001
            self.status.setText(f"获取失败：{exc}")
            return
        self._render(url)
        self.status.setText("请用哔哩哔哩客户端扫码")
        self.timer.start()

    def _render(self, url: str) -> None:
        try:
            import qrcode
            img = qrcode.make(url)
            tmp = Path(tempfile.gettempdir()) / "liveclip-login-qr.png"
            img.save(tmp)
            self.qr.setPixmap(QPixmap(str(tmp)).scaled(260, 260, Qt.KeepAspectRatio,
                                                       Qt.SmoothTransformation))
        except Exception as exc:  # noqa: BLE001
            self.qr.setText(f"二维码渲染失败：{exc}")

    def _poll(self) -> None:
        if self._done:
            return
        try:
            code, msg = self.client.poll()
        except Exception as exc:  # noqa: BLE001
            self.status.setText(f"轮询失败：{exc}")
            return

        if code == 0:
            self._done = True
            self.timer.stop()
            try:
                self.client.save(self.cookie_path)
            except LoginError as exc:
                self.status.setText(str(exc))
                return
            self.status.setText("登录成功，Cookie 已保存")
            if self.cfg is not None:
                try:
                    from app.accounts import register
                    jar = self.client.cookies()
                    import requests
                    nav = requests.get("https://api.bilibili.com/x/web-interface/nav",
                                       cookies=jar, timeout=15,
                                       headers={"User-Agent": "Mozilla/5.0"}).json()
                    uname = str(((nav.get("data") or {}).get("uname")) or "账号")
                    register(self.cfg, self.cookie_path, uname)
                    self.status.setText(f"登录成功：{uname}")
                except Exception:  # noqa: BLE001
                    pass
            QTimer.singleShot(600, self.accept)
            return

        self.status.setText(msg)
        if code == 86038:      # 过期自动刷新
            QTimer.singleShot(800, self.refresh)
