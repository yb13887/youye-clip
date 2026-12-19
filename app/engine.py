"""媒体与选片引擎：FFmpeg、弹幕、ASR、候选检测、切片、字幕。"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

VIDEO_EXT = {".flv", ".mp4", ".mkv", ".ts", ".mov", ".m4v"}

DANMAKU_KEYWORDS = {
    "前方高能": 6, "高能": 5, "名场面": 6, "神了": 5, "绝了": 4, "破防": 5,
    "泪目": 5, "绷不住": 4, "笑死": 4, "好活": 4, "太强了": 4, "起鸡皮": 4,
    "awsl": 4, "牛逼": 4, "牛": 3, "草": 3, "哈哈哈": 4, "哈哈": 2, "笑": 1,
    "卧槽": 3, "救命": 2, "循环": 3, "截图": 2, "回放": 2, "上号": 2,
    "啊啊啊": 3, "天哪": 2, "离谱": 3, "逆天": 4, "典": 2, "泪": 1,
}

TEXT_KEYWORDS = {
    "卧槽": 6, "我靠": 5, "妈呀": 5, "我的天": 5, "天哪": 4, "救命": 4,
    "离谱": 5, "逆天": 5, "绝了": 5, "牛逼": 5, "太强了": 4, "好家伙": 4,
    "笑死": 5, "哈哈哈": 4, "绷不住": 4, "破防": 5, "泪目": 4, "我不行了": 5,
    "看好了": 4, "注意看": 4, "别眨眼": 4, "来了来了": 3, "开始了": 2,
    "我跟你讲": 3, "说实话": 2, "讲道理": 2, "竟然": 3, "居然": 3,
    "敢不敢": 3, "上号": 3, "兄弟们": 2, "家人们": 2, "你们说": 2,
}

REPEAT_RE = re.compile(r"(哈{2,}|6{3,}|啊{2,}|w{2,})", re.IGNORECASE)
MODE_WEIGHT = {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.3, 5: 1.5}
SSA_TIME = re.compile(r"(\d+):(\d+):(\d+)\.(\d+)")


class EngineError(RuntimeError):
    pass


@dataclass
class Danmaku:
    t: float
    text: str
    mode: int


def setup_dll_dirs() -> None:
    base = Path(sys.prefix) / "Lib" / "site-packages"
    for rel in ("nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_runtime/bin"):
        p = base / rel
        if p.is_dir():
            try:
                os.add_dll_directory(str(p))
            except OSError:
                pass
            os.environ["PATH"] = str(p) + os.pathsep + os.environ.get("PATH", "")


def hotword_words(rules: list[dict] | None) -> list[str]:
    return [str(r.get("word") or "").strip() for r in (rules or []) if str(r.get("word") or "").strip()]


def apply_hotword_rules(segments: list[dict], rules: list[dict] | None) -> list[dict]:
    """把常见误写替换成热词（确定性替换，不依赖模型偏好）。"""
    pairs: list[tuple[str, str]] = []
    for r in rules or []:
        word = str(r.get("word") or "").strip()
        if not word:
            continue
        for alias in r.get("aliases") or []:
            a = str(alias).strip()
            if a and a != word:
                pairs.append((a, word))
    if not pairs:
        return segments
    pairs.sort(key=lambda x: -len(x[0]))
    for s in segments:
        text = s.get("text") or ""
        before = text
        for alias, word in pairs:
            text = text.replace(alias, word)
        s["text"] = text
        words = s.get("words") or []
        if words:
            fixed = []
            for w in words:
                wt = str(w.get("word") or "")
                for alias, word in pairs:
                    wt = wt.replace(alias, word)
                fixed.append({**w, "word": wt})
            if "".join(x["word"] for x in fixed).strip() == text.strip():
                s["words"] = fixed
            else:
                # 词级文本和句子的最终文本对不上，就别用词级时间（否则字幕会回退成旧写法）
                s.pop("words", None)
    return segments


def fmt_ts(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def srt_ts(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


class Engine:
    def __init__(self, ffmpeg_dir: str, model_dir: str):
        self.ffmpeg_dir = Path(ffmpeg_dir)
        self.model_dir = Path(model_dir)
        self._model = None

    # ---------- 工具 ----------
    @property
    def ffmpeg(self) -> Path:
        return self.ffmpeg_dir / "ffmpeg.exe"

    @property
    def ffprobe(self) -> Path:
        return self.ffmpeg_dir / "ffprobe.exe"

    def doctor(self) -> dict:
        info = {
            "ffmpeg": self.ffmpeg.is_file(),
            "model": (self.model_dir / "model.bin").is_file(),
            "cuda": 0,
        }
        try:
            setup_dll_dirs()
            import ctranslate2
            info["cuda"] = ctranslate2.get_cuda_device_count()
        except Exception:  # noqa: BLE001
            pass
        return info

    def _run(self, cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def probe_dims(self, path: Path) -> tuple[int, int]:
        p = self._run([str(self.ffprobe), "-v", "error", "-select_streams", "v:0",
                       "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x",
                       str(path)], timeout=60)
        try:
            w, h = p.stdout.strip().splitlines()[0].split("x")[:2]
            return int(w), int(h)
        except (ValueError, IndexError):
            return 0, 0

    def probe(self, path: Path) -> float:
        p = self._run([str(self.ffprobe), "-v", "error", "-show_entries", "format=duration",
                       "-of", "default=nw=1:nk=1", str(path)], timeout=60)
        try:
            return float(p.stdout.strip().splitlines()[0])
        except (ValueError, IndexError):
            return 0.0

    def scan(self, folder: Path) -> list[dict]:
        out = []
        if not folder.is_dir():
            return out
        for f in sorted(folder.rglob("*")):
            if not f.is_file() or f.suffix.lower() not in VIDEO_EXT:
                continue
            dm = f.with_suffix(".xml")
            out.append({
                "path": str(f), "name": f.name, "size": f.stat().st_size,
                "mtime": f.stat().st_mtime,
                "danmaku": str(dm) if dm.is_file() else "",
                "folder": str(f.parent),
            })
        return out

    def extract_audio(self, video: Path, wav: Path) -> None:
        wav.parent.mkdir(parents=True, exist_ok=True)
        p = self._run([str(self.ffmpeg), "-y", "-v", "error", "-i", str(video),
                       "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)])
        if p.returncode != 0 or not wav.is_file():
            raise EngineError(f"FFmpeg 提取音频失败：{p.stderr[-400:]}")

    # ---------- 弹幕 ----------
    def load_danmaku(self, xml: Path) -> list[Danmaku]:
        """解析弹幕 XML；文件被截断/含非法字符时退化为逐条正则提取。"""
        items: list[Danmaku] = []
        self.danmaku_fallback = False
        try:
            for _, elem in ET.iterparse(str(xml), events=("end",)):
                if elem.tag != "d":
                    continue
                parts = (elem.get("p") or "").split(",")
                try:
                    t = float(parts[0])
                    mode = int(parts[1]) if len(parts) > 1 else 1
                except (ValueError, IndexError):
                    elem.clear()
                    continue
                text = (elem.text or "").strip()
                if text:
                    items.append(Danmaku(t, text, mode))
                elem.clear()
        except ET.ParseError:
            self.danmaku_fallback = True
            items = self._danmaku_regex(xml)
        items.sort(key=lambda d: d.t)
        return items

    @staticmethod
    def _danmaku_regex(xml: Path) -> list[Danmaku]:
        """容错解析：文件尾部被截断或多出一个 & 时，直接从文本里抓 <d p="...">…</d>。"""
        import re
        raw = Path(xml).read_bytes().decode("utf-8", errors="replace")
        out: list[Danmaku] = []
        for m in re.finditer(r'<d\s+p="([^"]*)"[^>]*>(.*?)</d>', raw, re.S):
            parts = m.group(1).split(",")
            try:
                t = float(parts[0])
                mode = int(parts[1]) if len(parts) > 1 else 1
            except (ValueError, IndexError):
                continue
            text = m.group(2).strip()
            if text:
                out.append(Danmaku(t, text, mode))
        return out

    # ---------- ASR ----------
    def unload(self) -> None:
        """释放 Whisper 模型。"""
        if getattr(self, "_model", None) is not None:
            self._model = None
            try:
                import gc
                import torch
                gc.collect()
                torch.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass

    def transcribe(self, video: Path, wav: Path, device: str = "auto",
                   language: str = "zh", progress=None,
                   hotwords: list[str] | None = None) -> list[dict]:
        setup_dll_dirs()
        from faster_whisper import WhisperModel

        if not (self.model_dir / "model.bin").is_file():
            raise EngineError(f"缺少 ASR 模型：{self.model_dir}")
        self.extract_audio(video, wav)
        if progress:
            progress("音频就绪，加载模型…")
        if device == "auto":
            try:
                import ctranslate2
                device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
            except Exception:  # noqa: BLE001
                device = "cpu"
        compute = "float16" if device == "cuda" else "int8"
        if self._model is None:
            self._model = WhisperModel(str(self.model_dir), device=device, compute_type=compute)

        import wave

        import numpy as np
        with wave.open(str(wav), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

        words = [w.strip() for w in (hotwords or []) if w.strip()]
        prompt = "以下是普通话直播内容，包含游戏、聊天和观众互动。"
        if words:
            prompt += "常见词：" + "、".join(words[:80]) + "。"
        segments, info = self._model.transcribe(
            audio, language=language, vad_filter=True, beam_size=5,
            initial_prompt=prompt, word_timestamps=True,
            hotwords=" ".join(words) if words else None,
        )
        out = []
        for seg in segments:
            text = (seg.text or "").strip()
            if text:
                item = {"start": round(seg.start, 2), "end": round(seg.end, 2), "text": text}
                seg_words = getattr(seg, "words", None) or []
                if seg_words:
                    item["words"] = [{"word": w.word, "start": round(w.start, 2),
                                      "end": round(w.end, 2)} for w in seg_words]
                out.append(item)
            if progress and len(out) % 20 == 0:
                progress(f"转写中… {fmt_ts(seg.end)}")
        return out


# ---------- 打分 ----------
def score_danmaku(text: str) -> float:
    low = text.lower()
    s = sum(w for kw, w in DANMAKU_KEYWORDS.items() if kw in low)
    m = REPEAT_RE.search(text)
    if m:
        s += min(4.0, len(m.group(0)) * 0.8)
    if text.startswith("??") or "？？" in text:
        s += 2
    return s


def score_text(text: str) -> float:
    low = text.lower()
    s = sum(w for kw, w in TEXT_KEYWORDS.items() if kw in low)
    s += 1.2 * text.count("！") + 1.2 * text.count("!")
    s += 0.6 * text.count("？") + 0.6 * text.count("?")
    if REPEAT_RE.search(text):
        s += 1.5
    return s


def smooth(arr: list[float], w: int) -> list[float]:
    n = len(arr)
    if n == 0 or w <= 1:
        return list(arr)
    out, acc, half = [], 0.0, w // 2
    for i in range(n):
        acc += arr[i]
        if i - w >= 0:
            acc -= arr[i - w]
        lo, hi = max(0, i - half), min(n, i + half + 1)
        out.append(acc / max(1, hi - lo))
    return out


def zscore(arr: list[float]) -> list[float]:
    if not arr:
        return arr
    mean = sum(arr) / len(arr)
    std = (sum((x - mean) ** 2 for x in arr) / len(arr)) ** 0.5
    return [0.0] * len(arr) if std <= 1e-9 else [(x - mean) / std for x in arr]


def danmaku_series(duration: float, items: list[Danmaku], window: int = 5):
    n = max(1, int(duration) + 1)
    density = [0.0] * n
    energy = [0.0] * n
    for d in items:
        i = int(d.t)
        if 0 <= i < n:
            density[i] += 1
            energy[i] += score_danmaku(d.text) * MODE_WEIGHT.get(d.mode, 1.0)
    return smooth(density, window), smooth(energy, window)


def text_scores(segments: list[dict]) -> list[float]:
    out = []
    for s in segments:
        span = max(0.5, s["end"] - s["start"])
        rate = len(s.get("text") or "") / span
        if rate < 1.0:
            out.append(0.0)
            continue
        out.append(score_text(s.get("text") or "") + max(0.0, min(3.0, (rate - 4.0) * 0.8)))
    return out


def _groups(segments: list[dict], scores: list[float], thr: float) -> list[list[int]]:
    groups, cur = [], []
    for i, sc in enumerate(scores):
        if sc >= thr:
            if cur and segments[i]["start"] - segments[cur[-1]]["end"] > 6.0:
                groups.append(cur)
                cur = []
            cur.append(i)
        elif cur and sc >= thr * 0.35:
            cur.append(i)
        elif cur:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def _cands(segments: list[dict], scores: list[float], groups: list[list[int]],
           duration: float) -> list[dict]:
    cands = []
    for g in groups:
        lo, hi = g[0], g[-1]
        while segments[hi]["end"] - segments[lo]["start"] < 6.0 and (hi + 1 < len(segments) or lo > 0):
            if hi + 1 < len(segments):
                hi += 1
            elif lo > 0:
                lo -= 1
            else:
                break
        start, end = segments[lo]["start"], segments[hi]["end"]
        if end - start < 4.0:
            continue
        cands.append({
            "start": round(max(0.0, start - 0.4), 1),
            "end": round(min(duration, end), 1),
            "peak": round(max(scores[i] for i in g), 2),
            "mass": round(sum(scores[i] for i in g), 2),
        })
    for c in cands:
        c["duration"] = round(c["end"] - c["start"], 1)
    return cands


def text_candidates(segments: list[dict], duration: float, top_n: int = 12) -> list[dict]:
    if not segments:
        return []
    scores = text_scores(segments)
    top = max(scores) if scores else 0.0
    if top <= 0:
        return []
    best: list[dict] = []
    for factor in (0.45, 0.30, 0.20, 0.12):
        thr = max(1.0, top * factor)
        cs = _cands(segments, scores, _groups(segments, scores, thr), duration)
        if len(cs) > len(best):
            best = cs
        if len(best) >= min(4, top_n):
            break
    if not best:
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:min(6, top_n)]
        best = _cands(segments, scores, [[i] for i in sorted(order)], duration)
    return _finalize(best, top_n)


def danmaku_candidates(duration: float, items: list[Danmaku], top_n: int = 12) -> list[dict]:
    if not items:
        return []
    density, energy = danmaku_series(duration, items)
    n = len(density)
    score = [0.6 * a + 0.4 * b for a, b in zip(zscore(density), zscore(energy))]
    score = smooth(score, 5)
    vals = sorted(score)
    p92 = vals[int(len(vals) * 0.92)] if vals else 0.0
    mean = sum(score) / max(1, n)
    std = (sum((x - mean) ** 2 for x in score) / max(1, n)) ** 0.5
    thr = max(p92, mean + std)

    regions, cur = [], None
    for i, v in enumerate(score):
        if v >= thr:
            cur = [i, i] if cur is None else [cur[0], i]
        elif cur is not None:
            regions.append(cur)
            cur = None
    if cur is not None:
        regions.append(cur)

    merged: list[list[int]] = []
    for r in regions:
        if merged and r[0] - merged[-1][1] <= 15:
            merged[-1][1] = r[1]
        else:
            merged.append(list(r))

    cands = []
    for a, b in merged:
        start, end = max(0.0, a - 5.0), min(duration, b + 6.0)
        if end - start < 8.0:
            continue
        end = min(end, start + 240.0)
        cands.append({"start": round(start, 1), "end": round(end, 1),
                      "peak": round(max(score[a:b + 1]), 2),
                      "mass": round(sum(score[a:b + 1]), 2),
                      "duration": round(end - start, 1)})
    return _finalize(cands, top_n)


def _finalize(cands: list[dict], top_n: int) -> list[dict]:
    cands = sorted(cands, key=lambda c: c["mass"], reverse=True)[:top_n]
    cands.sort(key=lambda c: c["start"])
    for i, c in enumerate(cands, 1):
        c["id"] = i
    return cands


def top_danmaku(items: list[Danmaku], start: float, end: float, limit: int = 6) -> list[str]:
    sel = [d for d in items if start <= d.t <= end]
    sel.sort(key=lambda d: (score_danmaku(d.text), min(len(d.text), 30)), reverse=True)
    out, seen = [], set()
    for d in sel:
        key = d.text[:12]
        if key in seen:
            continue
        seen.add(key)
        out.append(f"{fmt_ts(d.t)[3:]} {d.text[:40]}")
        if len(out) >= limit:
            break
    return out


def transcript_in(segments: list[dict], start: float, end: float, limit: int = 240) -> str:
    parts = [s["text"] for s in segments if start - 0.3 <= s["start"] < end]
    text = " ".join(parts).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


ASS_FONT_SIZE = 68        # 1080p 基准字号
ASS_MARGIN_V = 160        # 底部留白，越大越靠上
ASS_MAX_CHARS = 22        # 单行字幕最多字数，超出拆成多段
CLAUSE_RE = re.compile(r"[^，。！？、；,.!?;]+[，。！？、；,.!?;]?")


def split_cues_words(words: list[dict], max_chars: int = ASS_MAX_CHARS) -> list[tuple[float, float, str]]:
    """按词级时间码切字幕：时间跟着真实发音走，不会整体漂移。"""
    if not words:
        return []
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        token = str(w.get("word") or "")
        cur.append(w)
        joined_len = sum(len(str(x.get("word") or "")) for x in cur)
        if joined_len >= max_chars or token.endswith(("。", "！", "？", "，", "；", "!", "?", ",", ";")):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)

    # 太短的尾巴并进上一段
    merged: list[list[dict]] = []
    for c in chunks:
        length = sum(len(str(x.get("word") or "")) for x in c)
        prev_len = sum(len(str(x.get("word") or "")) for x in merged[-1]) if merged else 10 ** 6
        if merged and length < 5 and prev_len + length <= max_chars:
            merged[-1].extend(c)
        else:
            merged.append(c)

    out: list[tuple[float, float, str]] = []
    for c in merged:
        text = "".join(str(x.get("word") or "") for x in c).strip()
        if not text:
            continue
        a = float(c[0].get("start") or 0)
        b = float(c[-1].get("end") or a + 0.3)
        if b - a < 0.2:
            b = a + 0.2
        out.append((round(a, 2), round(b, 2), text))
    return out


def split_cues(text: str, start: float, end: float, max_chars: int = ASS_MAX_CHARS) -> list[tuple[float, float, str]]:
    """把一句话按标点切成若干段，每段不超过 ASS_MAX_CHARS 字，时长按字数分配。"""
    text = text.strip()
    if not text:
        return []
    clauses = [c for c in CLAUSE_RE.findall(text) if c.strip()]
    chunks: list[str] = []
    cur = ""
    for c in clauses:
        if len(cur) + len(c) <= max_chars:
            cur += c
        else:
            if cur:
                chunks.append(cur)
            cur = c
            # 单个分句太长就硬切
            while len(cur) > max_chars:
                chunks.append(cur[:max_chars])
                cur = cur[max_chars:]
    if cur:
        chunks.append(cur)
    # 太短的尾巴并进上一段，避免一闪而过
    merged_chunks: list[str] = []
    for c in chunks:
        if merged_chunks and len(c) < 6 and len(merged_chunks[-1]) + len(c) <= max_chars:
            merged_chunks[-1] += c
        else:
            merged_chunks.append(c)
    chunks = merged_chunks
    if not chunks:
        return []
    total = sum(len(c) for c in chunks) or 1
    span = max(0.4, end - start)
    out, cursor = [], start
    for i, c in enumerate(chunks):
        share = span * len(c) / total
        a = cursor
        b = end if i == len(chunks) - 1 else cursor + share
        out.append((a, max(a + 0.4, b), c))
        cursor = b
    return out


def ass_color(hex_rgb: str, alpha: int = 0) -> str:
    """#RRGGBB -> ASS 的 &HAABBGGRR。"""
    h = (hex_rgb or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        r = g = b = 0
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def _ass_color(hex_color: str) -> str:
    """#RRGGBB -> &H00BBGGRR&（ASS 内联颜色）"""
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) != 6:
        return "&H00FFFFFF&"
    r, g, b = raw[0:2], raw[2:4], raw[4:6]
    return f"&H00{b}{g}{r}&"


