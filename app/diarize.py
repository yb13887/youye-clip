"""离线说话人分离（sherpa-onnx，多人分轨）。"""
from __future__ import annotations

from pathlib import Path


def available(model_dir: Path) -> bool:
    return (Path(model_dir) / "segmentation.onnx").is_file() and \
           (Path(model_dir) / "embedding.onnx").is_file()


def diarize(wav: Path, model_dir: Path, num_speakers: int = -1,
            threshold: float = 0.5, progress=None) -> list[dict]:
    """返回 [{"start":s,"end":e,"speaker":k}]，k 从 0 开始。"""
    import sherpa_onnx

    model_dir = Path(model_dir)
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(model_dir / "segmentation.onnx")),
            num_threads=2,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(model_dir / "embedding.onnx"),
            num_threads=2,
        ),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=int(num_speakers), threshold=float(threshold)),
        min_duration_on=0.3,
        min_duration_off=0.3,
    )
    sd = sherpa_onnx.OfflineSpeakerDiarization(config)
    import wave
    with wave.open(str(wav), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    import numpy as np
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if progress:
        progress("说话人分离中…")
    result = sd.process(samples).sort_by_start_time()
    out = []
    for seg in result:
        out.append({"start": round(float(seg.start), 2),
                    "end": round(float(seg.end), 2),
                    "speaker": int(seg.speaker)})
    return out


def assign(segments: list[dict], turns: list[dict]) -> int:
    """按最长重叠把说话人贴到每句上，返回涉及的说话人数。"""
    speakers = set()
    for seg in segments:
        best, best_ov = None, 0.0
        for t in turns:
            ov = min(float(seg["end"]), t["end"]) - max(float(seg["start"]), t["start"])
            if ov > best_ov:
                best, best_ov = t["speaker"], ov
        if best is not None and best_ov > 0:
            seg["speaker"] = int(best)
            speakers.add(int(best))
    return len(speakers)
