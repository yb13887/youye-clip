"""配置与密钥存储：JSON 配置文件 + Windows DPAPI 加密 API Key。"""
from __future__ import annotations

import base64
import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path

APP_NAME = "liveclip-desktop"
CONFIG_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME
CONFIG_PATH = CONFIG_DIR / "config.json"

DEFAULTS = {
    "last_project": "",
    "open_last_on_start": False,
    "rejected_candidates": [],
    "starred_candidates": [],
    "liked_phrases": [],
    "avoid_phrases": [],
    "cand_min_seconds": 15,
    "trim_silence": True,
    "last_batch": [],
    "clips_only_batch": True,
    "silence_gap": 0.8,
    "speaker_count": 0,
    "speaker_mode": "color",
    "speaker_threshold": 0.7,
    "upload_ledger": {},
    "streamer_presets": {},
    "recording_root": str(Path.home() / "Videos" / "录播"),
    "output_root": str(Path.home() / "Videos" / "录播" / "clips-output"),
    "model_dir": str(Path(__file__).resolve().parents[1] / "models" / "faster-whisper-large-v3-turbo"),
    "ffmpeg_dir": str(Path(__file__).resolve().parents[1] / "tools" / "ffmpeg"),
    "vlc_vout": "wingdi",
    "vlc_dir": "",
    "asr_device": "auto",
    "language": "zh",
    "top_n": 12,
    "mode": "hybrid",
    "llm_base_url": "https://api.deepseek.com",
    "llm_model": "deepseek-flash",
    "llm_concurrency": 4,
    "llm_chunk_minutes": 10,
    "llm_min_score": 6,
    "llm_temperature": 0.2,
    "ass_font": "Source Han Sans SC",
    "ass_font_size": 68,
    "ass_margin_v": 160,
    "ass_max_chars": 22,
    "ass_text_color": "#FFFFFF",
    "ass_outline_size": 4,
    "ass_outline_color": "#000000",
    "ass_shadow_size": 1,
    "ass_shadow_color": "#000000",
    "hotwords": [],
    "comp_font": "",
    "comp_font_size": 72,
    "comp_margin_v": 160,
    "comp_max_chars": 20,
    "comp_outline_size": 4,
    "comp_shadow_size": 3,
    "comp_text_color": "#FFFFFF",
    "comp_outline_color": "#92CE61",
    "comp_shadow_color": "#D4D400",
    "comp_offset_x": 0,
    "comp_align": "center",
    "comp_avoid_video": True,
    "encoder": "cpu",
    "clip_workers": 2,
    "portrait_offset_x": 0,
    "portrait_align": "center",
    "portrait_composite": True,
    "portrait_bg": "",
    "portrait_blur": 12,
    "portrait_font": "",
    "portrait_font_size": 56,
    "portrait_margin_v": 110,
    "portrait_max_chars": 12,
    "portrait_outline_size": 4,
    "portrait_shadow_size": 2,
    "portrait_text_color": "#FFFFFF",
    "portrait_outline_color": "#000000",
    "portrait_shadow_color": "#000000",
    "hotword_rules": [],
    "corrections": {},
    "auto_semantic": True,
    "profiles": [],
    "active_profile": "",
    "asr_engine": "whisper",
    "asr_model_size": "0.6b",
    "qwen_aligner": True,
    "qwen_asr_dir": str(Path(__file__).resolve().parents[1] / "models" / "qwen3-asr"),
    "qwen_aligner_dir": str(Path(__file__).resolve().parents[1] / "models" / "qwen3-aligner"),
    "cover_preset": {},
    "publish_desc": "",
    "publish_tags": "",
    "tag_library": [],
    "publish_top": "游戏",
    "publish_tid": "17",
    "publish_tid_custom": "",
    "upload_interval": 300,
    "upload_batch_max": 3,
    "submit_api": "web",
    "accounts": [],
    "active_account": "",
    "score_account": "",
    "score_account_threshold": 0,
    "delete_after_upload": True,
    "publish_show_uploaded": False,
    "biliup_exe": "",
    "biliup_cookie": "",
    "api_key_enc": "",
}


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> DATA_BLOB:
    buf = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _blob_bytes(blob: DATA_BLOB) -> bytes:
    return ctypes.string_at(blob.pbData, blob.cbData)


def dpapi_encrypt(text: str) -> str:
    if not text:
        return ""
    data_in = _blob(text.encode("utf-8"))
    data_out = DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(data_in), "liveclip", None, None, None, 0, ctypes.byref(data_out)
    )
    if not ok:
        raise OSError("DPAPI 加密失败")
    try:
        return base64.b64encode(_blob_bytes(data_out)).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(data_out.pbData)


def dpapi_decrypt(token: str) -> str:
    if not token:
        return ""
    data_in = _blob(base64.b64decode(token))
    data_out = DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(data_in), None, None, None, None, 0, ctypes.byref(data_out)
    )
    if not ok:
        return ""
    try:
        return _blob_bytes(data_out).decode("utf-8", errors="replace")
    finally:
        ctypes.windll.kernel32.LocalFree(data_out.pbData)


class Config:
    def __init__(self) -> None:
        self.path = CONFIG_PATH
        self.data = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            self.data.update({k: v for k, v in loaded.items() if k in DEFAULTS})
        except (OSError, json.JSONDecodeError):
            pass

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")

    def get(self, key: str):
        return self.data.get(key, DEFAULTS.get(key))

    def set(self, key: str, value) -> None:
        self.data[key] = value

    # API key：只以密文形式落盘
    @property
    def api_key(self) -> str:
        return dpapi_decrypt(str(self.get("api_key_enc") or ""))

    @api_key.setter
    def api_key(self, value: str) -> None:
        self.set("api_key_enc", dpapi_encrypt(value or ""))