def write_ass(segments: list[dict], path: Path, start: float, end: float,
              play_res: tuple[int, int] = (1920, 1080),
              font: str = "Microsoft YaHei", font_size: int = ASS_FONT_SIZE,
              margin_v: int = ASS_MARGIN_V, max_chars: int = ASS_MAX_CHARS,
              outline: int = 4, shadow: int = 1,
              outline_color: str = "#000000", shadow_color: str = "#000000",
              text_color: str = "#FFFFFF", offset_x: int = 0,
              align: str = "center", margin_left: int = 60,
              margin_right: int = 60, skips: list | None = None,
              speakers: dict | None = None, speaker_mode: str = "off") -> int:
    """把 [start,end] 内的转写写成 ASS（时间相对切片起点，长句自动拆段）。"""
    def ts(sec: float) -> str:
        cs = int(round(max(0.0, sec) * 100))
        h, cs = divmod(cs, 360000)
        m, cs = divmod(cs, 6000)
        s, cs = divmod(cs, 100)
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_res[0]}
PlayResY: {play_res[1]}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{font_size},{ass_color(text_color)},{ass_color(text_color)},{ass_color(outline_color)},{ass_color(shadow_color)},0,0,0,0,100,100,0,0,1,{outline},{shadow},2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    if skips:
        segments = trim_skips(segments, start, end, skips)
        skips = None
    if any(seg.get("words") for seg in segments):
        segments = split_silence(segments, max_gap=0.8)
    lines, count = [head], 0
    prev_end = 0.0
    margin_x = int(margin_left)

    def skipped_before(t: float) -> float:
        total = 0.0
        for a, b in (skips or []):
            if b <= t:
                total += b - a
            elif a < t < b:
                total += t - a
                break
            else:
                break
        return total

    def inside_skip(a: float, b: float) -> bool:
        for x, y in (skips or []):
            if a >= x and b <= y:
                return True
        return False
    for seg in segments:
        overlap = min(seg["end"], end) - max(seg["start"], start)
        if overlap <= 0:
            continue
        # 只有一小截落在片段里的句子不单独出字幕（片头片尾避免多一条）；
        # 但整句都在片段内部的短句必须保留，否则会丢字幕
        inside = seg["start"] >= start - 0.01 and seg["end"] <= end + 0.01
        if overlap < 1.0 and not inside:
            continue
        a = max(seg["start"], start) - start
        b = min(seg["end"], end) - start
        if b - a < 0.2:
            continue
        cues: list[tuple[float, float, str]] = []
        words = seg.get("words") or []
        if words:
            shifted = [{"word": w.get("word"), "start": max(0.0, float(w.get("start") or 0) - start),
                        "end": max(0.0, float(w.get("end") or 0) - start)} for w in words]
            cues = split_cues_words(shifted, max_chars)
        if not cues:
            cues = split_cues(seg["text"], a, b, max_chars)
        for ca, cb, text in cues:
            ca = max(ca, a - 0.3)
            cb = min(cb, b + 0.3)
            if skips:
                abs_a, abs_b = ca + start, cb + start
                best = None
                for k0, k1 in kept_ranges(start, end, skips):
                    overlap = min(abs_b, k1) - max(abs_a, k0)
                    if overlap > 0 and (best is None or overlap > best[0]):
                        best = (overlap, k0, k1)
                if best is None:
                    continue
                _, k0, k1 = best
                ca = max(abs_a, k0) - start
                cb = min(abs_b, k1) - start
                if cb - ca < 0.2:
                    continue
                ca -= skipped_before(ca + start)
                cb -= skipped_before(cb + start)
            # 上一条还没结束，这条不能同时出现（否则会叠在一起、被迫上移）
            if ca < prev_end:
                ca = prev_end + 0.02
            if cb - ca < 0.15:
                continue
            tag = ""
            an = {"left": 1, "right": 3}.get(align, 2)
            if offset_x or an != 2 or int(margin_left) != 60 or int(margin_right) != 60:
                if an == 1:
                    cx = int(margin_left) + int(offset_x)
                elif an == 3:
                    cx = play_res[0] - int(margin_right) - int(offset_x)
                else:
                    cx = (int(margin_left) + play_res[0] - int(margin_right)) // 2 + int(offset_x)
                cy = play_res[1] - int(margin_v)
                tag = f"{{\\an{an}\\pos({cx},{cy})}}"
            prefix, colour = "", ""
            if speakers and speaker_mode != "off" and seg.get("speaker") is not None:
                info = speakers.get(int(seg["speaker"])) or {}
                name = str(info.get("name") or f"说话人{int(seg['speaker']) + 1}")
                if speaker_mode in ("prefix", "both"):
                    prefix = f"{name}："
                if speaker_mode in ("color", "both") and info.get("color"):
                    colour = f"{{\\c{_ass_color(str(info['color']))}}}"
            lines.append(
                f"Dialogue: 0,{ts(ca)},{ts(cb)},Default,,0,0,0,,{tag}{colour}{prefix}{text}\n")
            count += 1
            prev_end = max(prev_end, cb)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines), encoding="utf-8-sig")
    return count


