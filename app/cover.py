"""封面：截帧、裁 4:3、按字幕样式写标题（支持对齐与位置约束）。"""
from __future__ import annotations

import hashlib
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

COVER_SIZE = (1200, 900)          # 4:3
PAD = 0.04                        # 文字距离边缘的最小比例
TITLE_FONT_FILES = {
    "Source Han Sans SC": "SourceHanSansSC-Regular.otf",
    "Source Han Sans SC Heavy": "SourceHanSansSC-Heavy.otf",
}
SYSTEM_FALLBACKS = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
]


def font_path_for(family: str, font_dir: Path) -> Path:
    name = TITLE_FONT_FILES.get(family)
    if name:
        p = font_dir / name
        if p.is_file():
            return p
    for cand in SYSTEM_FALLBACKS:
        if Path(cand).is_file():
            return Path(cand)
    p = font_dir / "SourceHanSansSC-Regular.otf"
    if p.is_file():
        return p
    raise FileNotFoundError("找不到可用字体")


# ---------------------------------------------------------------- 取帧
def _cache_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "liveclip-frames"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _frame_key(video: Path, at: float) -> str:
    try:
        st = video.stat()
        stamp = f"{st.st_size}-{int(st.st_mtime)}"
    except OSError:
        stamp = "0"
    raw = f"{video}|{stamp}|{round(max(0.0, at), 2)}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:20]


def grab_frame(ffmpeg: Path, video: Path, out_png: Path, at: float = 0.5) -> Path:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(ffmpeg), "-y", "-v", "error", "-ss", f"{max(0.0, at):.2f}",
           "-i", str(video), "-frames:v", "1", "-vf", "scale=1920:-2", str(out_png)]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode != 0 or not out_png.is_file():
        cmd[cmd.index("-ss") + 1] = "0"
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not out_png.is_file():
        raise RuntimeError(f"截取帧失败：{p.stderr[-300:]}")
    return out_png


def cached_frame(ffmpeg: Path, video: Path, at: float) -> Path:
    """同一素材同一时间点只截一次，缓存到临时目录。"""
    out = _cache_dir() / f"{_frame_key(video, at)}.png"
    if out.is_file() and out.stat().st_size > 1024:
        return out
    return grab_frame(ffmpeg, video, out, at)


def crop_4_3(img: Image.Image) -> Image.Image:
    w, h = img.size
    target = 4 / 3
    if w / h > target:                 # 太宽，裁两侧
        new_w = int(h * target)
        left = (w - new_w) // 2
        img = img.crop((left, 0, left + new_w, h))
    else:                              # 太高，裁上下
        new_h = int(w / target)
        top = (h - new_h) // 2
        img = img.crop((0, top, w, top + new_h))
    return img.resize(COVER_SIZE, Image.LANCZOS)


# ---------------------------------------------------------------- 排版
def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if draw.textlength(cur + ch, font=font) <= max_width:
            cur += ch
        else:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and sum(len(x) for x in lines) < len(text):
        lines[-1] = lines[-1][:-1] + "…"
    return [ln for ln in lines if ln]


def clamp_pos(pos: tuple[float, float], block_w: float, block_h: float,
              width: float, height: float, pad: float = PAD) -> tuple[float, float]:
    """把文字块限制在画面内（保留 pad 边距）。"""
    half_w, half_h = block_w / 2, block_h / 2
    min_x = (half_w + pad * width) / width
    max_x = 1 - min_x
    min_y = (half_h + pad * height) / height
    max_y = 1 - min_y
    x = min(max(pos[0], min_x), max_x) if min_x <= max_x else 0.5
    y = min(max(pos[1], min_y), max_y) if min_y <= max_y else 0.5
    return x, y


def render_cover(ffmpeg: Path, clip: Path, title: str, out_path: Path,
                 font_dir: Path, style: dict, at: float = 0.5,
                 pos: tuple[float, float] = (0.5, 0.5), align: str = "center") -> Path:
    """style: font / font_size / text_color / outline_size / outline_color /
    shadow_size / shadow_color；align: left / center / right。"""
    tmp = cached_frame(ffmpeg, clip, at)
    img = crop_4_3(Image.open(tmp).convert("RGB"))
    draw = ImageDraw.Draw(img)

    W, H = img.size
    scale = H / 1080
    font_size = max(24, int(float(style.get("font_size", 68)) * scale))
    font = ImageFont.truetype(str(font_path_for(str(style.get("font", "")), font_dir)), font_size)

    pad_px = int(W * PAD)
    max_width = W - pad_px * 2
    lines = _wrap(draw, title.strip(), font, max_width, 3) or [title[:20]]

    line_h = int(font_size * 1.28)
    block_w = max(draw.textlength(ln, font=font) for ln in lines)
    block_h = line_h * len(lines)
    px, py = clamp_pos(pos, block_w, block_h, W, H)
    x0 = px * W
    y0 = py * H - block_h / 2

    outline = int(float(style.get("outline_size", 4)) * scale)
    shadow = max(1, int(float(style.get("shadow_size", 1)) * scale * 2))
    text_color = style.get("text_color", "#FFFFFF")
    outline_color = style.get("outline_color", "#000000")
    shadow_color = style.get("shadow_color", "#000000")

    for i, line in enumerate(lines):
        tw = draw.textlength(line, font=font)
        if align == "left":
            x = x0 - block_w / 2
        elif align == "right":
            x = x0 + block_w / 2 - tw
        else:
            x = x0 - tw / 2
        x = int(max(pad_px, min(x, W - pad_px - tw)))
        y = int(y0 + i * line_h)
        draw.text((x + shadow, y + shadow), line, font=font, fill=shadow_color,
                  stroke_width=outline, stroke_fill=shadow_color)
        draw.text((x, y), line, font=font, fill=text_color,
                  stroke_width=outline, stroke_fill=outline_color)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=92)
    return out_path
