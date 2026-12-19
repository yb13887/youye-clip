"""首次安装：一键下载 FFmpeg / 模型 / 说话人模型。"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
DIAR_DIR = ROOT / "models" / "diarization"

HF_SOURCES = {
    "qwen06": ("Qwen/Qwen3-ASR-0.6B", "qwen3-asr"),
    "aligner": ("Qwen/Qwen3-ForcedAligner-0.6B", "qwen3-aligner"),
    "qwen17": ("Qwen/Qwen3-ASR-1.7B", "qwen3-asr-1.7b"),
    "whisper": ("deepdml/faster-whisper-large-v3-turbo-ct2", "faster-whisper-large-v3-turbo"),
}

DIAR_FILES = {
    "segmentation.onnx": "https://hf-mirror.com/csukuangfj/sherpa-onnx-pyannote-segmentation-3-0/resolve/main/model.onnx",
    "embedding.onnx": "https://hf-mirror.com/csukuangfj/speaker-embedding-models/resolve/main/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx",
}

FFMPEG_URLS = [
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
    "https://mirror.ghproxy.com/https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
]


def check_env(cfg) -> list[dict]:
    """返回 [{key,label,ok,detail,path}]。"""
    ff = Path(str(cfg.get("ffmpeg_dir") or ""))
    whisper = Path(str(cfg.get("model_dir") or ""))
    q06 = Path(str(cfg.get("qwen_asr_dir") or ""))
    aligner = Path(str(cfg.get("qwen_aligner_dir") or ""))
    vlc = Path(str(cfg.get("vlc_dir") or ""))
    system_vlc = Path(r"C:\Program Files\VideoLAN\VLC")
    items = [
        {"key": "ffmpeg", "label": "FFmpeg", "ok": (ff / "ffmpeg.exe").is_file(),
         "detail": "ffmpeg.exe 存在" if (ff / "ffmpeg.exe").is_file() else f"缺少：{ff}", "path": str(ff)},
        {"key": "whisper", "label": "Whisper 模型", "ok": (whisper / "model.bin").is_file(),
         "detail": "可用" if (whisper / "model.bin").is_file() else f"缺少：{whisper}", "path": str(whisper)},
        {"key": "qwen06", "label": "Qwen3-ASR 0.6B", "ok": any((q06 / n).is_file() for n in ("model.safetensors", "model.safetensors.index.json")),
         "detail": "可用" if any((q06 / n).is_file() for n in ("model.safetensors", "model.safetensors.index.json")) else f"缺少：{q06}", "path": str(q06)},
        {"key": "aligner", "label": "强制对齐 0.6B", "ok": any((aligner / n).is_file() for n in ("model.safetensors", "model.safetensors.index.json")),
         "detail": "可用" if any((aligner / n).is_file() for n in ("model.safetensors", "model.safetensors.index.json")) else f"缺少：{aligner}", "path": str(aligner)},
        {"key": "qwen17", "label": "Qwen3-ASR 1.7B（可选）",
         "ok": any((ROOT / "models" / "qwen3-asr-1.7b").glob("*.safetensors")),
         "detail": ("已安装" if any((ROOT / "models" / "qwen3-asr-1.7b").glob("*.safetensors"))
                    else "未安装（可选，约 4.4GB，需要在下面勾选才会下载）"),
         "optional": True,
         "path": str(ROOT / "models" / "qwen3-asr-1.7b")},
        {"key": "diar", "label": "说话人分离模型", "ok": (DIAR_DIR / "segmentation.onnx").is_file() and (DIAR_DIR / "embedding.onnx").is_file(),
         "detail": "可用" if (DIAR_DIR / "segmentation.onnx").is_file() and (DIAR_DIR / "embedding.onnx").is_file() else "缺少（34MB）", "path": str(DIAR_DIR)},
        {"key": "vlc", "label": "VLC 预览（可选）", "ok": (vlc / "libvlc.dll").is_file() or (system_vlc / "libvlc.dll").is_file(),
         "detail": "可用" if ((vlc / "libvlc.dll").is_file() or (system_vlc / "libvlc.dll").is_file()) else "未检测到（可装系统 VLC）", "path": str(vlc or system_vlc)},
    ]
    return items


def missing_keys(cfg) -> list[str]:
    """缺少的必需组件（可选模型不计入，避免勾选框没开也提示要下载）。"""
    return [i["key"] for i in check_env(cfg) if not i["ok"] and not i.get("optional")]


def _download_file(url: str, dest: Path, log=print, label: str = "") -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    t0 = time.time()
    with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(30, read=120)) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        got = 0
        last = 0.0
        with tmp.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 20):
                fh.write(chunk)
                got += len(chunk)
                if time.time() - last > 2:
                    last = time.time()
                    if total:
                        log(f"{label or dest.name} {got / 1e6:.0f}/{total / 1e6:.0f} MB")
                    else:
                        log(f"{label or dest.name} {got / 1e6:.0f} MB")
    tmp.replace(dest)
    log(f"下载完成 {label or dest.name}（{dest.stat().st_size / 1e6:.1f} MB，{time.time() - t0:.0f}s）")


def _hf_snapshot(repo: str, dest: Path, log=print) -> None:
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    from huggingface_hub import snapshot_download
    dest.mkdir(parents=True, exist_ok=True)
    log(f"下载模型 {repo} → {dest}")
    try:
        snapshot_download(repo_id=repo, local_dir=str(dest), max_workers=4)
    except Exception as exc:  # noqa: BLE001
        log(f"镜像失败，换官方源重试：{exc}")
        os.environ["HF_ENDPOINT"] = "https://huggingface.co"
        snapshot_download(repo_id=repo, local_dir=str(dest), max_workers=4)


def install_ffmpeg(cfg, log=print) -> None:
    target = Path(str(cfg.get("ffmpeg_dir") or (ROOT / "tools" / "ffmpeg")))
    target.mkdir(parents=True, exist_ok=True)
    if (target / "ffmpeg.exe").is_file():
        log("FFmpeg 已存在")
        return
    tmp = Path(tempfile.mkdtemp(prefix="liveclip-ff-"))
    zip_path = tmp / "ffmpeg.zip"
    last_err = None
    for url in FFMPEG_URLS:
        try:
            _download_file(url, zip_path, log=log, label="FFmpeg")
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            log(f"FFmpeg 下载失败：{exc}")
    else:
        raise RuntimeError(f"FFmpeg 下载失败：{last_err}")
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(tmp / "x")
    for exe in ("ffmpeg.exe", "ffprobe.exe"):
        found = next((p for p in (tmp / "x").rglob(exe)), None)
        if found:
            shutil.copy2(found, target / exe)
    shutil.rmtree(tmp, ignore_errors=True)
    cfg.set("ffmpeg_dir", str(target))
    cfg.save()
    log(f"FFmpeg 安装完成：{target}")


def install_models(cfg, full: bool = False, log=print, progress=None) -> None:
    want = {
        "whisper": Path(str(cfg.get("model_dir") or (ROOT / "models" / "faster-whisper-large-v3-turbo"))),
        "qwen06": Path(str(cfg.get("qwen_asr_dir") or (ROOT / "models" / "qwen3-asr"))),
        "aligner": Path(str(cfg.get("qwen_aligner_dir") or (ROOT / "models" / "qwen3-aligner"))),
    }
    if full:
        want["qwen17"] = ROOT / "models" / "qwen3-asr-1.7b"
    for key, dest in want.items():
        repo, _ = HF_SOURCES[key]
        marker = ("model.bin" if key == "whisper" else "model.safetensors.index.json")
        if (dest / marker).is_file() or (key != "whisper" and (dest / "model.safetensors").is_file()):
            log(f"{key} 已存在，跳过")
            continue
        _hf_snapshot(repo, dest, log=log)
    for name, url in DIAR_FILES.items():
        if (DIAR_DIR / name).is_file() and (DIAR_DIR / name).stat().st_size > 100_000:
            log(f"说话人模型 {name} 已存在")
            continue
        _download_file(url, DIAR_DIR / name, log=log, label=name)


def install_all(cfg, full: bool = False, log=print, progress=None) -> None:
    log("开始安装缺失组件…")
    try:
        install_ffmpeg(cfg, log=log)
    except Exception as exc:  # noqa: BLE001
        log(f"FFmpeg 安装失败：{exc}")
    install_models(cfg, full=full, log=log)
    sysvlc = Path(r"C:\Program Files\VideoLAN\VLC")
    if not (Path(str(cfg.get("vlc_dir") or "")) / "libvlc.dll").is_file() and (sysvlc / "libvlc.dll").is_file():
        cfg.set("vlc_dir", str(sysvlc))
        cfg.save()
        log(f"检测到系统 VLC：{sysvlc}")
    log("安装检查完成")


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from app.store import Config
    cfg = Config()
    full = "--full" in sys.argv
    install_all(cfg, full=full, log=lambda s: print(s, flush=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
