"""字体：加载内置字体、列出可选字体。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFontDatabase

FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
_FALLBACKS = ["Microsoft YaHei", "Microsoft YaHei UI", "SimHei", "SimSun", "KaiTi", "DengXian"]


def load_bundled() -> list[str]:
    """把 assets/fonts 下的字体注册到 Qt，返回字体族名。"""
    families: list[str] = []
    if not FONT_DIR.is_dir():
        return families
    for f in sorted(FONT_DIR.iterdir()):
        if f.suffix.lower() not in (".ttf", ".otf", ".ttc"):
            continue
        fid = QFontDatabase.addApplicationFont(str(f))
        if fid >= 0:
            for fam in QFontDatabase.applicationFontFamilies(fid):
                if fam not in families:
                    families.append(fam)
    return families


def all_choices() -> tuple[list[str], list[str]]:
    """返回 (内置字体, 全部可选字体)。"""
    bundled = load_bundled()
    system = QFontDatabase.families()
    ordered: list[str] = []
    for fam in bundled + _FALLBACKS + system:
        if fam and fam not in ordered:
            ordered.append(fam)
    return bundled, ordered
