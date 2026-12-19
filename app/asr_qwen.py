"""Qwen3-ASR 本地转写（0.6B + 强制对齐），输出逐句时间码。"""
from __future__ import annotations

import os
import wave
from pathlib import Path

# 显存碎片缓解（必须在 torch 初始化 CUDA 之前设置）
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

SENT_END = "。！？!?;；"


class QwenASR:
    def __init__(self, model_dir: Path, aligner_dir: Path | None = None,
                 device: str = "cuda:0", batch_size: int = 8,
                 aligner_device: str | None = None):
        self.model_dir = Path(model_dir)
        self.aligner_dir = Path(aligner_dir) if aligner_dir else None
        self.device = device
        self.aligner_device = aligner_device or device
        self.batch_size = batch_size
        self._model = None
        self._has_aligner = False
        self._total_gb = 0.0
        if device.startswith("cuda"):
            try:
                import torch
                if torch.cuda.is_available():
                    gpu_idx = int(device.split(":")[1]) if ":" in device else 0
                    total_gb = torch.cuda.get_device_properties(gpu_idx).total_memory / 1024 ** 3
                    self._total_gb = total_gb
                    # 8G 及以下：ASR + 对齐器同时驻留，batch 只能 1
                    if total_gb <= 7:
                        self.batch_size = 1
                    elif total_gb <= 9:
                        self.batch_size = 1
                    elif total_gb <= 12:
                        self.batch_size = min(self.batch_size, 2)
                    else:
                        self.batch_size = min(self.batch_size, 8)
            except Exception:  # noqa: BLE001
                pass

    def load(self, progress=None) -> None:
        import torch
        from qwen_asr import Qwen3ASRModel

        if progress:
            progress("加载 Qwen3-ASR 模型…")
        kwargs = dict(dtype=torch.bfloat16, device_map=self.device,
                      max_inference_batch_size=self.batch_size, max_new_tokens=1024)
        if self.aligner_dir and (self.aligner_dir / "model.safetensors").is_file():
            kwargs["forced_aligner"] = str(self.aligner_dir)
            self._has_aligner = True
            if (self.aligner_device != self.device
                    and self.aligner_device.startswith("cuda")):
                kwargs["forced_aligner_kwargs"] = dict(
                    dtype=torch.float16, device_map=self.aligner_device)
                if progress:
                    progress(f"双卡：ASR 在 {self.device}，对齐在 {self.aligner_device}")
            elif self.device.startswith("cuda") and 0 < self._total_gb <= 7:
                # 6G 卡：ASR 占 GPU，对齐器放 CPU，避免显存打满
                kwargs["forced_aligner_kwargs"] = dict(dtype=torch.float32, device_map="cpu")
                if progress:
                    progress("显存较小：对齐模型放 CPU 运行（仍保留词级时间码）")
            else:
                kwargs["forced_aligner_kwargs"] = dict(
                    dtype=torch.float16 if self.device.startswith("cuda") else torch.float32,
                    device_map=self.device)
        if self.aligner_dir is not None and not self._has_aligner and progress:
            progress("对齐模型文件缺失或未启用：本次字幕按句子计时")
        self._model = self._load_with_fallback(Qwen3ASRModel, kwargs, progress)

    def unload(self) -> None:
        """释放模型占用的显存（下次用再重新加载）。"""
        self._model = None
        self._has_aligner = False
        try:
            import gc
            import torch
            gc.collect()
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
        except Exception:  # noqa: BLE001
            pass

    def _load_with_fallback(self, cls, kwargs: dict, progress=None):
        """对齐模型放不下时自动降级：GPU → CPU → 干脆不要对齐。"""
        import torch

        def attempt(kw):
            return cls.from_pretrained(str(self.model_dir), **kw)

        try:
            return attempt(kwargs)
        except (RuntimeError, torch.cuda.OutOfMemoryError, ValueError) as exc:
            msg = str(exc).lower()
            if "out of memory" not in msg and "cuda" not in msg:
                raise
            torch.cuda.empty_cache()
            if progress:
                progress("对齐模型显存不足，改为在 CPU 上运行…")
            kw2 = dict(kwargs)
            if "forced_aligner" in kw2:
                kw2["forced_aligner_kwargs"] = dict(dtype=torch.float32, device_map="cpu")
            try:
                return attempt(kw2)
            except (RuntimeError, torch.cuda.OutOfMemoryError) as exc2:
                if "out of memory" not in str(exc2).lower():
                    raise
                torch.cuda.empty_cache()
                if progress:
                    progress("仍然不够，本次关闭词级对齐（字幕按句计时）")
                self._has_aligner = False
                kw3 = {k: v for k, v in kw2.items()
                       if k not in ("forced_aligner", "forced_aligner_kwargs")}
                return attempt(kw3)

    # ---------- 音频 ----------
    @staticmethod
    def read_wav(path: Path) -> tuple["object", int]:
        import numpy as np
        with wave.open(str(path), "rb") as wf:
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if sr != 16000:
            raise ValueError("需要 16k 单声道 wav")
        return audio, sr

    @staticmethod
    def speech_chunks(audio, max_seconds: float = 30.0) -> list[tuple[float, float]]:
        """VAD 切分并合并成不超过 max_seconds 的块。"""
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        ts = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=300))
        chunks: list[list[float]] = []
        for item in ts:
            a, b = item["start"] / 16000, item["end"] / 16000
            if chunks and b - chunks[-1][0] <= max_seconds:
                chunks[-1][1] = b
            else:
                chunks.append([a, b])
        return [(a, b) for a, b in chunks]

    # ---------- 转写 ----------
    def _infer(self, audios, context: str, language: str):
        """单次推理；显存不够就二分重试，最后给可操作的提示。"""
        import torch
        try:
            return self._model.transcribe(
                audio=audios, context=[context] * len(audios),
                language=[language] * len(audios),
                return_time_stamps=self._has_aligner)
        except (torch.cuda.OutOfMemoryError, RuntimeError) as exc:
            if "out of memory" not in str(exc).lower() and not isinstance(
                    exc, torch.cuda.OutOfMemoryError):
                raise
            torch.cuda.empty_cache()
            if len(audios) > 1:
                mid = len(audios) // 2
                return (self._infer(audios[:mid], context, language)
                        + self._infer(audios[mid:], context, language))
            raise RuntimeError(
                "显存不足：Qwen3-ASR 对齐模型装不下。到「设置 → 引擎」把设备改成 CPU，"
                "或关闭强制对齐后再试。")

    def transcribe(self, wav: Path, language: str = "Chinese", context: str = "",
                   progress=None) -> list[dict]:
        if self._model is None:
            self.load(progress)
        audio, sr = self.read_wav(wav)
        chunks = self.speech_chunks(audio)
        if not chunks:
            return []
        try:
            import torch
            torch.cuda.empty_cache()
        except Exception:  # noqa: BLE001
            pass

        segments: list[dict] = []
        total = len(chunks)
        for i in range(0, total, self.batch_size):
            batch = chunks[i:i + self.batch_size]
            audios = [(audio[int(a * sr):int(b * sr)], sr) for a, b in batch]
            results = self._infer(audios, context, language)
            for (a0, b0), res in zip(batch, results):
                made = self._to_segments(res, a0, b0 - a0)
                segments.extend(made)
                if not (getattr(res, "time_stamps", None) or []):
                    self._fallback_chunks = getattr(self, "_fallback_chunks", 0) + 1
            if progress:
                progress(f"Qwen3-ASR {min(i + self.batch_size, total)}/{total} 段")
        miss = getattr(self, "_fallback_chunks", 0)
        if miss and progress:
            progress(f"注意：{miss}/{total} 段没有词级时间码，已按字数估算（检查「对齐」是否开启）")
        return segments

    @staticmethod
    def _to_segments(result, offset: float, duration: float | None = None) -> list[dict]:
        items = getattr(result, "time_stamps", None) or []
        text = (getattr(result, "text", "") or "").strip()
        if not items:
            if not text:
                return []
            # 没有词级时间：按标点切句，再按字数把整段摊到真实时长上
            import re
            dur = max(0.5, float(duration or 3.0))
            parts = [x.strip() for x in re.split(r"(?<=[。！？!?；;])", text) if x.strip()]
            parts = parts or [text]
            total = sum(len(x) for x in parts) or 1
            out, cursor = [], offset
            for part in parts:
                share = dur * len(part) / total
                guess = max(1.0, len(part) * 0.30)
                step = min(share, max(guess, share * 0.6)) if share > 0 else guess
                out.append({"start": round(cursor, 2),
                            "end": round(min(offset + dur, cursor + step), 2),
                            "text": part})
                cursor += step
                if cursor >= offset + dur - 0.05:
                    break
            return out

        out: list[dict] = []
        buf: list[str] = []
        buf_words: list[dict] = []
        start = None
        last_end = None
        for it in items:
            t = (getattr(it, "text", "") or "")
            s = float(getattr(it, "start_time", 0) or 0) + offset
            e = float(getattr(it, "end_time", 0) or 0) + offset
            if start is None:
                start = s
            buf.append(t)
            buf_words.append({"word": t, "start": round(s, 2), "end": round(e, 2)})
            last_end = e
            time_up = (last_end - start) >= 3.5
            char_full = sum(len(x) for x in buf) >= 22
            if (t and t[-1] in SENT_END) or time_up or char_full:
                joined = "".join(buf).strip()
                if joined:
                    out.append({"start": round(start, 2), "end": round(last_end, 2),
                                "text": joined, "words": list(buf_words)})
                buf, buf_words, start = [], [], None
        if buf and start is not None:
            joined = "".join(buf).strip()
            if joined:
                out.append({"start": round(start, 2), "end": round(last_end, 2),
                            "text": joined, "words": list(buf_words)})
        return out
