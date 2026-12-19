"""GUI 级冒烟测试：扫描 → 选一个短片 → 分析 → 检查候选 → 截图。"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.main import MainWindow  # noqa: E402
from app.theme import QSS  # noqa: E402


def pump(app, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def wait_job(app, win, timeout=600) -> None:
    t0 = time.time()
    while win._job is not None and win._job.isRunning():
        app.processEvents()
        time.sleep(0.05)
        if time.time() - t0 > timeout:
            raise TimeoutError("job timeout")
    app.processEvents()
    pump(app, 0.3)


def main() -> None:
    app = QApplication([])
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(QSS)
    win = MainWindow()
    win.resize(1280, 820)
    win.show()

    task = win.pages[0]
    task.root_edit.setText(r"G:\录播")
    task.scan()
    wait_job(app, win)
    print("scanned", len(task.files))
    if not task.files:
        print("no files")
        return

    # 选一个 2-6 分钟的片段
    idx = min(range(len(task.files)),
              key=lambda i: abs(task.files[i].get("duration", 0) - 240))
    task.table.selectRow(idx)
    print("picked", task.files[idx]["name"], task.files[idx].get("duration"))
    task.mode_box.setCurrentIndex(0)   # 混合
    task.top_spin.setValue(8)
    task.analyze()
    wait_job(app, win, timeout=900)

    p = win.project
    print("project:", bool(p), "candidates:", len((p or {}).get("candidates") or []))
    if p:
        for c in p["candidates"][:3]:
            print(f"  {c['start']:.0f}-{c['end']:.0f} peak={c['peak']} {c.get('transcript','')[:40]}")
    win.goto(1)
    pump(app, 0.4)
    out = ROOT / "docs" / "page-candidates.png"
    win.grab().save(str(out))
    print("shot", out)


if __name__ == "__main__":
    main()
