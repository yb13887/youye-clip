"""离屏截图：python tools/shot.py [页序] [输出.png] [project.json]"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.main import MainWindow  # noqa: E402
from app.theme import QSS  # noqa: E402


def main() -> None:
    page = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    out = sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "docs" / "shot.png")
    project_path = sys.argv[3] if len(sys.argv) > 3 else ""

    app = QApplication([])
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(QSS)
    win = MainWindow()
    height = int(sys.argv[4]) if len(sys.argv) > 4 else 820
    win.resize(1280, height)
    win.show()
    app.processEvents()

    if project_path and Path(project_path).is_file():
        win.set_project(json.loads(Path(project_path).read_text(encoding="utf-8-sig")))
    win.goto(page)
    app.processEvents()
    win.grab().save(out)
    print(out)


if __name__ == "__main__":
    main()