def write_srt(segments: list[dict], path: Path, start: float, end: float,
              skips: list | None = None) -> int:
    cues, idx = [], 0

    def skipped_before(t: float) -> float:
        total = 0.0
        for x, y in (skips or []):
            if y <= t:
                total += y - x
            elif x < t < y:
                total += t - x
                break
            else:
                break
        return total

    for seg in segments:
        if seg["end"] <= start or seg["start"] >= end:
            continue
        a = max(seg["start"], start) - start
        b = min(seg["end"], end) - start
        if skips:
            a -= skipped_before(a + start)
            b -= skipped_before(b + start)
        if b - a < 0.2:
            continue
        idx += 1
        cues.append(f"{idx}\n{srt_ts(a)} --> {srt_ts(b)}\n{seg['text']}\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(cues), encoding="utf-8-sig")
    return idx





def kept_ranges(start: float, end: float, skips: list | None) -> list[tuple[float, float]]:
    """[start,end] 去掉 skips 后剩下的连续区间。"""
    pieces = [(start, end)]
    for a, b in sorted(skips or []):
        nxt = []
        for x, y in pieces:
            if b <= x or a >= y:
                nxt.append((x, y))
                continue
            if a > x:
                nxt.append((x, a))
            if b < y:
                nxt.append((b, y))
        pieces = nxt
    return [(round(x, 3), round(y, 3)) for x, y in pieces if y - x > 0.15]


def _check_duration(engine: "Engine", out: Path, expected: float) -> None:
    """输出时长明显超出预期时报错，避免静默生成整段视频。"""
    try:
        real = engine.probe(out)
    except Exception:  # noqa: BLE001
        return
    if real > max(expected * 1.5 + 5, expected + 10):
        raise RuntimeError(f"切片时长异常：期望 {expected:.0f}s，实际 {real:.0f}s")


def _codec_args(encoder: str, crf: int) -> list[str]:
    if encoder in ("nvenc", "auto"):
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
                "-cq", str(max(1, min(51, crf))), "-b:v", "0",
                "-maxrate", "18M", "-bufsize", "36M"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf)]


