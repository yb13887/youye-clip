"""重新生成 docs/ 下的页面截图（莫奈主题）。"""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\dsh-install\liveclip-desktop")
sys.path.insert(0, str(ROOT))
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import engine as eng  # noqa: E402
from app.main import MainWindow  # noqa: E402
from app.store import Config  # noqa: E402
from app.theme import QSS  # noqa: E402
from PIL import Image  # noqa: E402

cfg = Config()
engine = eng.Engine(cfg.get("ffmpeg_dir"), cfg.get("model_dir"))
DOCS = ROOT / "docs"
OUT_W, OUT_H = 1280, 860

app = QApplication([])
app.setStyle("Fusion")
app.setFont(QFont("Microsoft YaHei UI", 9))
app.setStyleSheet(QSS)
win = MainWindow()
win.resize(OUT_W, OUT_H)
win.show()
app.processEvents()

# 最新工程
projects = sorted(Path(r"G:\录播\clips-output").glob("*/project.json"),
                  key=lambda p: p.stat().st_mtime, reverse=True)
project = json.loads(projects[0].read_text(encoding="utf-8-sig")) if projects else None
if project:
    win.set_project(project)


def settle(n=8):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.05)


notify = False


def grab(page: int, name: str, with_video: bool = False, video: Path | None = None,
         seek: float = 2.0) -> None:
    win.goto(page)
    settle()
    if with_video:
        page_obj = win.pages[page]
        player = getattr(page_obj, "player", None)
        src = video
        if src is None or not src.is_file():
            for p in (ROOT.parent / "live-clip").glob("**/*.mp4"):
                src = p
                break
        if player is not None and src and src.is_file():
            try:
                player.load(str(src))
                player.play()
                time.sleep(0.8)
                settle(4)
            except Exception:  # noqa: BLE001
                pass
            shot = win.grab()
            shot.save(str(DOCS / name))
            # 把真实视频帧贴到播放器区域（离屏无法渲染 VLC）
            pos = player.mapTo(win, QPoint(0, 0))
            w, h = max(2, player.width()), max(2, player.height())
            frame = DOCS / "_frame.png"
            subprocess.run([str(engine.ffmpeg), "-y", "-v", "error", "-ss", str(seek),
                            "-i", str(src), "-frames:v", "1",
                            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                                   f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x0b0f14",
                            str(frame)], check=False)
            if frame.is_file():
                im = Image.open(DOCS / name).convert("RGB")
                fr = Image.open(frame).convert("RGB")
                im.paste(fr, (pos.x(), pos.y()))
                im.save(DOCS / name)
                frame.unlink(missing_ok=True)
            return
    win.grab().save(str(DOCS / name))


# 任务页：填几条扫描结果，看起来更真实
task = win.pages[0]
try:
    rec = Path(str(cfg.get("recording_root") or ""))
    files = sorted(rec.glob("*.flv"), key=lambda p: p.stat().st_mtime, reverse=True)[:6]
    files = [f for f in files if f.stat().st_size > 1024 * 1024]
    rows, infos = [], []
    for f in files:
        try:
            dur = engine.probe(f)
        except Exception:  # noqa: BLE001
            dur = 0
        rows.append([f.name, eng.fmt_ts(dur), "✓" if f.with_suffix(".xml").is_file() else "—",
                     f"{f.stat().st_size / 1048576:.0f} MB", str(rec)])
        infos.append({"name": f.name, "path": str(f), "duration": dur,
                      "danmaku": str(f.with_suffix(".xml")),
                      "size": f.stat().st_size, "folder": str(rec)})
    if rows:
        task.files = infos
        task.table.set_rows(rows)
        task.table.selectRow(0)
except Exception:  # noqa: BLE001
    pass
time.sleep(2.6)
for _ in range(6):
    app.processEvents(); time.sleep(0.05)
grab(0, "page-task.png")
grab(1, "page-candidates.png")

# 审核页：贴一帧源视频
src_video = Path(str(project.get("video"))) if project else None
shot_ok = False
if src_video and src_video.is_file():
    grab(2, "page-review.png", with_video=True, video=src_video, seek=5.0)
else:
    grab(2, "page-review.png")

# 成片页：贴一帧成片
clip = None
if project:
    for it in (json.loads((Path(project["out"]) / "clips" / "clips.json").read_text(encoding="utf-8-sig")).get("clips", [])
               if (Path(project["out"]) / "clips" / "clips.json").is_file() else []):
        p = Path(str(it.get("path") or ""))
        if p.is_file():
            clip = p
            break
grab(3, "page-clips.png", with_video=True, video=clip, seek=2.0)
grab(4, "page-publish.png")
grab(5, "page-profile.png")
grab(6, "page-hotwords.png")
grab(7, "page-settings.png")
print("MARK done")
