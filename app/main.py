"""live-clip 桌面版入口。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QApplication, QDockWidget, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout,
    QWidget,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine import Engine  # noqa: E402
from app.store import Config
from app.version import APP_VERSION, UpdateInfo, check as check_update  # noqa: E402
from app.theme import QSS  # noqa: E402
from app.ui.pages import (  # noqa: E402
    CandidatesPage, ClipsPage, HotwordsPage, ProfilePage, PublishPage, ReviewPage,
    SettingsPage, TaskPage,
)
from app.ui.widgets import Badge, LogView  # noqa: E402


class BalanceJob(QThread):
    done = Signal(str)

    def __init__(self, key: str, parent=None):
        super().__init__(parent)
        self._key = key

    def run(self) -> None:  # noqa: D401
        if not self._key:
            self.done.emit("余额 未配置")
            return
        try:
            import httpx
            r = httpx.get("https://api.deepseek.com/user/balance",
                          headers={"Authorization": f"Bearer {self._key}"}, timeout=15)
            if r.status_code != 200:
                self.done.emit(f"余额 查询失败 {r.status_code}")
                return
            data = r.json()
            info = (data.get("balance_infos") or [{}])[0]
            total = info.get("total_balance", "?")
            available = data.get("is_available")
            text = f"余额 ¥{total}"
            if not available:
                text += "（不可用）"
            self.done.emit(text)
        except Exception:  # noqa: BLE001
            self.done.emit("余额 查询失败")


class Job(QThread):
    log = Signal(str)
    progress = Signal(str)
    ok = Signal(object)
    fail = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self) -> None:  # noqa: D401
        try:
            result = self.fn(self.log.emit, self.progress.emit)
            self.ok.emit(result)
        except Exception as exc:  # noqa: BLE001
            self.fail.emit(f"{type(exc).__name__}: {exc}")


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"live-clip · 直播切片工作台 v{APP_VERSION}")
        _icon = Path(__file__).resolve().parents[1] / "assets" / "app-icon-v2.ico"
        if _icon.is_file():
            self.setWindowIcon(QIcon(str(_icon)))
        self.resize(1280, 820)
        self.setMinimumSize(900, 540)
        self.PAGE_PUBLISH = 4
        self.cfg = Config()
        self.engine = Engine(self.cfg.get("ffmpeg_dir"), self.cfg.get("model_dir"))
        self.project: dict | None = None
        self._job: Job | None = None

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 侧栏
        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(190)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(14, 18, 14, 14)
        title = QLabel("live-clip")
        title.setObjectName("Brand")
        sub = QLabel("直播切片工作台")
        sub.setObjectName("BrandSub")
        sl.addWidget(title)
        sl.addWidget(sub)
        sl.addSpacing(16)

        self.nav = QListWidget()
        self.nav.setObjectName("Nav")
        for name in ("任务", "候选", "审核", "成片", "发布", "画像", "热词", "设置"):
            QListWidgetItem(name, self.nav)
        self.nav.setCurrentRow(0)
        self.nav.currentRowChanged.connect(self._on_nav)
        sl.addWidget(self.nav, 1)

        self.balance_btn = QPushButton("余额 —")
        self.balance_btn.setObjectName("BalanceChip")
        self.balance_btn.setCursor(Qt.PointingHandCursor)
        self.balance_btn.setToolTip("点击查询 DeepSeek 余额")
        self.balance_btn.clicked.connect(self.check_balance)
        sl.addWidget(self.balance_btn)

        self.update_btn = QPushButton(f"版本 v{APP_VERSION}")
        self.update_btn.setObjectName("BalanceChip")
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.setToolTip("启动时会自动检查更新；点击可立即检查")
        self.update_btn.clicked.connect(self._update_clicked)
        sl.addWidget(self.update_btn)
        self._update_job = None
        self._update_info: UpdateInfo | None = None
        self._balance_job = None

        self.health = Badge("检查环境…", "idle")
        sl.addWidget(self.health)
        root.addWidget(side)

        # 页面
        self.stack = QStackedWidget()
        self.pages = [
            TaskPage(self), CandidatesPage(self), ReviewPage(self), ClipsPage(self),
            PublishPage(self), ProfilePage(self), HotwordsPage(self), SettingsPage(self),
        ]
        for p in self.pages:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            area.setWidget(p)
            self.stack.addWidget(area)
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        # 日志 dock
        self.log_view = LogView()
        dock = QDockWidget("日志", self)
        dock.setObjectName("LogDock")
        dock.setWidget(self.log_view)
        dock.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable)
        self.addDockWidget(Qt.BottomDockWidgetArea, dock)
        self.resizeDocks([dock], [170], Qt.Vertical)

        self.log(f"配置：{self.cfg.path}")
        self.refresh_health()
        QTimer.singleShot(1500, self.check_balance)
        QTimer.singleShot(2200, lambda: self.check_update(silent=True))
        QTimer.singleShot(300, self.open_last_project)

    # ---------- 基础 ----------
    def log(self, text: str) -> None:
        self.log_view.add(text)

    def status(self, text: str, kind: str = "idle") -> None:
        self.health.setText(text)
        self.health.set_kind(kind)

    def refresh_health(self) -> None:
        info = self.engine.doctor()
        parts = []
        parts.append("FFmpeg ✓" if info["ffmpeg"] else "FFmpeg ✗")
        parts.append("模型 ✓" if info["model"] else "模型 ✗")
        parts.append(f"CUDA {info['cuda']}")
        ok = info["ffmpeg"] and info["model"]
        self.status(" · ".join(parts), "ok" if ok else "bad")

    def _on_nav(self, row: int) -> None:
        if 0 <= row < self.stack.count():
            self.stack.setCurrentIndex(row)
            page = self.pages[row]
            if hasattr(page, "on_show"):
                page.on_show()

    def goto(self, index: int) -> None:
        self.nav.setCurrentRow(index)

    def set_project(self, project: dict | None) -> None:
        self.project = project
        # 任何来源（分析完成 / 打开工程 / 手动）都记住这份工程，供「打开上次工程」
        try:
            if project and project.get("out"):
                pj = Path(str(project["out"])) / "project.json"
                if pj.is_file() and str(pj) != str(self.cfg.get("last_project") or ""):
                    self.cfg.set("last_project", str(pj))
                    self.cfg.save()
        except Exception:  # noqa: BLE001
            pass
        for page in self.pages:
            if hasattr(page, "on_project"):
                page.on_project(project)

    def sync_views(self) -> None:
        """候选变化后刷新审核/成片/发布三个页面。"""
        if not self.project:
            return
        for page in self.pages[2:]:
            if hasattr(page, "on_project"):
                page.on_project(self.project)

    def open_last_project(self) -> None:
        if not bool(self.cfg.get("open_last_on_start")):
            return
        path = str(self.cfg.get("last_project") or "")
        if not path or not Path(path).is_file():
            return
        try:
            project = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001
            return
        self.set_project(project)
        self.log(f"已自动打开上次工程：{Path(path).parent.name}")

    def check_update(self, silent: bool = False) -> None:
        if self._update_job is not None and self._update_job.isRunning():
            return
        if not silent:
            self.update_btn.setText(f"版本 v{APP_VERSION} 检查中…")

        class _Job(QThread):
            done = Signal(object)

            def run(self):  # noqa: D401
                try:
                    self.done.emit(check_update(APP_VERSION))
                except Exception as exc:  # noqa: BLE001
                    self.done.emit(UpdateInfo(APP_VERSION, "", False, "", str(exc)))

        job = _Job(self)
        self._update_job = job
        job.done.connect(self._update_done)
        job.start()

    def _update_done(self, info: UpdateInfo) -> None:
        self._update_job = None
        self._update_info = info
        if info.has_new:
            self.update_btn.setText(f"⬆ 新版本 v{info.latest}")
            self.update_btn.setToolTip(
                f"发现新版本 v{info.latest}（当前 v{info.current}），点击打开下载页")
            self.log(f"发现新版本 v{info.latest}（当前 v{info.current}）：{info.url}")
        else:
            self.update_btn.setText(f"版本 v{APP_VERSION}")
            self.update_btn.setToolTip(
                "已是最新版本；点击可再次检查" if info.latest
                else f"检查更新失败：{info.error}（点击重试）")

    def _update_clicked(self) -> None:
        info = self._update_info
        if info and info.has_new:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl(info.url))
            return
        self.check_update(silent=False)

    def check_balance(self) -> None:
        if self._balance_job is not None and self._balance_job.isRunning():
            return
        self.balance_btn.setText("余额 查询中…")
        job = BalanceJob(str(self.cfg.api_key or ""), self)
        self._balance_job = job
        job.done.connect(self._balance_done)
        job.start()

    def _balance_done(self, text: str) -> None:
        self.balance_btn.setText(text)
        self.balance_btn.setToolTip(f"{text}（点击刷新）")
        self._balance_job = None

    def run_job(self, fn, on_ok=None, on_fail=None, label: str = "") -> None:
        if self._job is not None and self._job.isRunning():
            QMessageBox.information(self, "任务进行中", "上一个任务还没结束，请稍等。")
            return
        job = Job(fn, self)
        self._job = job
        if label:
            self.status(label, "busy")

        job.log.connect(self.log)
        job.progress.connect(lambda t: self.status(t, "busy"))
        job.ok.connect(lambda result: self._job_done(job, result, on_ok))
        job.fail.connect(lambda msg: self._job_failed(job, msg, on_fail))
        job.start()

    def _job_done(self, job: Job, result, on_ok) -> None:
        self.refresh_health()
        if on_ok:
            on_ok(result)
        job.deleteLater()
        self._job = None

    def _job_failed(self, job: Job, msg: str, on_fail) -> None:
        self.refresh_health()
        self.log(f"[错误] {msg}")
        if on_fail:
            on_fail(msg)
        else:
            QMessageBox.warning(self, "任务失败", msg)
        job.deleteLater()
        self._job = None


def main() -> int:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "LiveClip.Desktop.App")
        except Exception:  # noqa: BLE001
            pass
    app = QApplication(sys.argv)
    icon = Path(__file__).resolve().parents[1] / "assets" / "app-icon-v2.ico"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    app.setApplicationName("live-clip")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(QSS)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