def _cut_with_skips(engine: Engine, video: Path, start: float, end: float, out: Path,
                    skips: list, burn_ass: Path | None, crf: int, fonts_dir: Path | None,
                    background: Path | None, bg_blur: int, burn_after: bool,
                    scale_fg: bool, encoder: str) -> Path:
    """把 skips 区间从视频里剪掉，再拼接其余部分（字幕时间已由 write_ass 重排）。"""
    pieces = kept_ranges(start, end, skips)
    if not pieces:
        raise RuntimeError("删除后没有剩余内容")
    if len(pieces) == 1:
        a, b = pieces[0]
        return cut_video(engine, video, a, b, out, burn_ass=burn_ass, crf=crf,
                         fonts_dir=fonts_dir, background=background, bg_blur=bg_blur,
                         burn_after=burn_after, scale_fg=scale_fg, encoder=encoder)

    cmd = [str(engine.ffmpeg), "-y", "-v", "error", "-ss", f"{start:.2f}",
           "-i", str(video)]
    if background is not None:
        cmd += ["-i", str(background)]
    dur = sum(b - a for a, b in pieces)
    cmd += ["-t", f"{max(0.2, end - start):.2f}"]

    parts = []
    concat_in = []
    for i, (a, b) in enumerate(pieces):
        parts.append(f"[0:v]trim=start={a - start:.3f}:end={b - start:.3f},"
                     f"setpts=PTS-STARTPTS[v{i}]")
        parts.append(f"[0:a]atrim=start={a - start:.3f}:end={b - start:.3f},"
                     f"asetpts=PTS-STARTPTS[a{i}]")
        concat_in.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(concat_in)}concat=n={len(pieces)}:v=1:a=1[vc][ac]")

    if burn_ass is not None:
        ass = str(burn_ass).replace("\\", "/").replace(":", "\\:")
        chain = f"ass='{ass}'"
        if fonts_dir is not None and Path(fonts_dir).is_dir():
            fd = str(fonts_dir).replace("\\", "/").replace(":", "\\:")
            chain += f":fontsdir='{fd}'"
    else:
        chain = ""

    if background is not None:
        bg = "[1:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080"
        if bg_blur > 0:
            bg += f",boxblur={int(bg_blur)}:2"
        parts.append(bg + "[bg]")
        fg_chain = "[vc]scale=-2:1080"
        if burn_ass is not None and not burn_after and chain:
            fg_chain += f",{chain}"
        parts.append(fg_chain + "[fg]")
        merged = "[bg][fg]overlay=0:(H-h)/2"
        if burn_ass is not None and burn_after and chain:
            parts.append(f"{merged},{chain},format=yuv420p[vout]")
        else:
            parts.append(f"{merged},format=yuv420p[vout]")
    elif burn_ass is not None:
        if scale_fg:
            parts.append(f"[vc]scale=-2:1080,{chain},format=yuv420p[vout]")
        else:
            parts.append(f"[vc]{chain},format=yuv420p[vout]")
    else:
        parts.append("[vc]format=yuv420p[vout]")

    cmd += ["-filter_complex", ";".join(parts), "-map", "[vout]", "-map", "[ac]"]
    cmd += _codec_args(encoder, crf)
    cmd += ["-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    p = engine._run(cmd, timeout=3600)
    if p.returncode != 0 or not out.is_file():
        raise RuntimeError(f"切片失败：{p.stderr[-400:]}")
    _check_duration(engine, out, dur)
    return out


def cut_video(engine: Engine, video: Path, start: float, end: float, out: Path,
              burn_ass: Path | None = None, crf: int = 20,
              fonts_dir: Path | None = None, background: Path | None = None,
              bg_blur: int = 0, burn_after: bool = False,
              scale_fg: bool = False, encoder: str = "cpu",
              skips: list | None = None) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    if skips:
        return _cut_with_skips(engine, video, start, end, out, skips,
                               burn_ass=burn_ass, crf=crf, fonts_dir=fonts_dir,
                               background=background, bg_blur=bg_blur,
                               burn_after=burn_after, scale_fg=scale_fg, encoder=encoder)
    cmd = [str(engine.ffmpeg), "-y", "-v", "error", "-ss", f"{start:.2f}",
           "-i", str(video), "-t", f"{max(0.2, end - start):.2f}"]
    if background is not None:
        # 竖屏合成：底图铺满 16:9，视频缩到高度 1080 靠左叠加，字幕只烧在视频上
        cmd = [str(engine.ffmpeg), "-y", "-v", "error", "-ss", f"{start:.2f}",
               "-i", str(video), "-i", str(background),
               "-t", f"{max(0.2, end - start):.2f}"]
        bg = ("[1:v]scale=1920:1080:force_original_aspect_ratio=increase,"
              "crop=1920:1080")
        if bg_blur > 0:
            bg += f",boxblur={int(bg_blur)}:2"
        bg += "[bg]"
        fg = "[0:v]scale=-2:1080[fg]"
        if burn_ass is not None and not burn_after:
            ass = str(burn_ass).replace("\\", "/").replace(":", "\\:")
            chain = f"ass='{ass}'"
            if fonts_dir is not None and Path(fonts_dir).is_dir():
                fd = str(fonts_dir).replace("\\", "/").replace(":", "\\:")
                chain += f":fontsdir='{fd}'"
            fg = f"[0:v]scale=-2:1080,{chain}[fg]"
        graph = f"{bg};{fg};[bg][fg]overlay=0:(H-h)/2"
        if burn_ass is not None and burn_after:
            ass = str(burn_ass).replace("\\", "/").replace(":", "\\:")
            chain = f"ass='{ass}'"
            if fonts_dir is not None and Path(fonts_dir).is_dir():
                fd = str(fonts_dir).replace("\\", "/").replace(":", "\\:")
                chain += f":fontsdir='{fd}'"
            graph += f",{chain}"
        graph += ",format=yuv420p[v]"
        cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "0:a?"]
        cmd += _codec_args(encoder, crf)
        cmd += ["-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
        p = engine._run(cmd, timeout=3600)
        if encoder != "cpu" and (p.returncode != 0 or not out.is_file()):
            # 显卡编码不可用时退回 CPU
            cmd2 = [x for x in cmd]
            idx = cmd2.index("-c:v")
            cmd2[idx:idx + 2] = ["-c:v", "libx264"]
            for flag in ("-preset", "-rc", "-cq", "-b:v", "-maxrate", "-bufsize"):
                if flag in cmd2:
                    i = cmd2.index(flag)
                    del cmd2[i:i + 2]
            cmd2 += ["-preset", "veryfast", "-crf", str(crf)]
            p = engine._run(cmd2, timeout=3600)
        if p.returncode != 0 or not out.is_file():
            raise RuntimeError(f"切片失败：{p.stderr[-400:]}")
        _check_duration(engine, out, end - start)
        return out
    if burn_ass is not None:
        ass = str(burn_ass).replace("\\", "/").replace(":", "\\:")
        vf = f"ass='{ass}'"
        if fonts_dir is not None and Path(fonts_dir).is_dir():
            fd = str(fonts_dir).replace("\\", "/").replace(":", "\\:")
            vf += f":fontsdir='{fd}'"
        cmd += ["-vf", (f"scale=-2:1080,{vf}" if scale_fg else vf)]
    cmd += _codec_args(encoder, crf)
    cmd += ["-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)]
    p = engine._run(cmd, timeout=3600)
    if encoder != "cpu" and (p.returncode != 0 or not out.is_file()):
        cmd2 = [x for x in cmd]
        idx = cmd2.index("-c:v")
        cmd2[idx:idx + 2] = ["-c:v", "libx264"]
        for flag in ("-preset", "-rc", "-cq", "-b:v", "-maxrate", "-bufsize"):
            if flag in cmd2:
                i = cmd2.index(flag)
                del cmd2[i:i + 2]
        cmd2 += ["-preset", "veryfast", "-crf", str(crf)]
        p = engine._run(cmd2, timeout=3600)
    if p.returncode != 0 or not out.is_file():
        raise EngineError(f"切片失败：{p.stderr[-400:]}")
    _check_duration(engine, out, end - start)
    return out


def detect_black_video(path: Path, engine: Engine) -> bool:
    p = engine._run([str(engine.ffprobe), "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=codec_name,width,height", "-of", "json", str(path)], 60)
    try:
        return not json.loads(p.stdout or "{}").get("streams")
    except json.JSONDecodeError:
        return True


def silence_ranges(segments: list[dict], start: float, end: float,
                   min_gap: float = 0.8, pad: float = 0.12) -> list[tuple[float, float]]:
    """找出片段内「没人说话」的时间段，用来在切片时剪掉。"""
    spans: list[tuple[float, float]] = []
    for seg in segments:
        words = seg.get("words") or []
        if words:
            for w in words:
                a = max(start, float(w.get("start") or 0))
                b = min(end, float(w.get("end") or 0))
                if b - a > 0:
                    spans.append((a, b))
        else:
            a = max(start, float(seg["start"]))
            b = min(end, float(seg["end"]))
            if b - a > 0:
                spans.append((a, b))
    if not spans:
        return []
    spans.sort()
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 0.02:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out: list[tuple[float, float]] = []
    if merged[0][0] - start > min_gap:
        out.append((start + pad, merged[0][0] - pad))
    for (a1, b1), (a2, _b2) in zip(merged, merged[1:]):
        if a2 - b1 > min_gap:
            out.append((b1 + pad, a2 - pad))
    if end - merged[-1][1] > min_gap:
        out.append((merged[-1][1] + pad, end - pad))
    return [(round(a, 2), round(b, 2)) for a, b in out if b - a > 0.15]


def trim_skips(segments: list[dict], start: float, end: float,
               skips: list) -> list[dict]:
    """把要剪掉的区间从字幕里彻底剔除：词级过滤 + 时间重排。"""
    if not skips:
        return segments
    keep = kept_ranges(start, end, skips)

    def skipped_before(t: float) -> float:
        total = 0.0
        for a, b in skips:
            if b <= t:
                total += b - a
            elif a < t < b:
                total += t - a
                break
            else:
                break
        return total

    out: list[dict] = []
    for seg in segments:
        if seg["end"] <= start or seg["start"] >= end:
            continue
        words = seg.get("words") or []
        if words:
            groups: list[list[dict]] = []
            cur: list[dict] = []
            for w in words:
                ws, we = float(w["start"]), float(w["end"])
                inside = any(k0 - 0.01 <= ws and we <= k1 + 0.01 for k0, k1 in keep)
                if inside:
                    cur.append(w)
                elif cur:
                    groups.append(cur)
                    cur = []
            if cur:
                groups.append(cur)
            for grp in groups:
                text = "".join(str(w.get("word") or "") for w in grp).strip()
                if not text:
                    continue
                a = float(grp[0]["start"])
                b = float(grp[-1]["end"])
                out.append({"start": round(a - skipped_before(a), 2),
                            "end": round(b - skipped_before(b), 2),
                            "text": text,
                            "words": [{"word": w.get("word"), "start": round(float(w["start"]) - skipped_before(float(w["start"])), 2),
                                       "end": round(float(w["end"]) - skipped_before(float(w["end"])), 2)} for w in grp]})
            continue
        a = max(float(seg["start"]), start)
        b = min(float(seg["end"]), end)
        best = None
        for k0, k1 in keep:
            ov = min(b, k1) - max(a, k0)
            if ov > 0 and (best is None or ov > best[0]):
                best = (ov, k0, k1)
        if best is None:
            continue
        _, k0, k1 = best
        a2, b2 = max(a, k0), min(b, k1)
        if b2 - a2 < 0.2:
            continue
        out.append({"start": round(a2 - skipped_before(a2), 2),
                    "end": round(b2 - skipped_before(b2), 2),
                    "text": seg.get("text") or ""})
    out.sort(key=lambda x: x["start"])
    return out


def split_silence(segments: list[dict], max_gap: float = 0.8) -> list[dict]:
    """按词间停顿把一条句子拆开：避免一句话跨过几秒静音，字幕干等。"""
    out: list[dict] = []
    for seg in segments:
        words = seg.get("words") or []
        if len(words) < 2:
            out.append(dict(seg))
            continue
        group: list[dict] = []
        prev_end = None
        pieces: list[list[dict]] = []
        for w in words:
            st = float(w.get("start") or 0)
            en = float(w.get("end") or st)
            if prev_end is not None and st - prev_end > max_gap:
                pieces.append(group)
                group = []
            group.append(w)
            prev_end = max(prev_end or 0.0, en)
        if group:
            pieces.append(group)
        if len(pieces) == 1:
            out.append(dict(seg))
            continue
        for part in pieces:
            text = "".join(str(w.get("word") or "") for w in part).strip()
            if not text:
                continue
            st, en = float(part[0]["start"]), float(part[-1]["end"])
            # 一句话被静音拉长时，收窄显示时长（字幕不干等），但内容保留
            cap = max(0.5, len(text) * 0.45 + 0.2)
            words = [dict(w) for w in part]
            if en - st > cap:
                en = st + cap
                words = []  # 交给按字数切分，时间落在收窄后的区间里
            if en - st < 0.25:
                en = st + 0.25
            # 一两个字的碎片：紧挨上一句就并进去，别单独闪一下
            if len(text) <= 2 and out and (st - float(out[-1]["end"])) <= 0.6:
                out[-1]["text"] = (out[-1]["text"] + text).strip()
                out[-1]["end"] = round(max(float(out[-1]["end"]), en), 2)
                continue
            out.append({
                "start": round(st, 2),
                "end": round(en, 2),
                "text": text,
                "words": words,
            })
    return out


def drop_short(candidates: list[dict], min_seconds: float = 15.0) -> int:
    """丢掉时长不足的候选（分析后常见 2-3 秒碎片候选）。返回删除条数。"""
    if min_seconds <= 0:
        return 0
    keep, dropped = [], 0
    for c in candidates:
        dur = float(c.get("duration") or (float(c.get("end", 0)) - float(c.get("start", 0))))
        if dur + 1e-6 < float(min_seconds):
            dropped += 1
            continue
        keep.append(c)
    candidates[:] = keep
    return dropped


def snap_candidates(candidates: list[dict], segments: list[dict],
                    lead_in: bool = True, max_seconds: float = 300.0) -> None:
    """把候选边界对齐到整句：开头回到句子起点（必要时带上一句铺垫），结尾收在句号后。"""
    if not segments or not candidates:
        return
    for c in candidates:
        start, end = float(c["start"]), float(c["end"])
        i0 = next((i for i, s in enumerate(segments) if s["end"] > start), None)
        i1 = None
        for i, s in enumerate(segments):
            if s["start"] < end:
                i1 = i
        if i0 is None or i1 is None or i1 < i0:
            continue
        new_start = float(segments[i0]["start"])
        # 起点卡在一句中间：带上这句（而不是从半句开始）
        if lead_in and i0 > 0:
            gap = new_start - float(segments[i0 - 1]["end"])
            if gap < 2.5:
                new_start = float(segments[i0 - 1]["start"])
        new_end = float(segments[i1]["end"])
        # 结尾落在下一句中间：把下一句也说完
        if i1 + 1 < len(segments):
            nxt = segments[i1 + 1]
            if new_end - end < 2.0 and float(nxt["start"]) - new_end < 1.5:
                new_end = float(nxt["end"])
        if new_end - new_start > max_seconds:
            continue
        if new_end - new_start > 2.0:
            c["start"], c["end"] = round(new_start, 2), round(new_end, 2)
            c["duration"] = round(new_end - new_start, 2)


def _split_sentences(text: str) -> list[str]:
    import re
    parts = [x.strip() for x in re.split(r"(?<=[。！？!?；;\n])", text) if x.strip()]
    return parts or ([text.strip()] if text.strip() else [])


def replace_range_text(segments: list[dict], start: float, end: float, new_text: str,
                       removed: list | None = None) -> int:
    """用新台词替换 [start,end] 内的字幕。

    按句子匹配原句：留下的句子沿用原时间码，被删掉的句子连同时间一起移除，
    新加的句子插到相邻位置。这样删台词=字幕真的消失，其余句子也不会整体漂移。
    """
    import difflib

    idx = [i for i, s in enumerate(segments)
           if s["start"] >= start - 0.05 and s["end"] <= end + 0.05]
    if not idx:
        idx = [i for i, s in enumerate(segments) if s["end"] > start and s["start"] < end]
    if not idx:
        return 0

    new_text = (new_text or "").strip()
    if not new_text:
        # 全删：移除这些句子的字幕
        for i in reversed(idx):
            segments.pop(i)
        return len(idx)

    olds = [(i, segments[i]["text"], float(segments[i]["start"]),
             float(segments[i]["end"]), segments[i].get("words"))
            for i in idx]
    news = _split_sentences(new_text)

    used: set[int] = set()
    placed: list[dict] = []
    for sent in news:
        best_k, best_score = None, 0.0
        for k, (_i, txt, _st, _en, _w) in enumerate(olds):
            if k in used:
                continue
            score = difflib.SequenceMatcher(None, txt, sent).ratio()
            if score > best_score:
                best_k, best_score = k, score
        if best_k is not None and best_score >= 0.45:
            _i, txt, st, en, words = olds[best_k]
            used.add(best_k)
            item = {"start": round(st, 2), "end": round(en, 2), "text": sent}
            norm = lambda t: str(t).strip("，。！？!?；;、 ")
            if norm(txt) == norm(sent) and words:
                item["words"] = words
            placed.append(item)
        else:
            placed.append({"start": None, "end": None, "text": sent})

    # 给新增句子安排时间：填到前后句之间的空档
    for k, item in enumerate(placed):
        if item["start"] is not None:
            continue
        prev_end = placed[k - 1]["end"] if k > 0 and placed[k - 1]["end"] is not None else start
        next_start = None
        for later in placed[k + 1:]:
            if later["start"] is not None:
                next_start = later["start"]
                break
        limit = next_start if next_start is not None else end
        guess = max(1.2, len(item["text"]) * 0.32)
        st = max(start, prev_end)
        item["start"] = round(st, 2)
        item["end"] = round(min(limit, st + guess) if limit > st else st + guess, 2)

    if removed is not None:
        for k, (_i, _txt, st, en, _w) in enumerate(olds):
            if k in used:
                continue
            removed.append((round(st, 2), round(en, 2)))
    first, last = min(idx), max(idx)
    segments[first:last + 1] = placed
    return len(idx)


def learn_corrections(old_text: str, new_text: str, corrections: dict,
                      min_len: int = 1, max_len: int = 8) -> list[tuple[str, str, int]]:
    """对比改动前后的台词，统计被替换的词组（会向两侧扩展到完整词）。"""
    import difflib

    def is_word(ch: str) -> bool:
        return ch.isalnum()

    changed: list[tuple[str, str, int]] = []
    sm = difflib.SequenceMatcher(None, old_text, new_text, autojunk=False)
    used: set[tuple[int, int]] = set()
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "replace":
            continue
        # 向两侧扩展，抓完整的词而不是单个错字
        left = right = 0
        while (left < 2 and i1 > 0 and j1 > 0 and old_text[i1 - 1] == new_text[j1 - 1]
               and is_word(old_text[i1 - 1])):
            i1 -= 1
            j1 -= 1
            left += 1
        while (right < 2 and i2 < len(old_text) and j2 < len(new_text)
               and old_text[i2] == new_text[j2] and is_word(old_text[i2])):
            i2 += 1
            j2 += 1
            right += 1
        if (i1, i2) in used:
            continue
        used.add((i1, i2))
        old = old_text[i1:i2].strip()
        new = new_text[j1:j2].strip()
        if not old or not new or old == new or len(old) > max_len or len(new) > max_len:
            continue
        key = f"{old}→{new}"
        corrections[key] = int(corrections.get(key, 0)) + 1
        changed.append((old, new, corrections[key]))
    return changed


def add_hotword_rule(rules: list[dict], word: str, alias: str) -> bool:
    """把误写加进热词表（已存在就补别名）。返回是否有改动。"""
    word, alias = word.strip(), alias.strip()
    if not word or not alias or word == alias:
        return False
    for rule in rules:
        if str(rule.get("word")) == word:
            aliases = [str(a) for a in (rule.get("aliases") or [])]
            if alias not in aliases:
                aliases.append(alias)
                rule["aliases"] = aliases
                return True
            return False
    rules.append({"word": word, "aliases": [alias]})
    return True
