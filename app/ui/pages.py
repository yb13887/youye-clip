"""五个页面：任务 / 候选 / 审核 / 发布 / 设置。"""
from __future__ import annotations

import json
import re
import os
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QFont, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox,
    QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton,
    QSlider, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from app import engine as eng
from app.fonts import FONT_DIR, all_choices
from app.regions import default_tid, subs_for, top_names
from app.llm import LLMError, SelectionClient
from app.store import Config
from app.ui.widgets import (Badge, CheckTable, ColorButton, DataTable, FlowLayout, LogView,
                            PortraitPreview, SubtitlePreview, TagInput, WheelGuard, muted)
from app.ui.transcript_dialog import TranscriptDialog
from app.vlc import VlcPlayer

MODE_LABELS = [("hybrid", "混合（弹幕+台词）"), ("danmaku", "弹幕为主"),
               ("text", "仅转写"), ("llm", "仅语义（API）")]


def _human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}GB"


class BasePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cfg: Config = win.cfg
        self.engine: eng.Engine = win.engine
        self.project: dict | None = None

    def on_project(self, project: dict | None) -> None:
        self.project = project


# ---------------------------------------------------------------- 任务
class TaskPage(BasePage):
    def __init__(self, win):
        super().__init__(win)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)

        top = QHBoxLayout()
        self.root_edit = QLineEdit(self.cfg.get("recording_root"))
        b1 = QPushButton("浏览…")
        b1.clicked.connect(self._pick_root)
        self.open_last_chk = QCheckBox("启动时自动打开上次工程")
        self.open_last_chk.setChecked(bool(self.cfg.get("open_last_on_start")))
        self.open_last_chk.toggled.connect(self._toggle_open_last)
        self.btn_open_last = QPushButton("打开上次工程")
        self.btn_open_last.setToolTip("打开上次分析的工程（不是自动，手动点）")
        self.btn_open_last.clicked.connect(self._open_last_manual)
        self.btn_free = QPushButton("释放显存")
        self.btn_free.setToolTip("卸载已加载的 ASR / Whisper 模型，释放显卡和内存")
        self.btn_free.clicked.connect(self._free_models)
        self.btn_scan = QPushButton("扫描录播")
        self.btn_scan.clicked.connect(self.scan)
        self.btn_open = QPushButton("打开工程…")
        self.btn_open.clicked.connect(self.open_project)
        top.addWidget(QLabel("录播目录"))
        top.addWidget(self.root_edit, 1)
        top.addWidget(b1)
        top.addWidget(self.open_last_chk)
        top.addWidget(self.btn_open_last)
        top.addWidget(self.btn_free)
        top.addWidget(self.btn_scan)
        top.addWidget(self.btn_open)
        lay.addLayout(top)

        self.table = DataTable(["文件", "时长", "弹幕", "大小", "目录"])
        self.table.setColumnWidth(0, 340)
        self.table.setColumnWidth(1, 80)
        self.table.setColumnWidth(2, 56)
        self.table.setColumnWidth(3, 86)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.doubleClicked.connect(lambda _: self.analyze())
        lay.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        self.out_edit = QLineEdit(str(self.cfg.get("output_root")))
        b2 = QPushButton("…")
        b2.setFixedWidth(32)
        b2.clicked.connect(self._pick_out)
        self.top_spin = QSpinBox()
        self.top_spin.setRange(1, 60)
        self.top_spin.setValue(int(self.cfg.get("top_n")))
        self.mode_box = QComboBox()
        for key, label in MODE_LABELS[:3]:
            self.mode_box.addItem(label, key)
        self.btn_analyze = QPushButton("开始分析")
        self.btn_analyze.setObjectName("Primary")
        self.btn_analyze.clicked.connect(self.analyze)
        bottom.addWidget(QLabel("输出目录"))
        bottom.addWidget(self.out_edit, 1)
        bottom.addWidget(b2)
        bottom.addWidget(QLabel("候选数"))
        bottom.addWidget(self.top_spin)
        bottom.addWidget(self.mode_box)
        bottom.addSpacing(10)
        bottom.addWidget(self.btn_analyze)
        lay.addLayout(bottom)

        self.files: list[dict] = []
        self._qwen = None
        self.hint = muted("扫描后双击任意一行开始分析；有同名 .xml 会自动使用弹幕。")
        lay.addWidget(self.hint)

    def open_project(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "打开已有工程", self.out_edit.text(),
                                           "工程文件 (*.json)")
        if not f:
            return
        try:
            project = json.loads(Path(f).read_text(encoding="utf-8-sig"))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "读取失败", str(exc))
            return
        self.win.set_project(project)
        self.cfg.set("last_project", f)
        self.cfg.save()
        self.win.goto(1)
        self.win.log(f"打开工程：{f}")

    def _pick_root(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择录播目录", self.root_edit.text())
        if d:
            self.root_edit.setText(d)

    def _pick_out(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择输出目录", self.out_edit.text())
        if d:
            self.out_edit.setText(d)

    def scan(self) -> None:
        root = Path(self.root_edit.text()).expanduser()
        if not root.is_dir():
            QMessageBox.warning(self, "路径无效", f"目录不存在：{root}")
            return
        self.cfg.set("recording_root", str(root))
        self.cfg.save()

        def work(log, progress):
            files = self.engine.scan(root)
            out = []
            for i, f in enumerate(files):
                progress(f"探测 {i + 1}/{len(files)}：{f['name'][:30]}")
                f["duration"] = self.engine.probe(Path(f["path"]))
                out.append(f)
            return out

        self.btn_scan.setEnabled(False)
        self.win.run_job(work, on_ok=self._scanned,
                         on_fail=lambda m: self.btn_scan.setEnabled(True),
                         label="扫描录播…")

    def _scanned(self, files: list[dict]) -> None:
        self.btn_scan.setEnabled(True)
        self.files = files
        self.table.set_rows([
            [f["name"], eng.fmt_ts(f["duration"]), "✓" if f["danmaku"] else "—",
             _human_size(f["size"]), f["folder"]]
            for f in files
        ])
        self.table.selectRow(0) if files else None
        self.win.log(f"扫描完成：{len(files)} 个视频")

    def _qwen_model_dir(self) -> Path:
        size = str(self.cfg.get("asr_model_size") or "0.6b")
        if size == "1.7b":
            big = Path(__file__).resolve().parents[2] / "models" / "qwen3-asr-1.7b"
            if big.is_dir():
                return big
        return Path(str(self.cfg.get("qwen_asr_dir")))

    def _qwen_devices(self) -> tuple[str, str | None]:
        dev = self._asr_device()
        a_dev = "cuda:1" if dev == "dual" else None
        if a_dev is None and dev.startswith("cuda") and \
                str(self.cfg.get("asr_model_size")) == "1.7b":
            try:
                import torch
                if torch.cuda.device_count() > 1:
                    a_dev = "cuda:1"
            except Exception:  # noqa: BLE001
                pass
        return ("cuda:0" if dev == "dual" else dev), a_dev

    def _asr_device(self) -> str:
        dev = str(self.cfg.get("asr_device") or "auto")
        if dev in ("auto", "cuda"):
            return "cuda:0"
        return dev if dev != "dual" else "cuda:0"

    def analyze(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self.files):
            QMessageBox.information(self, "先选一个视频", "在表格里点一行再分析。")
            return
        meta = self.files[row]
        video = Path(meta["path"])
        out_dir = Path(self.out_edit.text()).expanduser() / video.stem
        out_dir.mkdir(parents=True, exist_ok=True)
        mode = self.mode_box.currentData()
        top_n = self.top_spin.value()
        device = str(self.cfg.get("asr_device"))

        def work(log, progress):
            t0 = time.time()
            duration = meta.get("duration") or self.engine.probe(video)
            log(f"素材：{video.name}  时长 {eng.fmt_ts(duration)}")
            items = []
            if meta.get("danmaku"):
                log("解析弹幕…")
                items = self.engine.load_danmaku(Path(meta["danmaku"]))
                log(f"弹幕 {len(items)} 条")
                if getattr(self.engine, "danmaku_fallback", False):
                    log("提示：弹幕文件不完整（结尾被截断或含非法字符），已尽量解析")

            segments = []
            if mode != "danmaku":
                rules = list(self.cfg.get("hotword_rules") or [])
                hot = eng.hotword_words(rules) or [str(w) for w in (self.cfg.get("hotwords") or [])]
                if str(self.cfg.get("asr_engine")) == "qwen3":
                    log("开始转写（Qwen3-ASR 本地）…")
                    self.engine.extract_audio(video, out_dir / "audio.wav")
                    model_dir = self._qwen_model_dir()
                    dev, a_dev = self._qwen_devices()
                    sig = (str(model_dir), dev, str(a_dev),
                           self.cfg.get("qwen_aligner") is not False)
                    if self._qwen is not None and getattr(self, "_qwen_sig", None) != sig:
                        try:
                            self._qwen.unload()
                        except Exception:  # noqa: BLE001
                            pass
                        self._qwen = None
                    if self._qwen is None:
                        from app.asr_qwen import QwenASR
                        aligner_on = self.cfg.get("qwen_aligner") is not False
                        aligner = (Path(str(self.cfg.get("qwen_aligner_dir")))
                                   if aligner_on else None)
                        log(f"Qwen3-ASR 模型：{model_dir.name}"
                            + (f"，对齐在 {a_dev}" if a_dev else ""))
                        self._qwen = QwenASR(model_dir, aligner, device=dev,
                                             batch_size=4, aligner_device=a_dev)
                        self._qwen_sig = sig
                        self._qwen.load(progress=progress)
                    segments = self._qwen.transcribe(out_dir / "audio.wav", language="Chinese",
                                                     context="、".join(hot), progress=progress)
                else:
                    log("开始转写（Whisper，GPU 可加速）…")
                    segments = self.engine.transcribe(video, out_dir / "audio.wav",
                                                     device=device,
                                                     language=str(self.cfg.get("language")),
                                                     progress=progress,
                                                     hotwords=hot)
                eng.apply_hotword_rules(segments, rules)
                log(f"转写完成：{len(segments)} 句")
                (out_dir / "transcript.json").write_text(
                    json.dumps(segments, ensure_ascii=False, indent=1), encoding="utf-8")

            if mode == "text":
                cands = eng.text_candidates(segments, duration, top_n)
            elif mode == "danmaku" or not segments:
                cands = eng.danmaku_candidates(duration, items, top_n)
            else:
                dense, energy = eng.danmaku_series(duration, items) if items else ([], [])
                n = max(1, int(duration) + 1)
                zt = eng.zscore(eng.smooth(eng.text_scores(segments), 12))
                if dense:
                    zd, ze = eng.zscore(dense), eng.zscore(energy)
                    score = [0.4 * a + 0.2 * b + 0.4 * c for a, b, c in zip(zd, ze, zt)]
                else:
                    score = zt
                cands = eng._finalize(eng._cands(segments, zt, eng._groups(
                    segments, zt, max(1.5, max(zt) * 0.35)), duration), top_n)
                if not cands:
                    cands = eng.text_candidates(segments, duration, top_n)

            min_dur = float(self.cfg.get("cand_min_seconds") or 0)
            dropped = eng.drop_short(cands, min_dur)
            if dropped:
                log(f"丢弃 {dropped} 条短于 {min_dur:.0f} 秒的候选")

            carried, backup = carry_over_previous(out_dir, cands)
            if backup is not None:
                log(f"已备份上次工程：history/{backup.name}")
            if carried:
                log(f"保留上次候选 {carried} 条（未与新结果重叠的部分）")

            for c in cands:
                c["top_danmaku"] = eng.top_danmaku(items, c["start"], c["end"], 4)
                c["transcript"] = eng.transcript_in(segments, c["start"], c["end"], 160)
                c.setdefault("source", "local")

            # 自动语义选片：分析完直接带上金句/类型/标题
            if (segments and self.cfg.api_key
                    and bool(self.cfg.get("auto_semantic"))):
                from app import profile as prof_mod
                from app.llm import SelectionClient
                profile = prof_mod.active(self.cfg)
                try:
                    log("语义选片（自动）…")
                    client = SelectionClient(
                        str(self.cfg.get("llm_base_url")), self.cfg.api_key,
                        str(self.cfg.get("llm_model")),
                        concurrency=int(self.cfg.get("llm_concurrency")),
                        temperature=float(self.cfg.get("llm_temperature")))
                    clips, usage = client.select(
                        segments, duration,
                        chunk_minutes=int(self.cfg.get("llm_chunk_minutes")),
                        min_score=float(self.cfg.get("llm_min_score")),
                        progress=progress, profile=profile)
                    added = merge_llm_clips(cands, clips, segments)
                    client.refine_short(cands, segments, progress=progress)
                    eng.snap_candidates(cands, segments)
                    eng.drop_short(cands, min_dur)
                    for c in cands:
                        if c.get("extended"):
                            c["transcript"] = eng.transcript_in(
                                segments, c["start"], c["end"], 160)
                            c["top_danmaku"] = eng.top_danmaku(items, c["start"], c["end"], 4)
                    rank_candidates(cands, profile)
                    log(f"语义选片完成：新增 {added} 条，{usage.summary()}")
                except Exception as exc:  # noqa: BLE001
                    log(f"语义选片失败，保留本地候选：{exc}")
            else:
                from app import profile as prof_mod
                eng.snap_candidates(cands, segments)
                rank_candidates(cands, prof_mod.active(self.cfg))

            project = {
                "video": str(video), "danmaku": meta.get("danmaku", ""),
                "duration": round(duration, 1), "mode": mode,
                "danmaku_count": len(items), "segments": segments,
                "candidates": cands, "out": str(out_dir),
                "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            (out_dir / "project.json").write_text(
                json.dumps(project, ensure_ascii=False, indent=1), encoding="utf-8")
            log(f"完成：{len(cands)} 个候选，用时 {time.time() - t0:.0f}s")
            return project

        self.win.run_job(work, on_ok=self._done, label="分析中…")

    def _done(self, project: dict) -> None:
        self._release_models()
        self.win.set_project(project)
        self.win.goto(1)

    def _free_models(self) -> None:
        self._release_models()
        self.win.log("模型已卸载，显存已释放")

    def _toggle_open_last(self, value: bool) -> None:
        self.cfg.set("open_last_on_start", bool(value))
        self.cfg.save()

    def _open_last_manual(self) -> None:
        path = str(self.cfg.get("last_project") or "")
        if not path or not Path(path).is_file():
            QMessageBox.information(self, "没有记录", "还没有打开过工程，或者上次的工程已被删除。")
            return
        try:
            project = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "打开失败", str(exc))
            return
        self.win.set_project(project)
        self.win.goto(1)
        self.win.log(f"打开上次工程：{Path(path).parent.name}")

    def _release_models(self) -> None:
        freed = []
        if getattr(self, "_qwen", None) is not None:
            self._qwen.unload()
            self._qwen = None
            freed.append("Qwen3-ASR")
        try:
            self.engine.unload()
            freed.append("Whisper")
        except Exception:  # noqa: BLE001
            pass
        if freed:
            self.win.log("已释放模型显存：" + "、".join(freed))


# ---------------------------------------------------------------- 候选
def carry_over_previous(out_dir: Path, cands: list[dict], keep: int = 5) -> tuple[int, Path | None]:
    """重新分析前，把上一次的工程备份，并把旧候选并回来（保留手改的标题/金句）。"""
    import shutil
    old_path = Path(out_dir) / "project.json"
    if not old_path.is_file():
        return 0, None
    try:
        old = json.loads(old_path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return 0, None
    hist = Path(out_dir) / "history"
    hist.mkdir(parents=True, exist_ok=True)
    backup = hist / f"project-{time.strftime('%Y%m%d-%H%M%S')}.json"
    try:
        shutil.copy2(old_path, backup)
        for stale in sorted(hist.glob("project-*.json"))[:-keep]:
            stale.unlink(missing_ok=True)
    except OSError:
        backup = None

    carried = 0
    for c in old.get("candidates") or []:
        try:
            start, end = float(c["start"]), float(c["end"])
        except (KeyError, TypeError, ValueError):
            continue
        hit = next((n for n in cands
                    if min(end, float(n["end"])) - max(start, float(n["start"])) > 1.0), None)
        if hit is not None:
            for key in ("title", "quote", "hook_type", "hook_score", "reason"):
                if c.get(key) and not hit.get(key):
                    hit[key] = c[key]
            continue
        item = dict(c)
        item.setdefault("source", "saved")
        item["carried"] = True
        cands.append(item)
        carried += 1
    return carried, backup


def merge_llm_clips(existing: list[dict], clips: list[dict], segments: list[dict]) -> int:
    """把 LLM 片段合进候选：重叠的补齐字段，不重复添加。返回新增数。"""
    added = 0
    for c in clips:
        hit = next((e for e in existing
                    if min(c["end"], e["end"]) - max(c["start"], e["start"]) > 0), None)
        if hit is not None:
            for key in ("quote", "hook_type", "hook_score", "title", "reason"):
                if c.get(key):
                    hit[key] = c[key]
            hit["source"] = "llm"
            continue
        c.update({
            "duration": round(c["end"] - c["start"], 1),
            "peak": round(float(c.get("score") or 0) / 10, 2),
            "top_danmaku": [],
            "transcript": eng.transcript_in(segments, c["start"], c["end"], 160),
            "source": "llm",
        })
        existing.append(c)
        added += 1
    return added


def fill_missing_hooks(cands: list[dict], profile: dict) -> None:
    """本地候选没被 LLM 选中时，用关键词从台词里挑一句当金句，避免表里空白。"""
    import re as _re
    kws = list(profile.get("hook_keywords") or [])
    for c in cands:
        if (c.get("quote") or "").strip() and (c.get("hook_type") or "").strip():
            continue
        text = str(c.get("transcript") or "")
        parts = [x.strip() for x in _re.split(r"[，。！？,.!?；;]", text) if x.strip()]
        if not parts:
            continue
        def score(part: str) -> float:
            hits = sum(part.count(k) for k in kws)
            return hits * 3 + (1.0 if 6 <= len(part) <= 28 else 0.0)
        best = max(parts, key=score)
        if not (c.get("quote") or "").strip():
            c["quote"] = best[:30]
        if not (c.get("hook_type") or "").strip():
            c["hook_type"] = "其他"
        if not c.get("hook_score"):
            c["hook_score"] = max(6.0, float(c.get("score") or 6))


def rank_candidates(cands: list[dict], profile: dict) -> None:
    from app import profile as prof
    fill_missing_hooks(cands, profile)
    for c in cands:
        c["rank"] = prof.rank(c, profile)
    cands.sort(key=lambda x: (-x.get("rank", 0), x["start"]))
    for i, c in enumerate(cands, 1):
        c["id"] = i


def _rate_limited(text: str) -> tuple[bool, str]:
    """识别 B 站的两种限流：601 上传过快 / 21566 投稿过于频繁。"""
    if "code: 601" in text or "上传视频过快" in text:
        return True, "上传通道限流（601）"
    if "21566" in text or "投稿过于频繁" in text:
        return True, "投稿提交过于频繁（21566）"
    return False, ""


def prof_rank(candidate: dict, profile: dict) -> float:
    from app import profile as prof
    return prof.rank(candidate, profile)


class CandidatesPage(BasePage):
    def __init__(self, win):
        super().__init__(win)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)

        self.summary = QHBoxLayout()
        self.labels: dict[str, QLabel] = {}
        for key, name in (("video", "素材"), ("duration", "时长"), ("danmaku", "弹幕"),
                          ("cands", "候选"), ("mode", "模式"), ("cost", "API")):
            box = QVBoxLayout()
            box.setSpacing(2)
            cap = muted(name, 11)
            val = QLabel("—")
            val.setStyleSheet("font-size:15px; font-weight:600;")
            val.setMinimumWidth(76)
            box.addWidget(cap)
            box.addWidget(val)
            self.labels[key] = val
            self.summary.addLayout(box)
        self.summary.addStretch(1)
        lay.addLayout(self.summary)

        bar = QHBoxLayout()
        self.type_filter = QComboBox()
        self.type_filter.addItem("全部类型", "")
        self.type_filter.currentIndexChanged.connect(lambda _=0: self.refresh())
        bar.addWidget(QLabel("类型"))
        bar.addWidget(self.type_filter)
        b_all = QPushButton("全选")
        b_all.clicked.connect(lambda: self.table.set_all(True))
        b_none = QPushButton("清空")
        b_none.clicked.connect(lambda: self.table.set_all(False))
        self.btn_llm = QPushButton("语义选片（API）")
        self.btn_llm.clicked.connect(self.semantic)
        self.btn_star = QPushButton("加星所选")
        self.btn_star.setToolTip("标记质量好的候选；同类内容以后会加权")
        self.btn_star.clicked.connect(self.star_selected)
        self.btn_delete = QPushButton("删除所选")
        self.btn_delete.setToolTip("勾选不想要的候选删除；删除记录会用来避免以后生成类似的")
        self.btn_delete.clicked.connect(self.delete_selected)
        self.btn_clear_cuts = QPushButton("清除删除标记")
        self.btn_clear_cuts.setToolTip("清空这场工程里记录的视频剪切区间（改台词时误剪的用这个）")
        self.btn_clear_cuts.clicked.connect(self.clear_cuts)
        self.btn_diar = QPushButton("说话人分离")
        self.btn_diar.setToolTip("区分多人对话，按说话人给字幕上色/加名前缀")
        self.btn_diar.clicked.connect(self.diarize_all)
        self.btn_proof = QPushButton("AI 校对整场")
        self.btn_proof.setToolTip("把整场台词交给 DeepSeek 只改错别字（不改语义）")
        self.btn_proof.clicked.connect(self.proofread_all)
        self.btn_rescore = QPushButton("重算候选")
        self.btn_rescore.clicked.connect(self.rescore)
        self.btn_cut = QPushButton("生成切片")
        self.btn_cut.setObjectName("Primary")
        self.btn_cut.clicked.connect(self.make_clips)
        bar.addWidget(b_all)
        bar.addWidget(b_none)
        bar.addStretch(1)
        bar.addWidget(self.btn_star)
        bar.addWidget(self.btn_delete)
        bar.addWidget(self.btn_clear_cuts)
        bar.addWidget(self.btn_diar)
        bar.addWidget(self.btn_proof)
        bar.addWidget(self.btn_llm)
        bar.addWidget(self.btn_rescore)
        bar.addWidget(self.btn_cut)
        lay.addLayout(bar)

        self.table = CheckTable(["", "#", "起", "止", "时长", "评分", "类型", "金句", "台词", "标题"])
        self.table.doubleClicked.connect(self._on_double_click)
        for col, width in ((0, 30), (1, 34), (2, 62), (3, 62), (4, 48), (5, 46), (6, 50), (7, 190), (9, 170)):
            self.table.setColumnWidth(col, width)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(8, QHeaderView.Stretch)
        head.setSectionResizeMode(7, QHeaderView.Interactive)
        lay.addWidget(self.table, 1)

        self.empty = muted("还没有候选。先去「任务」分析一场录播。")
        lay.addWidget(self.empty)

        self.cand_list: list[dict] = []
        self.rows_visible: list[dict] = []

    def _set_summary(self, key: str, text: str, width: int = 190) -> None:
        from PySide6.QtGui import QFont, QPixmap, QFontMetrics
        lab = self.labels[key]
        fm = QFontMetrics(lab.font())
        lab.setText(fm.elidedText(text, Qt.ElideMiddle, width))
        lab.setToolTip(text)

    # ---------- 数据 ----------
    def _spk_prefix(self, project: dict, cand: dict) -> str:
        speakers = project.get("speakers") or {}
        if not speakers:
            return ""
        start, end = cand.get("start"), cand.get("end")
        if start is None:
            return ""
        counts = {}
        for seg in project.get("segments") or []:
            spk = seg.get("speaker")
            if spk is None:
                continue
            ov = min(float(end), seg["end"]) - max(float(start), seg["start"])
            if ov > 0:
                counts[spk] = counts.get(spk, 0) + ov
        if not counts:
            return ""
        top = max(counts, key=counts.get)
        info = speakers.get(int(top)) or {}
        return f"[{info.get('name') or ('说话人' + str(int(top) + 1))}] "

    def on_project(self, project: dict | None) -> None:
        super().on_project(project)
        self.refresh()

    def refresh(self) -> None:
        p = self.project
        if not p:
            self.table.clear_rows()
            self.empty.show()
            return
        self._set_summary("video", Path(p["video"]).name, 230)
        self._set_summary("duration", eng.fmt_ts(p.get("duration", 0)), 110)
        self._set_summary("danmaku", str(p.get("danmaku_count", 0)), 70)
        self._set_summary("cands", str(len(p.get("candidates") or [])), 70)
        label = dict(MODE_LABELS).get(p.get("mode"), p.get("mode", "—"))
        self._set_summary("mode", label, 150)

        self.cand_list = p.get("candidates") or []
        kinds = sorted({str(c.get("hook_type") or "") for c in self.cand_list} - {""})
        current = self.type_filter.currentData() or ""
        if self.type_filter.count() - 1 != len(kinds):
            self.type_filter.blockSignals(True)
            self.type_filter.clear()
            self.type_filter.addItem("全部类型", "")
            for k in kinds:
                self.type_filter.addItem(k, k)
            idx = self.type_filter.findData(current)
            self.type_filter.setCurrentIndex(max(0, idx))
            self.type_filter.blockSignals(False)
        want = self.type_filter.currentData() or ""
        rows = [c for c in self.cand_list if not want or str(c.get("hook_type") or "") == want]
        self.rows_visible = rows
        self.table.clear_rows()
        for c in rows:
            self.table.add_row([
                str(c.get("id", "")),
                f"{c['start']:.1f}",
                f"{c['end']:.1f}",
                f"{c.get('duration', c['end'] - c['start']):.0f}s",
                f"{c.get('rank', c.get('score', 0)) * 10:.1f}",
                ("★ " + str(c.get("hook_type") or "")) if c.get("starred") else (c.get("hook_type") or "—"),
                c.get("quote") or "—",
                self._spk_prefix(p, c) + (c.get("transcript") or "—"),
                c.get("title") or "",
            ], editable={9: "title"})
            row = self.table.rowCount() - 1
            tip_parts = []
            if c.get("quote"):
                tip_parts.append(f"金句：{c['quote']}")
            if c.get("transcript"):
                tip_parts.append(f"台词：{c['transcript']}")
            if c.get("reason"):
                tip_parts.append(f"理由：{c['reason']}")
            tip = "\n".join(tip_parts)
            if tip:
                for col in range(self.table.columnCount()):
                    item = self.table.item(row, col)
                    if item:
                        item.setToolTip(tip)
        self.empty.setVisible(not self.cand_list)

    def _on_double_click(self, index) -> None:
        if index.column() not in (7, 8):
            return
        self.edit_transcript(index.row())

    def edit_transcript(self, row: int) -> None:
        p = self.project
        rows = self.rows_visible or self.cand_list
        if not p or row < 0 or row >= len(rows):
            return
        c = rows[row]
        segments = p.get("segments") or []
        segs = [s for s in segments if s["end"] > c["start"] and s["start"] < c["end"]]
        old_text = "".join(s["text"] for s in segs)
        dlg = TranscriptDialog(f"#{c.get('id', row + 1)} 台词", 
                               f"{eng.fmt_ts(c['start'])} - {eng.fmt_ts(c['end'])}",
                               old_text, self)
        if not dlg.exec():
            return
        new_text = dlg.text()
        if not new_text or new_text == old_text:
            return

        removed: list = []
        changed = eng.replace_range_text(segments, c["start"], c["end"], new_text, removed)
        c["transcript"] = new_text
        c["text_edited"] = True

        # 学习纠错：同一个误写被改两次以上就进热词表
        corrections = dict(self.cfg.get("corrections") or {})
        pairs = eng.learn_corrections(old_text, new_text, corrections)
        self.cfg.set("corrections", corrections)
        rules = list(self.cfg.get("hotword_rules") or [])
        learned = []
        for old, new, count in pairs:
            if count >= 2:
                if eng.add_hotword_rule(rules, new, old):
                    learned.append(f"{old}→{new}")
        if learned:
            self.cfg.set("hotword_rules", rules)
            self.win.log(f"已加入热词表：{'、'.join(learned)}")
        self.cfg.save()

        removed = [(a, b) for a, b in removed if b - a >= 0.8]
        if removed and sum(b - a for a, b in removed) < 3.0:
            # 改错别字这种小改动：只更新字幕，不打扰、不动视频
            removed = []
        if removed:
            secs = sum(b - a for a, b in removed)
            ask = QMessageBox.question(
                self, "同时剪掉视频？",
                f"你删掉了约 {secs:.1f} 秒台词。\n\n"
                f"「Yes」= 生成切片时把这段视频也剪掉\n"
                f"「No」= 只删字幕，视频保留（推荐，改错别字时用这个）",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ask == QMessageBox.Yes:
                cuts = list(p.get("cut_ranges") or [])
                for a, b in removed:
                    cuts.append([round(a, 2), round(b, 2)])
                cuts.sort()
                merged: list[list[float]] = []
                for a, b in cuts:
                    if merged and a <= merged[-1][1] + 0.05:
                        merged[-1][1] = max(merged[-1][1], b)
                    else:
                        merged.append([a, b])
                p["cut_ranges"] = merged
                self.win.log(f"已标记剪掉 {len(removed)} 段（{secs:.1f}s）视频")
            else:
                self.win.log(f"只改了字幕（{secs:.1f}s），视频不剪")

        self._save()
        self.refresh()
        self.win.sync_views()
        self.win.log(f"台词已更新（{changed} 句），{eng.fmt_ts(c['start'])} 附近")

    def _save(self) -> None:
        p = self.project
        if not p:
            return
        out = Path(p.get("out") or "")
        if not out:
            return
        (out / "project.json").write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")

    def _collect_titles(self) -> None:
        for i, c in enumerate(self.rows_visible or self.cand_list):
            item = self.table.item(i, 9)
            if item:
                c["title"] = item.text().strip()

    def _profile(self) -> dict:
        from app import profile as prof
        return prof.active(self.cfg)

    # ---------- 语义选片 ----------
    def star_selected(self) -> None:
        p = self.project
        if not p:
            return
        rows = self.table.checked_rows()
        source = self.rows_visible or self.cand_list
        picks = [source[i] for i in rows if 0 <= i < len(source)]
        if not picks:
            QMessageBox.information(self, "先勾选", "勾选要加星的候选。")
            return

        import time as _t
        starred = list(self.cfg.get("starred_candidates") or [])
        for c in picks:
            c["starred"] = True
            c["starred_at"] = int(_t.time())
            starred.append({
                "quote": str(c.get("quote") or "")[:80],
                "title": str(c.get("title") or "")[:60],
                "hook_type": str(c.get("hook_type") or ""),
                "score": c.get("rank") or c.get("score") or 0,
                "duration": c.get("duration") or 0,
                "at": int(_t.time()),
            })
        starred = starred[-300:]
        self.cfg.set("starred_candidates", starred)

        # 提取短语 + 类型，写进画像的 liked / gold_examples
        from collections import Counter
        kinds = Counter(s["hook_type"] for s in starred if s.get("hook_type"))
        phrases = []
        for s in starred[-40:]:
            q = (s.get("quote") or "").strip()
            if 4 <= len(q) <= 24:
                phrases.append(q)
        liked = list(dict.fromkeys((self.cfg.get("liked_phrases") or []) + phrases))[-30:]
        self.cfg.set("liked_phrases", liked)

        from app import profile as prof
        profiles = prof.load(self.cfg)
        name = str(self.cfg.get("active_profile") or "")
        gold = [f"{s.get('quote') or s.get('title')}（{s.get('hook_type') or '高光'}）"
                for s in starred[-5:] if (s.get("quote") or s.get("title"))]
        for pr in profiles:
            if pr["name"] == name or not name:
                hook = list(dict.fromkeys(list(pr.get("hook_keywords") or [])
                                            + [k for k, _ in kinds.most_common(3)]))
                pr["hook_keywords"] = hook[:12]
                pr["liked"] = list(dict.fromkeys(list(pr.get("liked") or []) + phrases[-8:]))[:30]
                pr["gold_examples"] = gold
                name = pr["name"]
                break
        prof.save(self.cfg, profiles, name or "默认")
        self.cfg.save()

        self._save()
        self.refresh()
        self.win.sync_views()
        top = "、".join(f"{k}×{v}" for k, v in kinds.most_common(3)) or "未标注类型"
        self.win.log(f"已加星 {len(picks)} 条；高质量特征：{top}，累计样本 {len(starred)} 条")

    def clear_cuts(self) -> None:
        p = self.project
        if not p:
            return
        cuts = p.get("cut_ranges") or []
        if not cuts:
            QMessageBox.information(self, "没有标记", "这场工程没有记录任何视频剪切区间。")
            return
        total = sum(b - a for a, b in cuts)
        if QMessageBox.question(
                self, "清除删除标记",
                f"当前有 {len(cuts)} 段视频会被剪掉，共 {total:.1f} 秒。\n\n"
                f"清除后重新生成切片，视频会恢复完整。继续吗？") != QMessageBox.Yes:
            return
        p["cut_ranges"] = []
        self._save()
        self.win.log(f"已清除 {len(cuts)} 段删除标记")

    def delete_selected(self) -> None:
        p = self.project
        if not p:
            return
        rows = self.table.checked_rows()
        source = self.rows_visible or self.cand_list
        picks = [source[i] for i in rows if 0 <= i < len(source)]
        if not picks:
            QMessageBox.information(self, "先勾选", "勾选要删除的候选。")
            return
        if QMessageBox.question(
                self, "删除候选",
                f"删除选中的 {len(picks)} 条候选？\n删除记录会用来避免以后再生成类似的片段。"
        ) != QMessageBox.Yes:
            return

        keep = [c for c in (p.get("candidates") or []) if all(c is not x for x in picks)]
        p["candidates"] = keep

        rejected = list(self.cfg.get("rejected_candidates") or [])
        import time as _t
        for c in picks:
            rejected.append({
                "quote": str(c.get("quote") or "")[:80],
                "title": str(c.get("title") or "")[:60],
                "hook_type": str(c.get("hook_type") or ""),
                "score": c.get("rank") or c.get("score") or 0,
                "duration": c.get("duration") or 0,
                "at": int(_t.time()),
            })
        rejected = rejected[-300:]
        self.cfg.set("rejected_candidates", rejected)

        # 本地总结：类型频次 + 典型句子 → 画像的 avoid
        from collections import Counter
        kinds = Counter(r["hook_type"] for r in rejected if r.get("hook_type"))
        phrases = []
        for r in rejected[-40:]:
            q = (r.get("quote") or "").strip()
            if len(q) >= 4:
                phrases.append(q[:10])
        avoid = list(dict.fromkeys((self.cfg.get("avoid_phrases") or []) + phrases))[-30:]
        self.cfg.set("avoid_phrases", avoid)

        from app import profile as prof
        profiles = prof.load(self.cfg)
        name = str(self.cfg.get("active_profile") or "")
        for pr in profiles:
            if pr["name"] == name or not name:
                pr["avoid"] = list(dict.fromkeys(
                    list(pr.get("avoid") or []) + [k for k, _ in kinds.most_common(3)] + phrases[-8:]))[:30]
                name = pr["name"]
                break
        prof.save(self.cfg, profiles, name or "默认")
        self.cfg.save()

        self._save()
        self.refresh()
        self.win.sync_views()
        top = "、".join(f"{k}×{v}" for k, v in kinds.most_common(3)) or "无明显类型"
        self.win.log(f"已删除 {len(picks)} 条候选；总结：常见类型 {top}，"
                     f"共记录 {len(rejected)} 条删除样本")

    def diarize_all(self) -> None:
        from app import diarize as dz
        p = self.project
        if not p:
            QMessageBox.information(self, "没有工程", "先分析一场录播。")
            return
        segments = p.get("segments") or []
        if not segments:
            QMessageBox.warning(self, "没有台词", "这场没有转写内容。")
            return
        model_dir = Path(__file__).resolve().parents[2] / "models" / "diarization"
        if not dz.available(model_dir):
            QMessageBox.warning(self, "缺少模型", f"没有找到说话人模型：{model_dir}")
            return
        out_dir = Path(p["out"])
        video = Path(str(p.get("video") or ""))
        wav = out_dir / "audio.wav"
        count = int(self.cfg.get("speaker_count") or 0)
        thr = float(self.cfg.get("speaker_threshold") or 0.7)

        def work(log, progress):
            w = wav
            if not w.is_file():
                log("提取音频…")
                self.engine.extract_audio(video, w)
            turns = dz.diarize(w, model_dir,
                               num_speakers=(count if count > 0 else -1),
                               threshold=thr, progress=progress)
            n = dz.assign(segments, turns)
            log(f"说话人分离完成：{len(turns)} 段，{n} 个说话人")
            return n

        self.btn_diar.setEnabled(False)

        def done(n: int) -> None:
            self.btn_diar.setEnabled(True)
            palette = ["#D98C8C", "#8FA9C2", "#9DBF9E", "#E0B67F", "#B39BC8", "#7FB3AA"]
            speakers = {}
            for i in range(max(1, int(n))):
                speakers[i] = {"name": f"说话人{i + 1}", "color": palette[i % len(palette)]}
            p["speakers"] = speakers
            self._save()
            self.refresh()
            self.win.sync_views()
            self.win.log(f"已标注 {n} 个说话人，生成切片时字幕会按人分色")

        self.win.run_job(work, on_ok=done,
                         on_fail=lambda m: (self.btn_diar.setEnabled(True),
                                            QMessageBox.warning(self, "分离失败", m)),
                         label="说话人分离…")

    def proofread_all(self) -> None:
        p = self.project
        if not p:
            QMessageBox.information(self, "没有工程", "先分析一场录播。")
            return
        key = self.cfg.api_key
        if not key:
            QMessageBox.warning(self, "缺少 API Key", "去「设置」里填 DeepSeek API Key。")
            return
        segments = p.get("segments") or []
        if not segments:
            QMessageBox.warning(self, "没有台词", "这场没有转写内容。")
            return
        if QMessageBox.question(
                self, "AI 校对整场",
                f"把 {len(segments)} 句台词发给 DeepSeek 校对错别字？\n"
                f"只改错字，不改语义、不删句；花费约 ¥0.02–0.05。") != QMessageBox.Yes:
            return

        import shutil
        out_dir = Path(p["out"])
        backup = out_dir / "transcript.before.json"
        try:
            shutil.copy2(out_dir / "transcript.json", backup) if (out_dir / "transcript.json").is_file() else None
        except OSError:
            pass

        lines = [{"i": i + 1, "text": str(s.get("text") or "")}
                 for i, s in enumerate(segments) if str(s.get("text") or "").strip()]
        glossary = [str(w) for w in (self.cfg.get("hotwords") or [])]
        glossary += [str(r.get("word") or "") for r in (self.cfg.get("hotword_rules") or [])]
        glossary = [g for g in dict.fromkeys(glossary) if g]

        client = SelectionClient(str(self.cfg.get("llm_base_url")), key,
                                 str(self.cfg.get("llm_model")), temperature=0.0)

        def work(log, progress):
            fixed, usage = client.proofread(lines, glossary, progress=progress)
            log(usage.summary())
            return fixed, usage

        self.btn_proof.setEnabled(False)

        def done(result) -> None:
            fixed, usage = result
            self.btn_proof.setEnabled(True)
            changed = 0
            for idx, text in fixed.items():
                if 0 < idx <= len(segments):
                    seg = segments[idx - 1]
                    if str(seg.get("text") or "") != text:
                        seg["text"] = text
                        seg.pop("words", None)
                        changed += 1
            self._save()
            self.refresh()
            self.win.sync_views()
            self.win.log(f"AI 校对完成：改了 {changed} 句，{usage.summary()}"
                         f"（原稿备份：transcript.before.json）")

        self.win.run_job(work, on_ok=done,
                         on_fail=lambda m: (self.btn_proof.setEnabled(True),
                                            QMessageBox.warning(self, "校对失败", m)),
                         label="AI 校对整场…")

    def semantic(self) -> None:
        p = self.project
        if not p:
            return
        key = self.cfg.api_key
        if not key:
            QMessageBox.warning(self, "缺少 API Key", "去「设置」里填 DeepSeek API Key。")
            return
        client = SelectionClient(
            str(self.cfg.get("llm_base_url")), key, str(self.cfg.get("llm_model")),
            concurrency=int(self.cfg.get("llm_concurrency")),
            temperature=float(self.cfg.get("llm_temperature")),
        )
        segments = p.get("segments") or []
        if not segments:
            QMessageBox.warning(self, "没有转写", "这场没做转写，语义选片不可用。")
            return

        def work(log, progress):
            clips, usage = client.select(
                segments, float(p["duration"]),
                chunk_minutes=int(self.cfg.get("llm_chunk_minutes")),
                min_score=float(self.cfg.get("llm_min_score")),
                progress=progress,
                profile=self._profile(),
            )
            log(usage.summary())
            if usage.errors:
                log(f"部分分块失败：{usage.errors[:2]}")
            return clips, usage

        self.btn_llm.setEnabled(False)
        self.win.run_job(work, on_ok=self._llm_done,
                         on_fail=lambda m: (self.btn_llm.setEnabled(True),
                                            QMessageBox.warning(self, "语义选片失败", m)),
                         label="语义选片…")

    def _llm_done(self, result) -> None:
        clips, usage = result
        self.btn_llm.setEnabled(True)
        p = self.project
        if not p:
            return
        existing = p.get("candidates") or []
        segments = p.get("segments") or []
        added = merge_llm_clips(existing, clips, segments)
        profile = self._profile()
        try:
            from app.llm import SelectionClient
            client = SelectionClient(str(self.cfg.get("llm_base_url")), self.cfg.api_key,
                                     str(self.cfg.get("llm_model")))
            client.refine_short(existing, segments)
        except Exception:  # noqa: BLE001
            pass
        eng.snap_candidates(existing, segments)
        eng.drop_short(existing, float(self.cfg.get("cand_min_seconds") or 0))
        rank_candidates(existing, profile)
        p["candidates"] = existing
        self._save()
        self.labels["cost"].setText(f"¥{usage.cost_cny():.3f}")
        self.refresh()
        self.win.sync_views()
        self.win.log(f"语义选片完成：新增 {added} 条，{usage.summary()}")

    # ---------- 重算 ----------
    def rescore(self) -> None:
        p = self.project
        if not p:
            return
        segments = p.get("segments") or []
        if not segments:
            QMessageBox.information(self, "没有转写", "这场没有转写，无法重算。")
            return
        mode = self.cfg.get("mode")
        top_n = int(self.cfg.get("top_n"))

        def work(log, progress):
            cands = eng.text_candidates(segments, float(p["duration"]), top_n)
            for c in cands:
                c["top_danmaku"] = []
                c["transcript"] = eng.transcript_in(segments, c["start"], c["end"], 160)
                c["source"] = "local"
            return cands

        self.win.run_job(work, on_ok=self._rescored, label="重算候选…")

    def _rescored(self, cands: list[dict]) -> None:
        eng.snap_candidates(cands, self.project.get("segments") or [])
        profile = self._profile()
        for c in cands:
            c["rank"] = prof_rank(c, profile)
        cands.sort(key=lambda x: (-x["rank"], x["start"]))
        for i, c in enumerate(cands, 1):
            c["id"] = i
        self.project["candidates"] = cands
        self.project["mode"] = "text"
        self._save()
        self.refresh()
        self.win.sync_views()
        self.win.log(f"重算完成：{len(cands)} 条候选")

    # ---------- 切片 ----------
    def _streamer_name(self) -> str:
        """录播文件所在的一级文件夹名就是主播名。"""
        try:
            video = Path(str((self.project or {}).get("video") or ""))
            if video.parent.name:
                return video.parent.name
        except Exception:  # noqa: BLE001
            pass
        return Path(str((self.project or {}).get("out") or "未分类")).parent.name

    def make_clips(self) -> None:
        p = self.project
        if not p:
            return
        self._collect_titles()
        rows = self.table.checked_rows()
        if not rows:
            QMessageBox.information(self, "先勾选", "勾选要切的候选。")
            return
        source = self.rows_visible or self.cand_list
        picks = [source[i] for i in rows if 0 <= i < len(source)]
        video = Path(p["video"])
        out_dir = Path(p["out"]) / "clips"
        sub_dir = out_dir / "subs"
        segments = p.get("segments") or []

        def work(log, progress):
            out_dir.mkdir(parents=True, exist_ok=True)
            made = []
            manifest = []
            # 竖屏素材：合成到 16:9 背景，视频靠左，字幕按竖屏预设排版
            vw, vh = self.engine.probe_dims(video)
            portrait = vh > vw > 0
            background = None
            fg_res = (1920, 1080)
            burn_after = False
            scale_fg = False
            offset_x = 0
            margin_left = 60
            align = "center"
            style = {
                "font": str(self.cfg.get("ass_font")),
                "font_size": int(self.cfg.get("ass_font_size")),
                "margin_v": int(self.cfg.get("ass_margin_v")),
                "max_chars": int(self.cfg.get("ass_max_chars")),
                "outline": int(self.cfg.get("ass_outline_size")),
                "shadow": int(self.cfg.get("ass_shadow_size")),
                "outline_color": str(self.cfg.get("ass_outline_color")),
                "text_color": str(self.cfg.get("ass_text_color")),
                "shadow_color": str(self.cfg.get("ass_shadow_color")),
            }
            if portrait and bool(self.cfg.get("portrait_composite")):
                bg_cfg = str(self.cfg.get("portrait_bg") or "")
                bg_path = Path(bg_cfg) if bg_cfg else (Path(__file__).resolve().parents[2]
                                                       / "assets" / "preview-bg.jpg")
                if bg_path.is_file():
                    background = bg_path
                    fg_w = max(2, int(round(1080 * vw / vh / 2)) * 2)
                    fg_res = (1920, 1080)
                    burn_after = True
                    offset_x = int(self.cfg.get("comp_offset_x") or 0)
                    align = str(self.cfg.get("comp_align") or "center")
                    avoid = bool(self.cfg.get("comp_avoid_video"))
                    margin_left = fg_w if avoid else 60
                    style.update({
                        "font": str(self.cfg.get("comp_font") or self.cfg.get("ass_font")),
                        "font_size": int(self.cfg.get("comp_font_size")),
                        "margin_v": int(self.cfg.get("comp_margin_v")),
                        "max_chars": int(self.cfg.get("comp_max_chars")),
                        "outline": int(self.cfg.get("comp_outline_size")),
                        "shadow": int(self.cfg.get("comp_shadow_size")),
                        "outline_color": str(self.cfg.get("comp_outline_color")),
                        "text_color": str(self.cfg.get("comp_text_color")),
                        "shadow_color": str(self.cfg.get("comp_shadow_color")),
                    })
                    log(f"竖屏素材 {vw}x{vh}：合成到背景（视频宽 {fg_w}px），字幕用合成预设"
                        f"，水平偏移 {offset_x}px")
            if portrait and background is None:
                # 不合成背景：纯竖屏输出，字幕用竖屏预设并缩放到 1080 高
                fg_w = max(2, int(round(1080 * vw / vh / 2)) * 2)
                fg_res = (fg_w, 1080)
                usable = max(120, fg_w - 120)
                por_size = min(int(self.cfg.get("portrait_font_size")), max(20, int(usable / 6)))
                por_chars = max(5, min(int(self.cfg.get("portrait_max_chars")),
                                       int(usable / max(1, por_size))))
                style.update({
                    "font": str(self.cfg.get("portrait_font") or self.cfg.get("ass_font")),
                    "font_size": por_size,
                    "margin_v": int(self.cfg.get("portrait_margin_v")),
                    "max_chars": por_chars,
                    "outline": int(self.cfg.get("portrait_outline_size")),
                    "shadow": int(self.cfg.get("portrait_shadow_size")),
                    "outline_color": str(self.cfg.get("portrait_outline_color")),
                    "text_color": str(self.cfg.get("portrait_text_color")),
                    "shadow_color": str(self.cfg.get("portrait_shadow_color")),
                })
                scale_fg = True
                offset_x = int(self.cfg.get("portrait_offset_x") or 0)
                align = str(self.cfg.get("portrait_align") or "center")
                log(f"竖屏素材 {vw}x{vh}：不合成背景，字幕用竖屏预设，字号 {por_size}"
                    f"，单行 {por_chars} 字，水平偏移 {offset_x}px")
            bad = sum(1 for x in segments if not x.get("words") and abs(float(x["end"]) - float(x["start"]) - 3.0) < 0.01)
            if segments and bad > len(segments) * 0.5:
                log(f"警告：{bad}/{len(segments)} 句没有词级时间码，字幕只能按字数估算；建议重新分析这场")
            workers = max(1, min(4, int(self.cfg.get("clip_workers") or 2)))
            total = len(picks)

            def one(item):
                n, c = item
                title = (c.get("title") or f"片段{n}").strip() or f"片段{n}"
                safe = "".join(ch for ch in title if ch not in '\\/:*?"<>|')[:40]
                stem = f"{n:02d}-{safe}"
                cuts_all = [tuple(x) for x in (p.get("cut_ranges") or [])]
                skips = [(max(a, c["start"]), min(b, c["end"])) for a, b in cuts_all
                         if b > c["start"] and a < c["end"]]
                skips = [(a, b) for a, b in skips if b - a > 0.15]
                if bool(self.cfg.get("trim_silence")) and segments:
                    gap = float(self.cfg.get("silence_gap") or 0.8)
                    auto = eng.silence_ranges(segments, c["start"], c["end"],
                                              min_gap=max(0.3, gap))
                    if auto:
                        skips = skips + auto
                        cut_secs_preview = sum(b - a for a, b in auto)
                        log(f"静音：{stem} 剪掉 {len(auto)} 段（{cut_secs_preview:.1f}s）")
                ass = sub_dir / f"{stem}.ass"
                if segments:
                    eng.write_ass(segments, ass, c["start"], c["end"], play_res=fg_res,
                                  font=style["font"], font_size=style["font_size"],
                                  margin_v=style["margin_v"], max_chars=style["max_chars"],
                                  outline=style["outline"], shadow=style["shadow"],
                                  outline_color=style["outline_color"],
                                  text_color=style["text_color"],
                                  shadow_color=style["shadow_color"],
                                  offset_x=offset_x, align=align,
                                  margin_left=margin_left, margin_right=60,
                                  skips=skips,
                                  speakers=p.get("speakers") or {},
                                  speaker_mode=str(self.cfg.get("speaker_mode") or "off"))
                srt = sub_dir / f"{stem}.srt"
                if segments:
                    eng.write_srt(segments, srt, c["start"], c["end"], skips=skips)
                target = out_dir / f"{stem}.mp4"
                if skips:
                    skips.sort()
                    merged_skips: list[list[float]] = []
                    for a, b in skips:
                        if merged_skips and a <= merged_skips[-1][1] + 0.02:
                            merged_skips[-1][1] = max(merged_skips[-1][1], b)
                        else:
                            merged_skips.append([a, b])
                    skips = [(a, b) for a, b in merged_skips]
                    log(f"✂ {stem}：共剪掉 {len(skips)} 段（含静音）")
                eng.cut_video(self.engine, video, c["start"], c["end"], target,
                              burn_ass=ass if segments else None, fonts_dir=FONT_DIR,
                              background=background,
                              bg_blur=int(self.cfg.get("portrait_blur") or 0),
                              burn_after=burn_after, scale_fg=scale_fg,
                              encoder=str(self.cfg.get("encoder") or "cpu"),
                              skips=skips)
                # 成片统一挪到「_待发布」目录，按录制分文件夹
                streamer = self._streamer_name()
                staging = (Path(str(self.cfg.get("output_root") or out_dir.parent))
                           / "_待发布" / streamer)
                staging.mkdir(parents=True, exist_ok=True)
                moved = staging / target.name
                if moved.exists():
                    # 同一主播多场录播会出现同名文件，加录制短标识避免覆盖
                    tag = out_dir.parent.name.split('-')
                    tag = tag[2] if len(tag) > 2 else out_dir.parent.name[:10]
                    moved = staging / f"{tag}-{target.name}"
                try:
                    import shutil as _shutil
                    if moved.exists():
                        moved.unlink()
                    _shutil.move(str(target), str(moved))
                    target = moved
                except OSError:
                    pass
                cover_guess = out_dir.parent / "covers" / f"{stem}.jpg"

                cut_secs = sum(b - a for a, b in skips)
                real_dur = round((c["end"] - c["start"]) - cut_secs, 1)
                return {"file": target.name, "path": str(target), "title": title,
                        "start": c["start"], "end": c["end"],
                        "rank": c.get("rank") or 0, "score": c.get("score") or 0,
                        "project": out_dir.parent.name,
                        "streamer": streamer,
                        "cover": str(cover_guess) if cover_guess.is_file() else "",
                        "duration": max(1.0, real_dur)}

            from concurrent.futures import ThreadPoolExecutor, as_completed
            done = 0
            errors = []
            log(f"并行切片：{workers} 路，共 {total} 条")
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(one, (n, c)): n for n, c in enumerate(picks, 1)}
                for fut in as_completed(futures):
                    n = futures[fut]
                    done += 1
                    try:
                        entry = fut.result()
                        manifest.append(entry)
                        made.append(entry["path"])
                        log(f"✓ {entry['file']}  {entry['duration']:.0f}s（{done}/{total}）")
                    except Exception as exc:  # noqa: BLE001
                        errors.append(str(exc)[:200])
                        log(f"× 第 {n} 条失败：{str(exc)[:200]}")
                    progress(f"已完成 {done}/{total}")

            manifest.sort(key=lambda x: x["file"])
            made.sort()
            (out_dir / "clips.json").write_text(
                __import__("json").dumps({"clips": manifest}, ensure_ascii=False, indent=1),
                encoding="utf-8")
            if errors and not made:
                raise RuntimeError("全部切片失败：" + errors[0])
            if errors:
                log(f"有 {len(errors)} 条失败，其余已完成")
            return made

        self.btn_cut.setEnabled(False)
        self.win.run_job(work, on_ok=lambda made: self._clips_done(made),
                         on_fail=lambda m: (self.btn_cut.setEnabled(True),
                                            QMessageBox.warning(self, "切片失败", m)),
                         label="切片中…")

    def _clips_done(self, made: list[str]) -> None:
        self.btn_cut.setEnabled(True)
        self.cfg.set("last_batch", [str(Path(m).resolve()) for m in made])
        self.cfg.save()
        self.win.log(f"切片完成：{len(made)} 个，已刷新成片/发布列表")
        self.win.sync_views()
        self.win.goto(3)


# ---------------------------------------------------------------- 审核
class ReviewPage(BasePage):
    def __init__(self, win):
        super().__init__(win)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)

        vlc_dir = str(self.cfg.get("vlc_dir") or "")
        self.player = VlcPlayer(vlc_dir)
        lay.addWidget(self.player, 3)

        row = QHBoxLayout()
        self.btn_play = QPushButton("播放")
        self.btn_play.clicked.connect(self._toggle)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.sliderMoved.connect(lambda v: self.player.seek(v / 10.0))
        self.time_label = muted("00:00:00 / 00:00:00", 11)
        row.addWidget(self.btn_play)
        row.addWidget(self.slider, 1)
        row.addWidget(self.time_label)
        lay.addLayout(row)

        self.table = DataTable(["#", "起止", "时长", "台词"])
        self.table.setColumnWidth(0, 40)
        self.table.setColumnWidth(1, 190)
        self.table.setColumnWidth(2, 70)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.doubleClicked.connect(self._play_row)
        lay.addWidget(self.table, 2)

        self.player.position_changed.connect(self._on_pos)

    def on_project(self, project: dict | None) -> None:
        super().on_project(project)
        if not project:
            return
        if getattr(self, "_loaded_video", None) != project["video"]:
            self.player.load(project["video"])
            self._loaded_video = project["video"]
        self.table.set_rows([
            [c["id"], f"{eng.fmt_ts(c['start'])}–{eng.fmt_ts(c['end'])}",
             f"{c.get('duration', 0):.0f}s", c.get("transcript") or ""]
            for c in (project.get("candidates") or [])
        ])

    def _toggle(self) -> None:
        if self.player.position() > 0:
            self.player.pause()
            self.btn_play.setText("继续")
        else:
            self.player.play()
            self.btn_play.setText("暂停")

    def _play_row(self, index) -> None:
        c = (self.project or {}).get("candidates") or []
        row = index.row()
        if row < 0 or row >= len(c):
            return
        self.player.load((self.project or {})["video"])
        self.player.play()
        self.player.seek(c[row]["start"])
        self.btn_play.setText("暂停")

    def _on_pos(self, pos: float, dur: float) -> None:
        self.slider.blockSignals(True)
        self.slider.setMaximum(int(dur * 10) if dur else 0)
        self.slider.setValue(int(pos * 10))
        self.slider.blockSignals(False)
        self.time_label.setText(f"{eng.fmt_ts(pos)} / {eng.fmt_ts(dur)}")


# ---------------------------------------------------------------- 发布
class ClipsPage(BasePage):
    """成片页：预览刚切好的片段。"""

    def __init__(self, win):
        super().__init__(win)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)

        bar = QHBoxLayout()
        bar.addWidget(QLabel("已生成的切片"))
        self.count = muted("0 个", 11)
        bar.addWidget(self.count)
        self.only_batch = QCheckBox("只看本次生成")
        self.only_batch.setChecked(self.cfg.get("clips_only_batch") is not False)
        self.only_batch.toggled.connect(self._toggle_only_batch)
        bar.addWidget(self.only_batch)
        bar.addStretch(1)
        self.btn_reload = QPushButton("刷新")
        self.btn_reload.clicked.connect(self.reload)
        self.btn_open = QPushButton("打开目录")
        self.btn_open.clicked.connect(self._open_dir)
        self.btn_publish = QPushButton("去发布")
        self.btn_publish.setObjectName("Primary")
        self.btn_publish.clicked.connect(lambda: self.win.goto(self.win.PAGE_PUBLISH))
        bar.addWidget(self.btn_reload)
        bar.addWidget(self.btn_open)
        bar.addWidget(self.btn_publish)
        lay.addLayout(bar)

        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setFixedWidth(280)
        self.list.currentRowChanged.connect(self._select)
        body.addWidget(self.list)

        right = QVBoxLayout()
        self.player = VlcPlayer(str(self.cfg.get("vlc_dir")), vout=str(self.cfg.get("vlc_vout") or ""))
        right.addWidget(self.player, 1)

        ctrl = QHBoxLayout()
        self.btn_play = QPushButton("▶ 播放")
        self.btn_play.setFixedWidth(88)
        self.btn_play.clicked.connect(self._toggle_play)
        ctrl.addWidget(self.btn_play)
        ctrl.addStretch(1)
        right.addLayout(ctrl)

        seek_row = QHBoxLayout()
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.setEnabled(False)
        self.seek.sliderPressed.connect(self._seek_start)
        self.seek.sliderMoved.connect(self._seek_preview)
        self.seek.sliderReleased.connect(self._seek_done)
        self.time_label = muted("00:00 / 00:00", 11)
        seek_row.addWidget(self.seek, 1)
        seek_row.addWidget(self.time_label)
        right.addLayout(seek_row)

        self.meta = muted("选择左侧切片预览", 12)
        right.addWidget(self.meta)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)

        self.clips: list[dict] = []
        self._seeking = False
        self._ticker = QTimer(self)
        self._ticker.setInterval(400)
        self._ticker.timeout.connect(self._tick)
        self._ticker.start()

    def on_project(self, project: dict | None) -> None:
        super().on_project(project)
        self.reload()

    def on_show(self) -> None:
        self.reload()

    def _toggle_only_batch(self, value: bool) -> None:
        self.cfg.set("clips_only_batch", bool(value))
        self.cfg.save()
        self.reload()

    def _project_dirs(self) -> list[Path]:
        root = Path(str(self.cfg.get("output_root") or ""))
        dirs = []
        if self.project and self.project.get("out"):
            dirs.append(Path(self.project["out"]))
        if root.is_dir():
            for d in root.iterdir():
                if d.is_dir() and d.name != "_待发布" and (d / "clips" / "clips.json").is_file():
                    dirs.append(d)
        uniq, seen = [], set()
        for d in dirs:
            k = str(d.resolve())
            if k not in seen:
                seen.add(k)
                uniq.append(d)
        return uniq

    def reload(self) -> None:
        self.list.clear()
        self.clips = []
        meta = {}
        for proj in self._project_dirs():
            mf = proj / "clips" / "clips.json"
            if not mf.is_file():
                continue
            try:
                items = json.loads(mf.read_text(encoding="utf-8-sig")).get("clips", [])
            except Exception:  # noqa: BLE001
                continue
            for it in items:
                raw = str(it.get("path") or "")
                if raw:
                    meta[str(Path(raw).resolve()).lower()] = it
                name = str(it.get("file") or "")
                if name:
                    meta.setdefault("name:" + name, it)

        # 以磁盘上的实际文件为准（_待发布 下的成片 + 工程目录里还没搬走的）
        root = Path(str(self.cfg.get("output_root") or ""))
        files = []
        staging = root / "_待发布"
        if staging.is_dir():
            files += list(staging.rglob("*.mp4"))
        for proj in self._project_dirs():
            files += list((proj / "clips").glob("*.mp4"))
        seen = set()
        for f in files:
            key = str(f.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            info = meta.get(key) or meta.get("name:" + f.name) or {}
            self.clips.append({
                "path": str(f), "name": f.name,
                "title": info.get("title") or f.stem,
                "duration": float(info.get("duration") or 0),
                "project": info.get("project") or "",
                "streamer": info.get("streamer") or f.parent.name,
                "project_out": info.get("project_out") or "",
            })
        if self.only_batch.isChecked():
            batch = {str(Path(p).resolve()).lower() for p in (self.cfg.get("last_batch") or [])}
            if batch:
                self.clips = [c for c in self.clips
                              if str(Path(c["path"]).resolve()).lower() in batch]
        self.clips.sort(key=lambda c: (c.get("streamer") or "", c["name"]))
        for c in self.clips:
            label = f"{c['name']}  ·  {c['duration']:.0f}s" if c.get("duration") else c["name"]
            self.list.addItem(label)
        self.count.setText(f"{len(self.clips)} 个")
        if self.clips:
            self.meta.setText("选择左侧切片预览")
            self.list.setCurrentRow(0)
        else:
            self.meta.setText("本次没有生成切片（取消勾选「只看本次生成」可看全部）")

    def _select(self, row: int) -> None:
        if row < 0 or row >= len(self.clips):
            return
        c = self.clips[row]
        self.player.load(c["path"])
        self.seek.setEnabled(True)
        self.seek.setValue(0)
        self.btn_play.setText("▶ 播放")
        try:
            size = Path(c["path"]).stat().st_size / 1048576
        except OSError:
            size = 0.0
        self.meta.setText(f"{c['name']}  {size:.1f} MB  ·  {c.get('streamer') or c.get('project') or ''}")

    def _toggle_play(self) -> None:
        if not self.clips:
            return
        if self.btn_play.text().startswith("▶"):
            self.player.play()
            self.btn_play.setText("⏸ 暂停")
        else:
            self.player.pause()
            self.btn_play.setText("▶ 播放")

    def _tick(self) -> None:
        if self._seeking:
            return
        dur = self.player.duration()
        if dur <= 0:
            return
        pos = min(dur, self.player.position())
        self.seek.blockSignals(True)
        self.seek.setValue(int(pos / dur * 1000))
        self.seek.blockSignals(False)
        self.time_label.setText(f"{eng.fmt_ts(pos)} / {eng.fmt_ts(dur)}")

    def _seek_start(self) -> None:
        self._seeking = True

    def _seek_preview(self, value: int) -> None:
        dur = self.player.duration()
        if dur > 0:
            self.time_label.setText(f"{eng.fmt_ts(value / 1000 * dur)} / {eng.fmt_ts(dur)}")

    def _seek_done(self) -> None:
        dur = self.player.duration()
        if dur > 0:
            self.player.seek(self.seek.value() / 1000 * dur)
        self._seeking = False

    def _open_dir(self) -> None:
        folder = self._clips_dir()
        if folder:
            os.startfile(str(folder))


class PublishPage(BasePage):
    def __init__(self, win):
        super().__init__(win)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)

        pick = QGroupBox("选择切片")
        h = QHBoxLayout(pick)
        h.addWidget(QLabel("主播"))
        self.streamer_box = QComboBox()
        self.streamer_box.setMinimumWidth(190)
        self.streamer_box.currentIndexChanged.connect(self._on_streamer_changed)
        h.addWidget(self.streamer_box)
        self.clip_box = QComboBox()
        self.clip_box.currentIndexChanged.connect(self._clip_changed)
        self.count_label = muted("", 11)
        h.addWidget(self.count_label)
        self.btn_migrate = QPushButton("迁移已有切片")
        self.btn_migrate.setToolTip("把旧工程里的切片移进 _待发布；已投稿的可一并删除视频")
        self.btn_migrate.clicked.connect(self.migrate_clips)
        h.addWidget(self.btn_migrate)
        btn_refresh = QPushButton("刷新")
        btn_refresh.clicked.connect(self.reload_clips)
        h.addWidget(QLabel("切片"))
        h.addWidget(self.clip_box, 1)
        h.addWidget(btn_refresh)
        lay.addWidget(pick)

        form = QGroupBox("投稿信息")
        fl = QFormLayout(form)
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("可自己填，也可以点右边让 AI 生成")
        btn_title = QPushButton("AI 生成标题")
        btn_title.clicked.connect(self.gen_title)
        self.btn_title = btn_title
        row_t = QHBoxLayout()
        row_t.addWidget(self.title_edit, 1)
        row_t.addWidget(btn_title)
        self.desc_edit = QLineEdit(str(self.cfg.get("publish_desc")))
        self.tags_input = TagInput()
        raw_tags = str(self.cfg.get("publish_tags") or "")
        sep = r"[,，;；]+" if re.search(r"[,，;；]", raw_tags) else r"\s+"
        self.tags_input.set_tags([t.strip() for t in re.split(sep, raw_tags) if t.strip()])
        self.top_box = QComboBox()
        self.top_box.addItems(top_names())
        self.sub_box = QComboBox()
        self.top_box.currentTextChanged.connect(self._fill_subs)
        self.tid_custom = QLineEdit()
        self.tid_custom.setPlaceholderText("自定义 tid（可不填）")
        self.tid_custom.setMaximumWidth(160)
        top = str(self.cfg.get("publish_top") or "游戏")
        idx_top = self.top_box.findText(top)
        if idx_top >= 0:
            self.top_box.setCurrentIndex(idx_top)
        self._fill_subs(self.top_box.currentText())
        want_tid = str(self.cfg.get("publish_tid") or "")
        for i in range(self.sub_box.count()):
            if str(self.sub_box.itemData(i)) == want_tid:
                self.sub_box.setCurrentIndex(i)
                break
        self.tid_custom.setText(str(self.cfg.get("publish_tid_custom") or ""))
        region_row = QHBoxLayout()
        region_row.addWidget(self.top_box)
        region_row.addWidget(self.sub_box, 1)
        region_row.addWidget(self.tid_custom)
        fl.addRow("标题", row_t)
        fl.addRow("简介", self.desc_edit)
        fl.addRow("标签", self.tags_input)
        self.lib_host = QWidget()
        self.lib_host.setObjectName("TagLibrary")
        self.lib_host.setStyleSheet("#TagLibrary { background: transparent; }")
        self.lib_host.setFixedHeight(28)
        self.lib_flow = FlowLayout(self.lib_host, spacing=6)
        fl.addRow("常用", self.lib_host)
        fl.addRow("分区", region_row)
        lay.addWidget(form)

        cover = QGroupBox("封面（4:3，首帧 + 标题）")
        ch = QHBoxLayout(cover)
        self.cover_label = QLabel("还没有封面")
        self.cover_label.setFixedSize(240, 180)
        self.cover_label.setAlignment(Qt.AlignCenter)
        self.cover_label.setStyleSheet(
            "QLabel { background:#F8F3E8; border:1px dashed #DDD3C0; color:#9A917F; font-size:11px; }")
        ch.addWidget(self.cover_label)
        right = QVBoxLayout()
        btn_cover = QPushButton("编辑封面…")
        btn_cover.setFixedWidth(120)
        btn_cover.clicked.connect(self.gen_cover)
        self.btn_cover = btn_cover
        right.addWidget(btn_cover)
        tip = muted("用切片首帧裁成 4:3，标题按字幕样式绘制；标题为空时用生成的标题。", 11)
        tip.setWordWrap(True)
        right.addWidget(tip)
        right.addStretch(1)
        ch.addLayout(right, 1)
        lay.addWidget(cover)

        acct = QGroupBox("账号")
        fa = QFormLayout(acct)
        self.account_box = QComboBox()
        self.account_box.currentIndexChanged.connect(self._on_account_changed)
        fa.addRow("当前账号", self.account_box)
        arow = QHBoxLayout()
        self.btn_add_account = QPushButton("添加账号（扫码）")
        self.btn_add_account.clicked.connect(self.add_account)
        arow.addWidget(self.btn_add_account)
        arow.addStretch(1)
        fa.addRow("", arow)

        self.score_threshold = QSpinBox()
        self.score_threshold.setRange(0, 100)
        self.score_threshold.setValue(int(self.cfg.get("score_account_threshold") or 0))
        self.score_threshold.setSuffix(" 分")
        self.score_threshold.setSpecialValueText("关闭")
        self.score_account = QComboBox()
        srow = QHBoxLayout()
        srow.addWidget(QLabel("评分 ≥"))
        srow.addWidget(self.score_threshold)
        srow.addWidget(QLabel("投到"))
        srow.addWidget(self.score_account, 1)
        fa.addRow("评分规则", srow)
        self.score_threshold.valueChanged.connect(self._save_score_rule)
        self.score_account.currentIndexChanged.connect(self._save_score_rule)
        lay.addWidget(acct)

        batch = QGroupBox("批量")
        hb = QHBoxLayout(batch)
        self.btn_batch_titles = QPushButton("一键生成全部标题")
        self.btn_batch_titles.clicked.connect(self.batch_titles)
        self.btn_batch_covers = QPushButton("批量生成封面")
        self.btn_batch_covers.clicked.connect(self.batch_covers)
        self.btn_preset = QPushButton("修改封面预设…")
        self.btn_preset.clicked.connect(self.edit_cover_preset)
        hb.addWidget(self.btn_batch_titles)
        hb.addWidget(self.btn_batch_covers)
        hb.addWidget(self.btn_preset)
        hb.addStretch(1)
        hb.addWidget(QLabel("间隔"))
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(10, 1800)
        self.interval_spin.setValue(int(self.cfg.get("upload_interval")))
        self.interval_spin.setSuffix(" 秒")
        hb.addWidget(self.interval_spin)
        self.include_uploaded = QCheckBox("含已上传")
        hb.addWidget(self.include_uploaded)
        hb.addWidget(QLabel("本次最多"))
        self.batch_max_spin = QSpinBox()
        self.batch_max_spin.setRange(1, 50)
        self.batch_max_spin.setValue(int(self.cfg.get("upload_batch_max") or 3))
        self.batch_max_spin.setSuffix(" 个")
        hb.addWidget(self.batch_max_spin)
        self.chk_delete = QCheckBox("发布后删除视频")
        self.chk_delete.setChecked(bool(self.cfg.get("delete_after_upload")))
        self.chk_delete.toggled.connect(
            lambda v: (self.cfg.set("delete_after_upload", bool(v)), self.cfg.save()))
        hb.addWidget(self.chk_delete)
        self.btn_apply_all = QPushButton("应用到全部")
        self.btn_apply_all.clicked.connect(self.apply_form_to_all)
        hb.addWidget(self.btn_apply_all)
        self.btn_batch_upload = QPushButton("批量上传全部")
        self.btn_batch_upload.setObjectName("Primary")
        self.btn_batch_upload.clicked.connect(self.batch_upload)
        hb.addWidget(self.btn_batch_upload)
        self.chk_show_uploaded = QCheckBox("含已发布")
        self.chk_show_uploaded.setChecked(bool(self.cfg.get("publish_show_uploaded")))
        self.chk_show_uploaded.toggled.connect(self._toggle_show_uploaded)
        lay.addWidget(batch)

        form2 = QGroupBox("biliup")
        fl2 = QFormLayout(form2)
        self.exe_edit = QLineEdit(str(self.cfg.get("biliup_exe")))
        pick_exe = QPushButton("…")
        pick_exe.setFixedWidth(32)
        pick_exe.clicked.connect(self._pick_exe)
        row = QHBoxLayout()
        row.addWidget(self.exe_edit, 1)
        row.addWidget(pick_exe)
        fl2.addRow("biliup.exe", row)
        self.upload_url_edit = QLineEdit(
            str(self.cfg.get("bili_upload_url")
                or "https://member.bilibili.com/platform/upload/video/frame"))
        self.upload_url_edit.setPlaceholderText("网页投稿按钮打开的地址")
        fl2.addRow("网页投稿地址", self.upload_url_edit)
        lay.addWidget(form2)

        bar = QHBoxLayout()
        self.btn_check = QPushButton("检测 biliup")
        self.btn_check.clicked.connect(self.check)
        self.btn_login = QPushButton("扫码登录")
        self.btn_login.clicked.connect(self.login)
        self.btn_web = QPushButton("网页投稿")
        self.btn_web.setToolTip("复制标题/简介/标签，打开 B 站官方投稿页并定位视频文件")
        self.btn_web.clicked.connect(self.web_upload)
        self.btn_covers = QPushButton("打开封面文件夹")
        self.btn_covers.clicked.connect(self.open_covers)
        self.btn_upload = QPushButton("投稿所选切片")
        self.btn_upload.setObjectName("Primary")
        self.btn_upload.clicked.connect(self.upload)
        bar.addWidget(self.btn_check)
        bar.addWidget(self.btn_login)
        bar.addWidget(self.btn_web)
        bar.addWidget(self.btn_covers)
        bar.addStretch(1)
        bar.addWidget(self.btn_upload)
        lay.addLayout(bar)

        self.log_view = LogView()
        lay.addWidget(self.log_view, 1)

        self.clips: list[dict] = []
        self.cover_path: Path | None = None

    # ---------- 数据 ----------
    def on_project(self, project: dict | None) -> None:
        super().on_project(project)
        self.reload_clips()

    def on_show(self) -> None:
        try:
            self._refresh_accounts()
        except Exception:  # noqa: BLE001
            pass
        self.reload_clips()

    def _scan_projects(self) -> list[Path]:
        root = Path(str(self.cfg.get("output_root") or ""))
        out = []
        if self.project and self.project.get("out"):
            out.append(Path(self.project["out"]))
        if root.is_dir():
            for d in root.iterdir():
                if d.is_dir() and d.name != "_待发布" and (d / "clips" / "clips.json").is_file():
                    out.append(d)
        uniq, seen = [], set()
        for d in out:
            key = str(d.resolve())
            if key not in seen:
                seen.add(key)
                uniq.append(d)
        return uniq

    def reload_clips(self) -> None:
        self._last_index = None
        self.clip_box.blockSignals(True)
        self.clip_box.clear()
        self.clips = []
        rows = []
        seen_paths = set()
        for proj in self._scan_projects():
            mf = proj / "clips" / "clips.json"
            if not mf.is_file():
                continue
            try:
                items = json.loads(mf.read_text(encoding="utf-8-sig")).get("clips", [])
            except Exception:  # noqa: BLE001
                continue
            for item in items:
                path = Path(str(item.get("path") or ""))
                if not path.is_file():
                    path = proj / "clips" / str(item.get("file") or "")
                if not path.is_file() or item.get("uploaded"):
                    continue
                stem = path.stem
                cover = str(item.get("cover") or "")
                if not cover:
                    guess = proj / "covers" / f"{stem}.jpg"
                    cover = str(guess) if guess.is_file() else ""
                key = str(path.resolve()).lower()
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                rows.append({"path": str(path), "name": path.name, "file": path.name,
                             "streamer": self._streamer_for(proj),
                             "title": item.get("title") or stem,
                             "start": item.get("start"), "end": item.get("end"),
                             "rank": item.get("rank") or 0, "score": item.get("score") or 0,
                             "project": item.get("project") or proj.name,
                             "project_out": str(proj),
                             "cover": cover,
                             "quote": item.get("quote") or "",
                             "hook_type": item.get("hook_type") or "",
                             "publish": dict(item.get("publish") or {}),
                             "uploaded": False})

        if bool(self.cfg.get("publish_show_uploaded")):
            for proj in self._scan_projects():
                mf = proj / "clips" / "clips.json"
                if not mf.is_file():
                    continue
                try:
                    items = json.loads(mf.read_text(encoding="utf-8-sig")).get("clips", [])
                except Exception:  # noqa: BLE001
                    continue
                for item in items:
                    path = Path(str(item.get("path") or ""))
                    if path.is_file() and item.get("uploaded"):
                        rows.append({"path": str(path), "name": path.name, "file": path.name,
                                     "title": item.get("title") or path.stem,
                                     "start": item.get("start"), "end": item.get("end"),
                                     "project": item.get("project") or proj.name,
                                     "project_out": str(proj),
                                     "cover": item.get("cover") or "",
                                     "publish": dict(item.get("publish") or {}),
                                     "uploaded": True})

        # 以磁盘上的实际文件为准：清单里没登记的成片也列出来
        root_dir = Path(str(self.cfg.get("output_root") or ""))
        disk_files = []
        staging = root_dir / "_待发布"
        if staging.is_dir():
            disk_files += list(staging.rglob("*.mp4"))
        for proj in self._scan_projects():
            disk_files += list((proj / "clips").glob("*.mp4"))
        for f in disk_files:
            key = str(f.resolve()).lower()
            if key in seen_paths:
                continue
            seen_paths.add(key)
            rows.append({"path": str(f), "name": f.name, "file": f.name,
                         "streamer": f.parent.name if f.parent.parent.name == "_待发布" else "",
                         "title": f.stem.split("-", 1)[-1],
                         "start": None, "end": None, "rank": 0, "score": 0,
                         "project": f.parent.parent.name if f.parent.parent.name else f.parent.name,
                         "project_out": "",
                         "cover": "", "quote": "", "hook_type": "",
                         "publish": {}, "uploaded": False})
        rows.sort(key=lambda r: (r.get("streamer") or r["project"], r["name"]))
        self._all_rows = rows
        streamers = sorted({r.get("streamer") or "" for r in rows} - {""})
        self.streamer_box.blockSignals(True)
        cur = self.streamer_box.currentData() or ""
        self.streamer_box.clear()
        self.streamer_box.addItem("全部主播", "")
        for name in streamers:
            self.streamer_box.addItem(name, name)
        idx_s = self.streamer_box.findData(cur)
        self.streamer_box.setCurrentIndex(max(0, idx_s))
        self.streamer_box.blockSignals(False)
        self._rebuild_clip_list()

    def _rebuild_clip_list(self) -> None:
        want = self.streamer_box.currentData() or ""
        rows = [r for r in (getattr(self, "_all_rows", []) or [])
                if not want or (r.get("streamer") or "") == want]
        self.clip_box.blockSignals(True)
        self.clip_box.clear()
        self.clips = []
        for r in rows:
            label = f"{r['project']} / {Path(r['name']).stem}"
            self.clip_box.addItem(label, r["path"])
            self.clips.append(r)
        self.clip_box.blockSignals(False)
        if self.clips:
            self.clip_box.setCurrentIndex(0)
            self._clip_changed(0)
        else:
            self.title_edit.clear()
            self.desc_edit.clear()
        if hasattr(self, "count_label"):
            n = sum(1 for r in self.clips if not r["uploaded"])
            self.count_label.setText(f"待发布 {n} 个 / 共 {len(self.clips)} 个")

    def migrate_clips(self) -> None:
        import shutil
        root = Path(str(self.cfg.get("output_root") or ""))
        staging_root = root / "_待发布"
        moves, deletes = [], []
        for proj in self._scan_projects():
            mf = proj / "clips" / "clips.json"
            if not mf.is_file():
                continue
            try:
                data = json.loads(mf.read_text(encoding="utf-8-sig"))
            except Exception:  # noqa: BLE001
                continue
            for item in data.get("clips", []):
                path = Path(str(item.get("path") or ""))
                if not path.is_file():
                    path = proj / "clips" / str(item.get("file") or "")
                if not path.is_file():
                    continue
                if staging_root in path.parents:
                    continue
                if item.get("uploaded"):
                    deletes.append(path)
                else:
                    moves.append((proj, path, item))

        if not moves and not deletes:
            QMessageBox.information(self, "没有可处理的", "所有切片都已经在 _待发布 里了。")
            return
        msg = (f"待迁移：{len(moves)} 个切片\n"
               f"已投稿、将删除视频：{len(deletes)} 个\n\n"
               f"目标目录：{staging_root}\n"
               f"删除只针对 mp4，封面和字幕保留。继续吗？")
        if QMessageBox.question(self, "迁移已有切片", msg) != QMessageBox.Yes:
            return

        def work(log, progress):
            done_m, done_d = 0, 0
            touched = {}
            for proj, path, item in moves:
                target_dir = staging_root / proj.name
                target_dir.mkdir(parents=True, exist_ok=True)
                dest = target_dir / path.name
                try:
                    if dest.exists():
                        dest.unlink()
                    shutil.move(str(path), str(dest))
                except OSError as exc:
                    log(f"× 移动失败 {path.name}: {exc}")
                    continue
                item["path"] = str(dest)
                item.setdefault("project", proj.name)
                touched.setdefault(str(proj), []).append(item)
                done_m += 1
                progress(f"迁移 {done_m}/{len(moves)}")
            for path in deletes:
                try:
                    path.unlink()
                    done_d += 1
                except OSError as exc:
                    log(f"× 删除失败 {path.name}: {exc}")
            # 回写 clips.json
            for proj_str, items in touched.items():
                mf = Path(proj_str) / "clips" / "clips.json"
                if not mf.is_file():
                    continue
                try:
                    data = json.loads(mf.read_text(encoding="utf-8-sig"))
                    by_name = {i.get("file"): i for i in items}
                    for c in data.get("clips", []):
                        if c.get("file") in by_name:
                            c["path"] = by_name[c["file"]]["path"]
                    mf.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
                except Exception:  # noqa: BLE001
                    pass
            # 已投稿的从清单里去掉（文件已删）
            for proj in self._scan_projects():
                mf = proj / "clips" / "clips.json"
                if not mf.is_file():
                    continue
                try:
                    data = json.loads(mf.read_text(encoding="utf-8-sig"))
                    keep = []
                    for c in data.get("clips", []):
                        path = Path(str(c.get("path") or ""))
                        if not path.is_file():
                            path = proj / "clips" / str(c.get("file") or "")
                        keep.append(c) if path.is_file() else None
                    if len(keep) != len(data.get("clips", [])):
                        data["clips"] = keep
                        mf.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
                except Exception:  # noqa: BLE001
                    pass
            log(f"迁移完成：{done_m} 个已移动，{done_d} 个已删除（mp4）")

        self.win.run_job(work, on_ok=lambda _: self.reload_clips(),
                         label="迁移已有切片…")

    def _project_of(self, clip: dict | None) -> dict:
        """取切片所属工程的 project.json（带缓存）。"""
        clip = clip or {}
        out = clip.get("project_out") or (self.project or {}).get("out")
        if not out:
            return self.project or {}
        cache = getattr(self, "_proj_cache", None)
        if cache is None:
            cache = self._proj_cache = {}
        key = str(out)
        if key in cache:
            return cache[key]
        try:
            data = json.loads((Path(key) / "project.json").read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001
            data = {}
        cache[key] = data
        return data

    def _project_out(self, clip: dict | None) -> Path | None:
        out = (clip or {}).get("project_out") or (self.project or {}).get("out")
        return Path(out) if out else None

    def _streamer_for(self, proj: Path) -> str:
        cache = getattr(self, "_streamer_cache", None)
        if cache is None:
            cache = self._streamer_cache = {}
        key = str(proj)
        if key in cache:
            return cache[key]
        name = proj.name
        try:
            data = json.loads((proj / "project.json").read_text(encoding="utf-8-sig"))
            video = Path(str(data.get("video") or ""))
            if video.parent.name:
                name = video.parent.name
        except Exception:  # noqa: BLE001
            pass
        cache[key] = name
        return name

    def _preset_for(self, streamer: str) -> dict:
        return dict((self.cfg.get("streamer_presets") or {}).get(streamer) or {})

    def _save_preset_for(self, streamer: str) -> None:
        if not streamer:
            return
        presets = dict(self.cfg.get("streamer_presets") or {})
        presets[streamer] = {
            "tags": self.tags_input.tags(),
            "tid": self._selected_tid(),
            "desc": self.desc_edit.text(),
        }
        self.cfg.set("streamer_presets", presets)
        self.cfg.save()

    def _on_streamer_changed(self, _index: int) -> None:
        streamer = self.streamer_box.currentData() or ""
        if not streamer:
            if hasattr(self, "_all_rows"):
                self._rebuild_clip_list()
            return
        preset = self._preset_for(streamer)
        if not preset:
            if hasattr(self, "_all_rows"):
                self._rebuild_clip_list()
            return
        if preset.get("tags") is not None:
            self.tags_input.set_tags(list(preset["tags"]))
        if preset.get("desc"):
            self.desc_edit.setText(str(preset["desc"]))
        tid = str(preset.get("tid") or "")
        if tid:
            i = self.sub_box.findData(tid)
            if i >= 0:
                self.sub_box.setCurrentIndex(i)
        self.log_view.add(f"已载入主播「{streamer}」的标签/简介/分区")
        if hasattr(self, "_all_rows"):
            self._rebuild_clip_list()

    def _current_clip(self) -> dict | None:
        i = self.clip_box.currentIndex()
        if 0 <= i < len(self.clips):
            return self.clips[i]
        return None

    def _clip_changed(self, _index: int) -> None:
        prev = getattr(self, "_last_index", None)
        if prev is not None and prev != _index and 0 <= prev < len(self.clips):
            saved = self.clips[prev]
            saved["publish"] = self._form_values()
            self._persist_publish(saved["file"], saved["publish"])
        self._last_index = _index

        c = self._current_clip()
        self.cover_path = None
        self.cover_label.setText("还没有封面")
        self.cover_label.setPixmap(QPixmap())
        if not c:
            return
        self._apply_values(dict(c.get("publish") or {}), c)
        if c:
            pub_cover = (c.get("publish") or {}).get("cover") or c.get("cover") or ""
            cover = Path(pub_cover) if pub_cover else None
            if cover and cover.is_file():
                self._show_cover(cover)

    # ---------- 标题 ----------
    def gen_title(self) -> None:
        c = self._current_clip()
        if not c:
            QMessageBox.information(self, "没有切片", "先生成切片。")
            return
        key = self.cfg.api_key
        if not key:
            QMessageBox.warning(self, "缺少 API Key", "去「设置」里填 DeepSeek API Key。")
            return
        segments = self._project_of(c).get("segments") or []
        start = c.get("start")
        end = c.get("end")
        if start is None:
            text = c.get("title") or ""
        else:
            text = " ".join(s["text"] for s in segments
                            if s["end"] > start and s["start"] < end)
        client = SelectionClient(str(self.cfg.get("llm_base_url")), key,
                                 str(self.cfg.get("llm_model")),
                                 temperature=0.8)

        def work(log, progress):
            return client.title_for(text, c.get("title") or "", quote=c.get("quote") or "")

        self.btn_title.setEnabled(False)
        self.win.run_job(work, on_ok=self._title_done,
                         on_fail=lambda m: (self.btn_title.setEnabled(True),
                                            QMessageBox.warning(self, "生成失败", m)),
                         label="生成标题…")

    def _title_done(self, title: str) -> None:
        self.btn_title.setEnabled(True)
        if not title:
            return
        self.title_edit.setText(title)
        clip = self._current_clip()
        if clip:
            self._set_clip_title(clip["file"], title)
        self.win.log(f"标题：{title}")

    # ---------- 封面 ----------
    def gen_cover(self) -> None:
        from app.ui.cover_editor import CoverEditor
        c = self._current_clip()
        if not c:
            QMessageBox.information(self, "没有切片", "先生成切片。")
            return
        title = self.title_edit.text().strip() or c.get("title") or "直播切片"
        proj_out = self._project_out(c)
        if proj_out is None:
            QMessageBox.information(self, "没有切片", "先生成切片。")
            return
        out = proj_out / "covers" / (Path(c["name"]).stem + ".jpg")
        out.parent.mkdir(parents=True, exist_ok=True)
        style = {
            "font": self.cfg.get("ass_font"),
            "font_size": self.cfg.get("ass_font_size"),
            "text_color": self.cfg.get("ass_text_color"),
            "outline_size": self.cfg.get("ass_outline_size"),
            "outline_color": self.cfg.get("ass_outline_color"),
            "shadow_size": self.cfg.get("ass_shadow_size"),
            "shadow_color": self.cfg.get("ass_shadow_color"),
        }
        ffmpeg = Path(str(self.cfg.get("ffmpeg_dir"))) / "ffmpeg.exe"
        font_dir = Path(__file__).resolve().parents[2] / "assets" / "fonts"
        video, offset, length = self._cover_source(c)
        dlg = CoverEditor(ffmpeg, video, title, out, font_dir, style, self,
                          offset=offset, length=length)
        if dlg.exec():
            self._show_cover(out)
            self.win.log(f"封面：{out}")

    def _show_cover(self, path: Path) -> None:
        self.cover_path = Path(path)
        pm = QPixmap(str(path)).scaled(240, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.cover_label.setStyleSheet("QLabel { background:#FFFDF8; border:1px solid #DDD3C0; }")
        self.cover_label.setPixmap(pm)
    # ---------- 批量 ----------
    def _cover_source(self, clip: dict) -> tuple[Path, float, float | None]:
        """封面从源录播取帧，避免把烧好的字幕截进封面。"""
        start, end = clip.get("start"), clip.get("end")
        proj = self._project_of(clip)
        if start is not None and proj.get("video"):
            length = max(1.0, float(end) - float(start)) if end else None
            return Path(proj["video"]), float(start), length
        return Path(clip["path"]), 0.0, None

    def _cover_style(self) -> dict:
        return {
            "font": self.cfg.get("ass_font"),
            "font_size": self.cfg.get("ass_font_size"),
            "text_color": self.cfg.get("ass_text_color"),
            "outline_size": self.cfg.get("ass_outline_size"),
            "outline_color": self.cfg.get("ass_outline_color"),
            "shadow_size": self.cfg.get("ass_shadow_size"),
            "shadow_color": self.cfg.get("ass_shadow_color"),
        }

    def _preset(self) -> dict | None:
        preset = self.cfg.get("cover_preset") or {}
        return preset if preset.get("ready") else None

    def _open_preset_dialog(self, clip: dict) -> dict | None:
        from app.ui.cover_editor import CoverEditor
        ffmpeg = Path(str(self.cfg.get("ffmpeg_dir"))) / "ffmpeg.exe"
        font_dir = Path(__file__).resolve().parents[2] / "assets" / "fonts"
        base = self._project_out(self._current_clip()) or (
            Path(str(self.cfg.get("output_root") or ".")) / "_待发布")
        tmp = base / "covers" / "_preset.jpg"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        video, offset, length = self._cover_source(clip)
        saved = self.cfg.get("cover_preset") or {}
        style = self._cover_style()
        for key in ("font", "font_size", "text_color", "outline_size", "outline_color",
                    "shadow_size", "shadow_color", "align"):
            if saved.get(key) not in (None, ""):
                style[key] = saved[key]
        pos = (float(saved.get("pos_x", 0.5)), float(saved.get("pos_y", 0.5)))
        at = float(saved.get("at", 5.0))
        dlg = CoverEditor(ffmpeg, video, clip.get("title") or "标题预览示例", tmp,
                          font_dir, style, self, preset=True,
                          offset=offset, length=length, pos=pos, at=at)
        if dlg.exec():
            return dlg.result
        return None

    def edit_cover_preset(self) -> None:
        if not self.clips:
            QMessageBox.information(self, "没有切片", "先生成切片。")
            return
        preset = self._open_preset_dialog(self.clips[0])
        if preset:
            preset["ready"] = True
            self.cfg.set("cover_preset", preset)
            self.cfg.save()
            self.log_view.add("封面预设已更新")

    def batch_covers(self) -> None:
        from app.cover import render_cover
        if not self.clips:
            QMessageBox.information(self, "没有切片", "先生成切片。")
            return
        preset = self._preset()
        if not preset:
            preset = self._open_preset_dialog(self.clips[0])
            if not preset:
                return
            preset["ready"] = True
            self.cfg.set("cover_preset", preset)
            self.cfg.save()
            self.log_view.add("已保存封面预设，之后都会沿用")

        ffmpeg = Path(str(self.cfg.get("ffmpeg_dir"))) / "ffmpeg.exe"
        font_dir = Path(__file__).resolve().parents[2] / "assets" / "fonts"
        style = self._cover_style()
        for key in ("font", "font_size", "text_color", "outline_size", "outline_color",
                    "shadow_size", "shadow_color"):
            if preset.get(key) not in (None, ""):
                style[key] = preset[key]
        align = str(preset.get("align") or "center")
        move = (float(preset.get("pos_x", 0.5) or 0.5), float(preset.get("pos_y", 0.5) or 0.5))
        preset_at = float(preset.get("at", 5.0) or 0.0)
        clips = list(self.clips)

        def work(log, progress):
            made = []
            for i, c in enumerate(clips, 1):
                title = c.get("title") or Path(c["name"]).stem
                base = self._project_out(c)
                if base is None:
                    continue
                out_dir = base / "covers"
                out_dir.mkdir(parents=True, exist_ok=True)
                out = out_dir / (Path(c["name"]).stem + ".jpg")
                progress(f"封面 {i}/{len(clips)}")
                video, offset, length = self._cover_source(c)
                at = offset + min(preset_at, (length or 999) - 0.1)
                render_cover(ffmpeg, video, title, out, font_dir, style, at=max(0.0, at),
                             pos=move, align=align)
                made.append(str(out))
                log(f"✓ {out.name}")
            return made

        self.btn_batch_covers.setEnabled(False)
        self.win.run_job(work, on_ok=self._batch_covers_done,
                         on_fail=lambda m: (self.btn_batch_covers.setEnabled(True),
                                            QMessageBox.warning(self, "批量封面失败", m)),
                         label="批量生成封面…")

    def _batch_covers_done(self, made: list[str]) -> None:
        self.btn_batch_covers.setEnabled(True)
        self.win.log(f"批量封面完成：{len(made)} 张")
        c = self._current_clip()
        if c:
            base = self._project_out(c)
            if base is not None:
                cover = base / "covers" / (Path(c["name"]).stem + ".jpg")
                if cover.is_file():
                    self._show_cover(cover)

    def batch_titles(self) -> None:
        if not self.clips:
            QMessageBox.information(self, "没有切片", "先生成切片。")
            return
        key = self.cfg.api_key
        if not key:
            QMessageBox.warning(self, "缺少 API Key", "去「设置」里填 DeepSeek API Key。")
            return
        segments = []  # 每条切片按自己的工程取台词
        client = SelectionClient(str(self.cfg.get("llm_base_url")), key,
                                 str(self.cfg.get("llm_model")), temperature=0.8)
        self.reload_clips()
        clips = [c for c in self.clips if Path(c.get("path", "")).is_file()
                 and (self.include_uploaded.isChecked() or not c.get("uploaded"))]

        def work(log, progress):
            results = []
            for i, c in enumerate(clips, 1):
                start, end = c.get("start"), c.get("end")
                segs = self._project_of(c).get("segments") or []
                if start is None or not segs:
                    text = c.get("transcript") or c.get("title") or ""
                else:
                    text = " ".join(s["text"] for s in segs
                                    if s["end"] > start and s["start"] < end)
                progress(f"标题 {i}/{len(clips)}")
                try:
                    title = client.title_for(text, c.get("title") or "", quote=c.get("quote") or "")
                except Exception as exc:  # noqa: BLE001
                    log(f"× {c['name']}: {exc}")
                    continue
                if title:
                    results.append((c["file"], title))
                    log(f"✓ {c['name']} → {title}")
            return results

        self.btn_batch_titles.setEnabled(False)
        self.win.run_job(work, on_ok=self._batch_titles_done,
                         on_fail=lambda m: (self.btn_batch_titles.setEnabled(True),
                                            QMessageBox.warning(self, "批量标题失败", m)),
                         label="生成全部标题…")

    def _batch_titles_done(self, results: list) -> None:
        self.btn_batch_titles.setEnabled(True)
        for file_name, title in results:
            self._set_clip_title(file_name, title)
        self.reload_clips()
        self.win.log(f"批量标题完成：{len(results)} 条")

    # ---------- biliup ----------
    def _set_clip_title(self, file_name: str, title: str) -> None:
        """把标题写进内存和 clips.json，供封面/投稿复用。"""
        for c in self.clips:
            if c.get("file") == file_name:
                c["title"] = title
        out = None
        for c in self.clips:
            if c.get("file") == file_name:
                out = c.get("project_out")
                break
        out = out or (self.project or {}).get("out")
        if not out:
            return
        mf = Path(out) / "clips" / "clips.json"
        if not mf.is_file():
            return
        try:
            data = json.loads(mf.read_text(encoding="utf-8-sig"))
            for item in data.get("clips", []):
                if item.get("file") == file_name:
                    item["title"] = title
            mf.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _fill_subs(self, top: str) -> None:
        self.sub_box.clear()
        for tid, name in subs_for(top):
            self.sub_box.addItem(f"{name}（{tid}）", tid)

    def _selected_tid(self) -> str:
        custom = self.tid_custom.text().strip()
        if custom:
            return custom
        data = self.sub_box.currentData()
        return str(data if data is not None else default_tid())

    def _pick_exe(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "选择 biliup.exe", "", "可执行文件 (*.exe)")
        if f:
            self.exe_edit.setText(f)
            self.cfg.set("biliup_exe", f)
            self.cfg.save()

    def _run(self, args: list[str], label: str):
        exe = self.exe_edit.text().strip()
        if not exe or not Path(exe).is_file():
            QMessageBox.warning(self, "找不到 biliup", "先选择 biliup.exe 的路径。")
            return None

        def work(log, progress):
            progress(label)
            p = subprocess.run([exe, *args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=1800,
                               cwd=str(Path(__file__).resolve().parents[2]),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for line in (p.stdout or "").splitlines():
                log(line)
            for line in (p.stderr or "").splitlines():
                log(line)
            text = ((p.stdout or "") + "\n" + (p.stderr or ""))
            limited, reason = _rate_limited(text)
            if limited:
                raise RuntimeError(f"B 站限流：{reason}。请隔几小时再投，"
                                   f"或把间隔调到 10 分钟以上")
            if p.returncode != 0:
                raise RuntimeError(f"biliup 退出码 {p.returncode}")
            return p.returncode

        return work

    def check(self) -> None:
        work = self._run(["--version"], "检测 biliup…")
        if work:
            self.win.run_job(work, on_ok=lambda _: self.log_view.add("biliup 可用"),
                             on_fail=lambda m: self.log_view.add(f"检测失败：{m}"))

    def login(self) -> None:
        from app.ui.login_dialog import LoginDialog
        cookie = Path(__file__).resolve().parents[2] / "cookies.json"
        dlg = LoginDialog(cookie, self)
        if dlg.exec():
            self.log_view.add(f"登录成功，Cookie 已保存：{cookie}")
            QMessageBox.information(self, "登录成功", "Cookie 已保存，可以投稿了。")

    def _save_publish_preset(self) -> None:
        self.cfg.set("publish_desc", self.desc_edit.text())
        self.cfg.set("publish_tags", ", ".join(self.tags_input.tags()))
        self.cfg.set("publish_top", self.top_box.currentText())
        data = self.sub_box.currentData()
        self.cfg.set("publish_tid", str(data) if data is not None else "")
        self.cfg.set("publish_tid_custom", self.tid_custom.text().strip())
        self.cfg.save()

    def _toggle_show_uploaded(self, value: bool) -> None:
        self.cfg.set("publish_show_uploaded", bool(value))
        self.cfg.save()
        self.reload_clips()

    def _refresh_tag_lib(self) -> None:
        while self.lib_flow.count():
            item = self.lib_flow.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        lib = [str(t) for t in (self.cfg.get("tag_library") or []) if str(t).strip()]
        if not lib:
            tip = muted("还没有常用标签，投稿一次后会自动记住", 11)
            self.lib_flow.addWidget(tip)
        else:
            for tag in lib:
                btn = QPushButton(f"+ {tag}")
                btn.setCursor(Qt.PointingHandCursor)
                btn.setFixedHeight(26)
                btn.setStyleSheet(
                    "QPushButton { border:1px solid #DDD3C0; border-radius:13px; padding:2px 10px;"
                    " background:#F8F3E8; color:#46544F; font-size:12px; }"
                    "QPushButton:hover { background:#eef3ff; border-color:#2563eb; color:#1d4ed8; }")
                btn.clicked.connect(lambda _=False, t=tag: self.tags_input.add_tag(t))
                self.lib_flow.addWidget(btn)
        manage = QPushButton("管理…")
        manage.setCursor(Qt.PointingHandCursor)
        manage.setFixedHeight(26)
        manage.setStyleSheet(
            "QPushButton { border:1px dashed #C9DDD5; border-radius:13px; padding:2px 10px;"
            " background:transparent; color:#5b6b85; font-size:12px; }")
        manage.clicked.connect(self.manage_tag_lib)
        self.lib_flow.addWidget(manage)
        self.lib_host.setVisible(True)
        self.lib_host.updateGeometry()

    def manage_tag_lib(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        current = "\n".join(str(t) for t in (self.cfg.get("tag_library") or []))
        text, ok = QInputDialog.getMultiLineText(
            self, "常用标签", "一行一个，投稿页点一下即可添加", current)
        if not ok:
            return
        lib = []
        for line in text.splitlines():
            for part in line.replace("，", ",").split(","):
                part = part.strip()
                if part and part not in lib:
                    lib.append(part)
        self.cfg.set("tag_library", lib[:40])
        self.cfg.save()
        self._refresh_tag_lib()

    def _remember_tags(self) -> None:
        lib = [str(t) for t in (self.cfg.get("tag_library") or [])]
        for tag in self.tags_input.tags():
            if tag not in lib:
                lib.append(tag)
        self.cfg.set("tag_library", lib[-40:])
        self.cfg.save()
        self._refresh_tag_lib()

    def _normalized_tags(self) -> list[str]:
        """逗号/分号/空格都当分隔符，去重并限制 10 个。"""
        return self.tags_input.tags()[:10]

    def _form_values(self) -> dict:
        return {
            "title": self.title_edit.text().strip(),
            "desc": self.desc_edit.text(),
            "tags": self.tags_input.tags(),
            "tid": self._selected_tid(),
            "cover": str(self.cover_path) if self.cover_path else "",
        }

    def _apply_values(self, values: dict, clip: dict) -> None:
        self.title_edit.setText(str(values.get("title") or clip.get("title") or ""))
        self.desc_edit.setText(str(values.get("desc") or ""))
        tags = values.get("tags")
        if tags is None:
            raw = str(self.cfg.get("publish_tags") or "")
            import re as _re
            sep = r"[,，;；]+" if _re.search(r"[,，;；]", raw) else r"\s+"
            tags = [t for t in _re.split(sep, raw) if t.strip()]
        self.tags_input.set_tags(list(tags))
        tid = str(values.get("tid") or self.cfg.get("publish_tid") or "")
        if tid:
            for i in range(self.sub_box.count()):
                if str(self.sub_box.itemData(i)) == tid:
                    self.sub_box.setCurrentIndex(i)
                    break

    def _persist_publish(self, file_name: str, values: dict) -> None:
        out = None
        for c in self.clips:
            if c.get("file") == file_name:
                out = c.get("project_out")
                break
        out = out or (self.project or {}).get("out")
        if not out:
            return
        mf = Path(out) / "clips" / "clips.json"
        if not mf.is_file():
            return
        try:
            data = json.loads(mf.read_text(encoding="utf-8-sig"))
            for item in data.get("clips", []):
                if item.get("file") == file_name:
                    item["publish"] = values
            mf.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _store_current_form(self) -> None:
        c = self._current_clip()
        if not c:
            return
        base = self._project_out(c)
        if base is None:
            return
        values = self._form_values()
        c["publish"] = values
        mf = base / "clips" / "clips.json"
        if not mf.is_file():
            return
        try:
            data = json.loads(mf.read_text(encoding="utf-8-sig"))
            for item in data.get("clips", []):
                if item.get("file") == c["file"]:
                    item["publish"] = values
            mf.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def apply_form_to_all(self) -> None:
        if not self.clips:
            return
        values = self._form_values()
        shared = {"desc": values["desc"], "tags": values["tags"], "tid": values["tid"]}
        by_proj: dict[str, list[dict]] = {}
        for c in self.clips:
            pub = dict(c.get("publish") or {})
            pub.update(shared)
            pub.setdefault("title", c.get("title") or "")
            c["publish"] = pub
            base = c.get("project_out")
            if base:
                by_proj.setdefault(base, []).append(c)
        for base, group in by_proj.items():
            mf = Path(base) / "clips" / "clips.json"
            if not mf.is_file():
                continue
            try:
                data = json.loads(mf.read_text(encoding="utf-8-sig"))
                by_file = {c["file"]: c["publish"] for c in group}
                for item in data.get("clips", []):
                    if item.get("file") in by_file:
                        item["publish"] = by_file[item["file"]]
                mf.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
        self.win.log(f"已把简介/标签/分区应用到全部 {len(self.clips)} 个切片")

    def _refresh_accounts(self) -> None:
        from app import accounts as acc
        acc.ensure_default(self.cfg)
        items = acc.list_accounts(self.cfg)
        active = acc.active_account(self.cfg)
        for box in (self.account_box, self.score_account):
            box.blockSignals(True)
            box.clear()
            for item in items:
                box.addItem(item["name"], item["file"])
            box.blockSignals(False)
        if active:
            idx = self.account_box.findText(active["name"])
            self.account_box.blockSignals(True)
            self.account_box.setCurrentIndex(max(0, idx))
            self.account_box.blockSignals(False)
        want = str(self.cfg.get("score_account") or "")
        if want:
            i2 = self.score_account.findText(want)
            self.score_account.blockSignals(True)
            self.score_account.setCurrentIndex(max(0, i2))
            self.score_account.blockSignals(False)
        else:
            self.score_account.blockSignals(True)
            self.score_account.setCurrentIndex(max(0, self.score_account.findText(
                active["name"] if active else "")))
            self.score_account.blockSignals(False)

    def _on_account_changed(self, _index: int) -> None:
        name = self.account_box.currentText()
        if name:
            self.cfg.set("active_account", name)
            self.cfg.save()
            self.win.log(f"当前投稿账号：{name}")

    def _save_score_rule(self, *_args) -> None:
        self.cfg.set("score_account_threshold", self.score_threshold.value())
        self.cfg.set("score_account", self.score_account.currentText())
        self.cfg.save()

    def add_account(self) -> None:
        from app.ui.login_dialog import LoginDialog
        cookie = Path(__file__).resolve().parents[2] / "cookies.json"
        dlg = LoginDialog(cookie, self, self.cfg)
        if dlg.exec():
            self._refresh_accounts()
            self.win.log("已添加账号，可切换后投稿")

    def _current_account(self) -> dict | None:
        from app import accounts as acc
        name = self.account_box.currentText()
        return acc.by_name(self.cfg, name) or acc.active_account(self.cfg)

    def _sync_cookie_in(self, acc: dict | None) -> Path:
        """把选中账号的 cookie 复制到 biliup 默认读取位置，返回根 cookie 路径。"""
        root_cookie = Path(__file__).resolve().parents[2] / "cookies.json"
        if acc and Path(acc.get("file", "")).is_file():
            try:
                import shutil
                import time as _t
                root_cookie.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(acc["file"], root_cookie)
                self._cookie_synced_at = root_cookie.stat().st_mtime
            except OSError:
                pass
        return root_cookie

    def _sync_cookie_back(self, acc: dict | None) -> None:
        """biliup 可能刷新了 token，把根 cookie 写回账号文件，避免下次失效。"""
        if not acc:
            return
        root_cookie = Path(__file__).resolve().parents[2] / "cookies.json"
        if not root_cookie.is_file():
            return
        try:
            import shutil
            if root_cookie.stat().st_mtime == getattr(self, "_cookie_synced_at", 0):
                return
            data = json.loads(root_cookie.read_text(encoding="utf-8"))
            has_token = ("access_token" in data
                         or "access_token" in (data.get("token_info") or {}))
            src = Path(acc["file"])
            if has_token:
                shutil.copy2(root_cookie, src)
                self.log_view.add(f"已保存账号「{acc['name']}」的刷新后登录态")
            else:
                # biliup 写回了不含 token 的网页 cookie，丢弃，恢复账号文件
                shutil.copy2(src, root_cookie)
        except (OSError, ValueError):
            pass

    def _upload_args(self, target: Path, title: str, cover: Path | None) -> list[str]:
        tags = self._normalized_tags() or ["直播切片"]
        args = ["upload", str(target), "--title", title,
                "--desc", self.desc_edit.text(),
                "--tid", self._selected_tid(),
                "--tag", ",".join(tags)]
        if cover and cover.is_file():
            args += ["--cover", str(cover)]
        return args

    def _ledger_path(self, path: str) -> str:
        try:
            return str(Path(path).resolve()).lower()
        except OSError:
            return str(path).lower()

    def _ledger_has(self, path: str) -> dict | None:
        ledger = self.cfg.get("upload_ledger") or {}
        return ledger.get(self._ledger_path(path))

    def _ledger_add(self, path: str, account: str, title: str = "") -> None:
        import time as _t
        ledger = dict(self.cfg.get("upload_ledger") or {})
        ledger[self._ledger_path(path)] = {"account": account,
                                           "title": title[:60],
                                           "at": int(_t.time())}
        if len(ledger) > 800:
            for k, _ in sorted(ledger.items(), key=lambda kv: kv[1].get("at", 0))[:200]:
                ledger.pop(k, None)
        self.cfg.set("upload_ledger", ledger)
        self.cfg.save()

    def _mark_uploaded(self, file_name: str, ok: bool, clip: dict | None = None,
                       project_out: str | None = None) -> None:
        target_project = project_out
        if clip and clip.get("project_out"):
            target_project = clip["project_out"]
        if not target_project:
            if not self.project:
                return
            target_project = self.project["out"]
        mf = Path(target_project) / "clips" / "clips.json"
        if not mf.is_file():
            return
        try:
            data = json.loads(mf.read_text(encoding="utf-8-sig"))
            for item in data.get("clips", []):
                if item.get("file") == file_name:
                    item["uploaded"] = bool(ok)
            mf.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        if ok and clip and bool(self.cfg.get("delete_after_upload")):
            video = Path(clip.get("path") or "")
            if video.is_file() and "_待发布" in str(video):
                try:
                    video.unlink()
                    self.log_view.add(f"已删除视频：{video.name}")
                except OSError:
                    pass

    def batch_upload(self) -> None:
        exe = self.exe_edit.text().strip()
        if not exe or not Path(exe).is_file():
            QMessageBox.warning(self, "找不到 biliup", "先选择 biliup.exe 的路径。")
            return
        if not self._cookie_ready():
            QMessageBox.warning(self, "需要重新登录",
                                "cookies.json 缺少 access_token，请先扫码登录。")
            return
        clips = [c for c in self.clips if Path(c.get("path", "")).is_file()
                 and (self.include_uploaded.isChecked() or not c.get("uploaded"))]
        if not clips:
            QMessageBox.information(self, "没有切片", "先生成切片。")
            return
        folder = self._project_out(clips[0]) or Path(".")
        interval = self.interval_spin.value()
        batch_max = max(1, self.batch_max_spin.value())
        self.cfg.set("upload_batch_max", batch_max)
        self.cfg.set("upload_interval", interval)
        self.cfg.save()
        self._save_publish_preset()
        self._remember_tags()
        self._store_current_form()

        def work(log, progress):
            done, failed = [], []
            rate_wait = 600
            for i, c in enumerate(clips, 1):
                stem = Path(c["name"]).stem
                pub = dict(c.get("publish") or {})
                title = (pub.get("title") or c.get("title") or stem)[:80]
                cover = Path(pub.get("cover") or c.get("cover") or
                             (folder / "covers" / f"{stem}.jpg"))
                seen = self._ledger_has(c["path"])
                if seen:
                    log(f"⤼ {stem} 已由「{seen.get('account')}」投过，跳过")
                    continue
                progress(f"上传 {i}/{len(clips)}：{stem}")
                from app import accounts as accmod
                acct, acct_locked = accmod.resolve_for_clip(self.cfg, c)
                self._sync_cookie_in(acct)
                prefix = ["-u", acct["file"]] if acct else []
                args = prefix + ["upload", str(c["path"]),
                        "--submit", str(self.cfg.get("submit_api") or "web"),
                        "--title", title,
                        "--desc", str(pub.get("desc") or ""),
                        "--tid", str(pub.get("tid") or self._selected_tid()),
                        "--tag", ",".join(pub.get("tags") or self._normalized_tags() or ["直播切片"])]
                if Path(cover).is_file():
                    args += ["--cover", str(cover)]

                attempts = 0
                while True:
                    p = subprocess.run([exe, *args], capture_output=True, text=True,
                                       encoding="utf-8", errors="replace", timeout=3600,
                                       cwd=str(Path(__file__).resolve().parents[2]),
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    out = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
                    limited, reason = _rate_limited(out)
                    if p.returncode == 0:
                        done.append(c["file"])
                        self._mark_uploaded(c["file"], True, c,
                                            c.get("project_out"))
                        self._ledger_add(c["path"], acct["name"] if acct else "-", title)
                        self._sync_cookie_back(acct)
                        log(f"✓ {stem}")
                        break
                    if limited and acct_locked:
                        log(f"✂ {stem} 已锁定账号「{acct['name'] if acct else '-'}」，不换号")
                    elif limited:
                        nxt = accmod.next_account(self.cfg, acct["name"] if acct else None, c)
                        if nxt and acct is not None and nxt["name"] != acct["name"] and attempts < 3:
                            attempts += 1
                            log(f"⚠ {reason}，切换到账号「{nxt['name']}」重试（{attempts}/3）")
                            acct = nxt
                            prefix = ["-u", acct["file"]]
                            i_cmd = args.index("-u")
                            args[i_cmd + 1] = acct["file"]
                            continue
                    if limited and "21566" in out:
                        failed.append(c["file"])
                        log(f"× {stem}：投稿过于频繁（21566），本次批量已停止，建议隔几小时再投")
                        return done, failed
                    if limited and attempts < 2:
                        attempts += 1
                        wait = 1800 if "21566" in out else rate_wait
                        log(f"⚠ {reason}，等待 {wait // 60} 分钟后重试（{attempts}/2）")
                        time.sleep(wait)
                        continue
                    failed.append(c["file"])
                    if limited:
                        log(f"× {stem}：仍被限流（{reason}），建议隔几小时再投")
                        return done, failed
                    log(f"× {stem}：{out[-300:]}")
                    break
                for line in out.splitlines()[-3:]:
                    if line.strip():
                        log(f"    {line.strip()[:160]}")
                if len(done) >= batch_max:
                    log(f"已达到本次上限 {batch_max} 个，剩余 {len(clips) - i} 个下次再传")
                    break
                if i < len(clips):
                    log(f"等待 {interval} 秒后继续…")
                    time.sleep(interval)
            return done, failed

        self.btn_batch_upload.setEnabled(False)
        self.cfg.save()
        self.win.run_job(work, on_ok=self._batch_upload_done,
                         on_fail=lambda m: (self.btn_batch_upload.setEnabled(True),
                                            QMessageBox.warning(self, "批量上传失败", m)),
                         label="批量上传…")

    def _batch_upload_done(self, result) -> None:
        self.btn_batch_upload.setEnabled(True)
        done, failed = result
        for file_name in done:
            self._mark_uploaded(file_name, True, clip)
            self._ledger_add(str(clip.get("path") or ""), acc["name"] if acc else "-",
                             self.title_edit.text().strip())
            self._sync_cookie_back(acc)
        self.reload_clips()
        self.win.log(f"批量上传结束：成功 {len(done)} 个，失败 {len(failed)} 个")
        QMessageBox.information(self, "批量上传完成",
                                f"成功 {len(done)} 个，失败 {len(failed)} 个。\n"
                                "详细的每一条结果见下方日志。")

    def _cookie_file(self) -> Path:
        acc = None
        try:
            acc = self._current_account()
        except Exception:  # noqa: BLE001
            acc = None
        if acc and Path(acc.get("file", "")).is_file():
            return Path(acc["file"])
        return Path(__file__).resolve().parents[2] / "cookies.json"

    def _cookie_ready(self) -> bool:
        path = self._cookie_file()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return False
        if "access_token" in data:
            return True
        return "access_token" in (data.get("token_info") or {})

    def open_covers(self) -> None:
        if not self.project:
            return
        folder = self._project_out(clips[0]) or Path(".") / "covers"
        c = self._current_clip()
        target = None
        if c:
            pub = c.get("publish") or {}
            cand = Path(pub.get("cover") or "") if pub.get("cover") else None
            if cand and cand.is_file():
                target = cand
            else:
                guess = folder / (Path(c["name"]).stem + ".jpg")
                if guess.is_file():
                    target = guess
        if not folder.is_dir() and not target:
            QMessageBox.information(self, "没有封面", "这个工程还没有生成过封面。")
            return
        try:
            if target is not None:
                subprocess.Popen(["explorer", "/select,", str(target)],
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                os.startfile(str(folder))
        except OSError as exc:  # noqa: BLE001
            QMessageBox.warning(self, "打不开", str(exc))

    def web_upload(self) -> None:
        c = self._current_clip()
        if not c:
            QMessageBox.information(self, "没有切片", "先选择要投稿的切片。")
            return
        values = self._form_values()
        tags = ",".join(values.get("tags") or [])
        self._persist_publish(c["file"], values)
        c["publish"] = values

        text = f"标题：{values.get('title') or Path(c['name']).stem}\n"
        text += f"简介：{values.get('desc') or ''}\n"
        text += f"标签：{tags}"
        QApplication.clipboard().setText(text)

        url = str(self.cfg.get("bili_upload_url")
                  or "https://member.bilibili.com/platform/upload/video/frame")
        QDesktopServices.openUrl(QUrl(url))

        target = Path(c["path"])
        try:
            subprocess.Popen(["explorer", "/select,", str(target)],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            pass

        self.log_view.add("已复制投稿信息到剪贴板，并打开网页投稿页")
        self.log_view.add(f"标题：{values.get('title')}")
        self.log_view.add(f"标签：{tags}")
        self.log_view.add(f"视频：{target}")
        cover = (c.get("publish") or {}).get("cover") or ""
        if cover and Path(cover).is_file():
            self.log_view.add(f"封面：{cover}")

    def upload(self) -> None:
        if not self._cookie_ready():
            QMessageBox.warning(
                self, "需要重新登录",
                "当前 cookies.json 缺少 access_token（网页扫码登录的格式）。\n"
                "biliup 投稿要求 TV 端登录信息，请点「扫码登录」重新扫一次。")
            return
        c = self._current_clip()
        if not c:
            QMessageBox.information(self, "没有切片", "先选择要投稿的切片。")
            return
        target = Path(c["path"])
        tags = self._normalized_tags()
        if not tags:
            tags = ["直播切片"]
        acc = self._current_account()
        self._sync_cookie_in(acc)
        prefix = ["-u", acc["file"]] if acc else []
        args = prefix + ["upload", str(target),
                "--submit", str(self.cfg.get("submit_api") or "web"),
                "--title", self.title_edit.text().strip() or c.get("title") or target.stem,
                "--desc", self.desc_edit.text(),
                "--tid", self._selected_tid(),
                "--tag", ",".join(tags)]
        if self.cover_path and Path(self.cover_path).is_file():
            args += ["--cover", str(self.cover_path)]
        self._save_publish_preset()
        self._remember_tags()
        work = self._run(args, f"上传 {target.name}…")
        if work:
            self.win.run_job(work, on_ok=lambda _: self.log_view.add("投稿请求已提交"),
                             on_fail=lambda m: self.log_view.add(f"投稿失败：{m}"))


class ProfilePage(BasePage):
    """选题画像：类型权重、偏好时长、钩子词。"""

    def __init__(self, win):
        super().__init__(win)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)

        top = QHBoxLayout()
        top.addWidget(QLabel("画像"))
        self.pick = QComboBox()
        self.pick.setMinimumWidth(220)
        self.pick.currentIndexChanged.connect(self._on_pick)
        top.addWidget(self.pick)
        btn_new = QPushButton("新建")
        btn_new.clicked.connect(self.new_profile)
        btn_del = QPushButton("删除")
        btn_del.clicked.connect(self.delete_profile)
        top.addWidget(btn_new)
        top.addWidget(btn_del)
        top.addStretch(1)
        lay.addLayout(top)
        lay.addWidget(muted("候选按这里的类型权重和偏好时长排序；语义选片也会带上这份画像。", 11))

        form = QGroupBox("基础")
        fl = QFormLayout(form)
        self.name_edit = QLineEdit()
        self.min_spin = QSpinBox()
        self.min_spin.setRange(5, 600)
        self.min_spin.setSuffix(" 秒")
        self.max_spin = QSpinBox()
        self.max_spin.setRange(10, 1200)
        self.max_spin.setSuffix(" 秒")
        dur_row = QHBoxLayout()
        dur_row.addWidget(self.min_spin)
        dur_row.addWidget(QLabel("—"))
        dur_row.addWidget(self.max_spin)
        dur_row.addStretch(1)
        self.hook_edit = QLineEdit()
        self.hook_edit.setPlaceholderText("逗号分隔，例如：不要, 居然, 凭什么")
        self.avoid_edit = QLineEdit()
        self.avoid_edit.setPlaceholderText("逗号分隔，例如：感谢, 下播, 广告")
        fl.addRow("名称", self.name_edit)
        fl.addRow("偏好时长", dur_row)
        fl.addRow("钩子词", self.hook_edit)
        fl.addRow("避开", self.avoid_edit)
        lay.addWidget(form)

        types_box = QGroupBox("内容类型与权重")
        tl = QVBoxLayout(types_box)
        self.type_table = QTableWidget(0, 2)
        self.type_table.setHorizontalHeaderLabels(["类型", "权重 0-1"])
        self.type_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.type_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.type_table.verticalHeader().setVisible(False)
        self.type_table.setMinimumHeight(180)
        tl.addWidget(self.type_table)
        tb = QHBoxLayout()
        add = QPushButton("添加类型")
        add.clicked.connect(lambda: self.type_table.insertRow(self.type_table.rowCount()))
        rm = QPushButton("删除选中")
        rm.clicked.connect(self._del_type)
        tb.addWidget(add)
        tb.addWidget(rm)
        tb.addStretch(1)
        tl.addLayout(tb)
        lay.addWidget(types_box, 1)

        bar = QHBoxLayout()
        bar.addStretch(1)
        save = QPushButton("保存画像")
        save.setObjectName("Primary")
        save.clicked.connect(self.save_current)
        bar.addWidget(save)
        lay.addLayout(bar)

        self._load_all()

    # ---------- 数据 ----------
    def _load_all(self) -> None:
        from app import profile as prof
        self.profiles = prof.load(self.cfg)
        self.pick.blockSignals(True)
        self.pick.clear()
        for p in self.profiles:
            self.pick.addItem(p["name"])
        active = prof.active(self.cfg)["name"]
        idx = max(0, self.pick.findText(active))
        self.pick.setCurrentIndex(idx)
        self.pick.blockSignals(False)
        self._apply(self.profiles[idx])

    def _apply(self, profile: dict) -> None:
        self.name_edit.setText(profile["name"])
        lo, hi = profile["preferred_seconds"]
        self.min_spin.setValue(int(lo))
        self.max_spin.setValue(int(hi))
        self.hook_edit.setText(", ".join(profile.get("hook_keywords") or []))
        self.avoid_edit.setText(", ".join(profile.get("avoid") or []))
        self.type_table.setRowCount(0)
        for kind, weight in (profile.get("types") or {}).items():
            row = self.type_table.rowCount()
            self.type_table.insertRow(row)
            self.type_table.setItem(row, 0, QTableWidgetItem(str(kind)))
            self.type_table.setItem(row, 1, QTableWidgetItem(f"{float(weight):.2f}"))

    def _collect(self) -> dict:
        types = {}
        for row in range(self.type_table.rowCount()):
            k = self.type_table.item(row, 0)
            v = self.type_table.item(row, 1)
            if not k or not k.text().strip():
                continue
            try:
                types[k.text().strip()] = float((v.text() if v else "0.5") or 0.5)
            except ValueError:
                types[k.text().strip()] = 0.5
        def split(text: str) -> list[str]:
            return [x.strip() for x in text.replace("，", ",").split(",") if x.strip()]
        return {
            "name": self.name_edit.text().strip() or "未命名",
            "preferred_seconds": [self.min_spin.value(), self.max_spin.value()],
            "types": types,
            "hook_keywords": split(self.hook_edit.text()),
            "avoid": split(self.avoid_edit.text()),
        }

    def _on_pick(self, index: int) -> None:
        if 0 <= index < len(getattr(self, "profiles", [])):
            self._apply(self.profiles[index])

    def _del_type(self) -> None:
        rows = sorted({i.row() for i in self.type_table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.type_table.removeRow(r)

    # ---------- 操作 ----------
    def save_current(self) -> None:
        from app import profile as prof
        profile = prof.normalize(self._collect())
        idx = self.pick.currentIndex()
        if 0 <= idx < len(self.profiles):
            self.profiles[idx] = profile
        else:
            self.profiles.append(profile)
        prof.save(self.cfg, self.profiles, profile["name"])
        self._load_all()
        self.win.log(f"画像已保存：{profile['name']}")

    def new_profile(self) -> None:
        from app import profile as prof
        self.profiles.append(prof.normalize({"name": f"画像 {len(self.profiles) + 1}"}))
        prof.save(self.cfg, self.profiles, self.profiles[-1]["name"])
        self._load_all()

    def delete_profile(self) -> None:
        from app import profile as prof
        if len(self.profiles) <= 1:
            QMessageBox.information(self, "至少留一个", "画像至少要保留一个。")
            return
        idx = self.pick.currentIndex()
        name = self.profiles[idx]["name"]
        self.profiles.pop(idx)
        prof.save(self.cfg, self.profiles, self.profiles[0]["name"])
        self._load_all()
        self.win.log(f"已删除画像：{name}")


class HotwordsPage(BasePage):
    """热词表：表格维护，支持常见误写替换。"""

    def __init__(self, win):
        super().__init__(win)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)

        title = QLabel("热词表")
        title.setStyleSheet("font-size:15px; font-weight:600;")
        lay.addWidget(title)
        lay.addWidget(muted(
            "转写时这些词会作为提示词喂给模型（相近发音优先识别成热词）；"
            "「常见误写」是确定性替换，转写完成后直接把误写改成热词。", 11))

        bar = QHBoxLayout()
        self.btn_add = QPushButton("添加一行")
        self.btn_add.clicked.connect(self.add_row)
        self.btn_del = QPushButton("删除选中")
        self.btn_del.clicked.connect(self.del_rows)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.load)
        self.btn_import = QPushButton("批量导入…")
        self.btn_import.clicked.connect(self.import_lines)
        self.btn_save = QPushButton("保存")
        self.btn_save.setObjectName("Primary")
        self.btn_save.clicked.connect(self.save)
        bar.addWidget(self.btn_add)
        bar.addWidget(self.btn_del)
        bar.addWidget(self.btn_refresh)
        bar.addWidget(self.btn_import)
        bar.addStretch(1)
        bar.addWidget(self.btn_save)
        lay.addLayout(bar)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["热词", "常见误写（逗号分隔）"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        lay.addWidget(self.table, 1)

        self.status = muted("", 11)
        lay.addWidget(self.status)
        self.load()

        from PySide6.QtCore import QTimer
        self._auto = QTimer(self)
        self._auto.setInterval(2000)
        self._auto.timeout.connect(self._auto_refresh)
        self._auto.start()

    def _signature(self) -> str:
        import json as _json
        return _json.dumps(self._raw_rules(), ensure_ascii=False, sort_keys=True)

    def _raw_rules(self) -> list[dict]:
        raw = list(self.cfg.get("hotword_rules") or [])
        if not raw:
            legacy = [str(w).strip() for w in (self.cfg.get("hotwords") or []) if str(w).strip()]
            raw = [{"word": w, "aliases": []} for w in legacy]
        return raw

    def _rules(self) -> list[dict]:
        raw = list(self.cfg.get("hotword_rules") or [])
        if not raw:
            legacy = [str(w).strip() for w in (self.cfg.get("hotwords") or []) if str(w).strip()]
            raw = [{"word": w, "aliases": []} for w in legacy]
        return raw

    def on_show(self) -> None:
        self.load()

    def _auto_refresh(self) -> None:
        if not self.isVisible():
            return
        if self.table.state() == QTableWidget.EditingState:
            return
        if self._signature() != getattr(self, "_loaded_sig", None):
            self.load()
            self.status.setText(f"{self.table.rowCount()} 条（已自动刷新）")

    def load(self) -> None:
        rules = self._rules()
        self._loaded_sig = self._signature()
        self.table.setRowCount(0)
        for r in rules:
            self.add_row(r.get("word", ""), ", ".join(r.get("aliases") or []))
        self.status.setText(f"共 {len(rules)} 条")

    def add_row(self, word: str = "", aliases: str = "") -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(word))
        self.table.setItem(row, 1, QTableWidgetItem(aliases))

    def del_rows(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        if not rows:
            last = self.table.rowCount() - 1
            if last >= 0:
                self.table.removeRow(last)

    def import_lines(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getMultiLineText(
            self, "批量导入", "一行一个热词（可写成：热词,误写1,误写2）", "")
        if not ok or not text.strip():
            return
        for line in text.splitlines():
            parts = [p.strip() for p in line.replace("，", ",").split(",") if p.strip()]
            if parts:
                self.add_row(parts[0], ", ".join(parts[1:]))
        self.status.setText(f"共 {self.table.rowCount()} 条（未保存）")

    def save(self) -> None:
        rules = []
        for row in range(self.table.rowCount()):
            word_item = self.table.item(row, 0)
            alias_item = self.table.item(row, 1)
            word = (word_item.text() if word_item else "").strip()
            if not word:
                continue
            aliases = [a.strip() for a in (alias_item.text() if alias_item else "").replace("，", ",").split(",")
                       if a.strip()]
            rules.append({"word": word, "aliases": aliases})
        self.cfg.set("hotword_rules", rules)
        self.cfg.set("hotwords", [r["word"] for r in rules])
        self.cfg.save()
        self.status.setText(f"已保存 {len(rules)} 条")
        self.win.log(f"热词表已保存：{len(rules)} 条")


class SettingsPage(BasePage):
    def __init__(self, win):
        super().__init__(win)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)

        api = QGroupBox("语义选片（DeepSeek）")
        f1 = QFormLayout(api)
        self.base_edit = QLineEdit(str(self.cfg.get("llm_base_url")))
        self.model_edit = QLineEdit(str(self.cfg.get("llm_model")))
        self.key_edit = QLineEdit(self.cfg.api_key)
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("sk-...（用 DPAPI 加密保存）")
        self.conc_spin = QSpinBox()
        self.conc_spin.setRange(1, 16)
        self.conc_spin.setValue(int(self.cfg.get("llm_concurrency")))
        self.chunk_spin = QSpinBox()
        self.chunk_spin.setRange(2, 30)
        self.chunk_spin.setValue(int(self.cfg.get("llm_chunk_minutes")))
        self.score_spin = QDoubleSpinBox()
        self.score_spin.setRange(1, 10)
        self.score_spin.setValue(float(self.cfg.get("llm_min_score")))
        f1.addRow("Base URL", self.base_edit)
        f1.addRow("模型", self.model_edit)
        f1.addRow("API Key", self.key_edit)
        f1.addRow("并发", self.conc_spin)
        f1.addRow("分块（分钟）", self.chunk_spin)
        f1.addRow("最低分", self.score_spin)
        self.auto_semantic = QCheckBox("分析时自动语义选片（顺带生成金句/类型/标题）")
        self.auto_semantic.setChecked(bool(self.cfg.get("auto_semantic")))
        f1.addRow("", self.auto_semantic)
        lay.addWidget(api)

        paths = QGroupBox("路径")
        f2 = QFormLayout(paths)
        self.rec_edit = QLineEdit(str(self.cfg.get("recording_root")))
        self.out_edit = QLineEdit(str(self.cfg.get("output_root")))
        self.model_dir_edit = QLineEdit(str(self.cfg.get("model_dir")))
        self.ffmpeg_edit = QLineEdit(str(self.cfg.get("ffmpeg_dir")))
        self.vlc_edit = QLineEdit(str(self.cfg.get("vlc_dir")))
        self.vout_box = QComboBox()
        for label, value in (("自动（默认）", ""), ("OpenGL", "opengl"),
                             ("GDI（最稳）", "wingdi"), ("Direct3D9", "direct3d9")):
            self.vout_box.addItem(label, value)
        idx = self.vout_box.findData(str(self.cfg.get("vlc_vout") or ""))
        self.vout_box.setCurrentIndex(max(0, idx))
        for label, edit in (("录播根目录", self.rec_edit), ("输出根目录", self.out_edit),
                            ("ASR 模型", self.model_dir_edit), ("FFmpeg 目录", self.ffmpeg_edit),
                            ("VLC 目录", self.vlc_edit)):
            row = QHBoxLayout()
            row.addWidget(edit, 1)
            b = QPushButton("…")
            b.setFixedWidth(32)
            b.clicked.connect(lambda _=False, e=edit: self._pick_dir(e))
            row.addWidget(b)
            f2.addRow(label, row)
        f2.addRow("视频输出", self.vout_box)
        self.enc_box = QComboBox()
        for label, value in (("自动（优先显卡）", "auto"), ("CPU（libx264）", "cpu"),
                             ("显卡（NVENC）", "nvenc")):
            self.enc_box.addItem(label, value)
        idx_enc = self.enc_box.findData(str(self.cfg.get("encoder") or "auto"))
        self.enc_box.setCurrentIndex(max(0, idx_enc))
        f2.addRow("切片编码", self.enc_box)
        self.submit_box = QComboBox()
        for label, value in (("网页接口（默认）", "web"), ("APP 接口", "app")):
            self.submit_box.addItem(label, value)
        idx_sub = self.submit_box.findData(str(self.cfg.get("submit_api") or "web"))
        self.submit_box.setCurrentIndex(max(0, idx_sub))
        f2.addRow("投稿接口", self.submit_box)
        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(1, 4)
        self.workers_spin.setValue(int(self.cfg.get("clip_workers") or 2))
        self.workers_spin.setSuffix(" 路并行")
        f2.addRow("切片并发", self.workers_spin)
        lay.addWidget(paths)

        asr = QGroupBox("转写")
        f3 = QFormLayout(asr)
        self.device_box = QComboBox()
        for key, label in (("auto", "自动（GPU0）"), ("cuda:0", "GPU0 · RTX 3070 Ti 8G"),
                           ("cuda:1", "GPU1 · RTX 3050 6G"),
                           ("dual", "双卡（ASR:GPU0 + 对齐:GPU1）"),
                           ("cpu", "CPU")):
            self.device_box.addItem(label, key)
        idx = self.device_box.findData(self.cfg.get("asr_device"))
        self.device_box.setCurrentIndex(max(0, idx))
        self.lang_edit = QLineEdit(str(self.cfg.get("language")))
        self.engine_box = QComboBox()
        self.engine_box.addItem("Whisper large-v3-turbo（最快）", "whisper")
        self.engine_box.addItem("Qwen3-ASR 本地（更准）", "qwen3")
        idx_e = self.engine_box.findData(str(self.cfg.get("asr_engine") or "whisper"))
        self.engine_box.setCurrentIndex(max(0, idx_e))
        f3.addRow("引擎", self.engine_box)
        self.size_box = QComboBox()
        for key, label in (("0.6b", "0.6B（快，约 1.6GB 显存）"),
                           ("1.7b", "1.7B（更准，约 4.1GB 显存）")):
            self.size_box.addItem(label, key)
        idx_sz = self.size_box.findData(str(self.cfg.get("asr_model_size") or "0.6b"))
        self.size_box.setCurrentIndex(max(0, idx_sz))
        f3.addRow("模型规模", self.size_box)
        f3.addRow("设备", self.device_box)
        f3.addRow("语言", self.lang_edit)
        self.min_cand_spin = QSpinBox()
        self.min_cand_spin.setRange(0, 120)
        self.min_cand_spin.setSuffix(" 秒")
        self.min_cand_spin.setSpecialValueText("不过滤")
        self.min_cand_spin.setValue(int(self.cfg.get("cand_min_seconds") or 0))
        f3.addRow("最短候选", self.min_cand_spin)
        self.spk_count = QSpinBox()
        self.spk_count.setRange(0, 6)
        self.spk_count.setSpecialValueText("自动")
        self.spk_count.setValue(int(self.cfg.get("speaker_count") or 0))
        f3.addRow("说话人数", self.spk_count)
        self.spk_mode = QComboBox()
        for key, label in (("off", "不显示"), ("prefix", "名前缀"),
                           ("color", "分色"), ("both", "前缀+分色")):
            self.spk_mode.addItem(label, key)
        i_spk = self.spk_mode.findData(str(self.cfg.get("speaker_mode") or "color"))
        self.spk_mode.setCurrentIndex(max(0, i_spk))
        f3.addRow("分轨显示", self.spk_mode)
        self.trim_chk = QCheckBox("生成切片时自动剪掉静音停顿")
        self.trim_chk.setChecked(self.cfg.get("trim_silence") is not False)
        f3.addRow("静音", self.trim_chk)
        self.gap_spin = QDoubleSpinBox()
        self.gap_spin.setRange(0.3, 3.0)
        self.gap_spin.setSingleStep(0.1)
        self.gap_spin.setDecimals(1)
        self.gap_spin.setSuffix(" 秒以上")
        self.gap_spin.setValue(float(self.cfg.get("silence_gap") or 0.8))
        f3.addRow("判定停顿", self.gap_spin)
        self.aligner_chk = QCheckBox("启用强制对齐（词级时间码，约多占 2–3GB 显存）")
        self.aligner_chk.setChecked(self.cfg.get("qwen_aligner") is not False)
        f3.addRow("对齐", self.aligner_chk)
        f3.addRow("", muted("Qwen3-ASR 是本地模型，不产生 API 费用；首次加载约 8 秒。", 11))
        lay.addWidget(asr)

        sub = QGroupBox("字幕样式")
        f4 = QFormLayout(sub)
        self.font_box = QComboBox()
        self.font_box.setEditable(True)
        bundled, choices = all_choices()
        self.font_box.addItems(choices)
        current_font = str(self.cfg.get("ass_font") or "Source Han Sans SC")
        if self.font_box.findText(current_font) < 0:
            self.font_box.addItem(current_font)
        self.font_box.setCurrentText(current_font)
        self.font_preview = SubtitlePreview()
        self.font_preview.setToolTip("白底预览：字幕本身是白色，重点看描边和阴影")
        self.font_box.currentTextChanged.connect(
            lambda t: self.font_preview.set_style(family=t))
        f4.addRow("字体", self.font_box)
        f4.addRow("预览", self.font_preview)
        self.text_btn = ColorButton(str(self.cfg.get("ass_text_color")))
        self.text_btn.setFixedWidth(140)
        row_tc = QHBoxLayout()
        row_tc.addWidget(self.text_btn)
        row_tc.addStretch(1)
        f4.addRow("文字颜色", row_tc)
        self.font_spin = QSpinBox()
        self.font_spin.setRange(24, 140)
        self.font_spin.setValue(int(self.cfg.get("ass_font_size")))
        self.font_spin.setSuffix(" px")
        self.margin_spin = QSpinBox()
        self.margin_spin.setRange(0, 400)
        self.margin_spin.setValue(int(self.cfg.get("ass_margin_v")))
        self.margin_spin.setSuffix(" px")
        self.chars_spin = QSpinBox()
        self.chars_spin.setRange(8, 40)
        self.chars_spin.setValue(int(self.cfg.get("ass_max_chars")))
        self.chars_spin.setSuffix(" 字")
        f4.addRow("字号（1080p 基准）", self.font_spin)
        f4.addRow("底部距离", self.margin_spin)
        f4.addRow("单行最多", self.chars_spin)
        self.outline_spin = QSpinBox()
        self.outline_spin.setRange(0, 10)
        self.outline_spin.setValue(int(self.cfg.get("ass_outline_size")))
        self.outline_spin.setSuffix(" px")
        self.outline_btn = ColorButton(str(self.cfg.get("ass_outline_color")))
        self.shadow_spin = QSpinBox()
        self.shadow_spin.setRange(0, 10)
        self.shadow_spin.setValue(int(self.cfg.get("ass_shadow_size")))
        self.shadow_spin.setSuffix(" px")
        self.shadow_btn = ColorButton(str(self.cfg.get("ass_shadow_color")))
        f4.addRow("描边粗细", self.outline_spin)
        self.outline_btn.setFixedWidth(140)
        row_oc = QHBoxLayout()
        row_oc.addWidget(self.outline_btn)
        row_oc.addStretch(1)
        f4.addRow("描边颜色", row_oc)
        f4.addRow("阴影大小", self.shadow_spin)
        self.shadow_btn.setFixedWidth(140)
        row_sc = QHBoxLayout()
        row_sc.addWidget(self.shadow_btn)
        row_sc.addStretch(1)
        f4.addRow("阴影颜色", row_sc)
        self._sync_preview()
        for w in (self.font_box, self.font_spin, self.margin_spin, self.outline_spin, self.shadow_spin):
            (w.currentTextChanged if w is self.font_box else w.valueChanged).connect(self._sync_preview)
        self.outline_btn.colorChanged.connect(self._sync_preview)
        self.shadow_btn.colorChanged.connect(self._sync_preview)
        self.text_btn.colorChanged.connect(self._sync_preview)
        lay.addWidget(sub)

        por = QGroupBox("竖屏 / 背景")
        fp = QFormLayout(por)
        self.por_check = QCheckBox("竖屏素材合成到背景（视频靠左，字幕按合成预设）")
        self.por_check.setChecked(bool(self.cfg.get("portrait_composite")))
        fp.addRow("", self.por_check)
        self.bg_edit = QLineEdit(str(self.cfg.get("portrait_bg") or ""))
        self.bg_edit.setPlaceholderText("留空则用内置 assets/preview-bg.jpg")
        bgb = QPushButton("选择图片…")
        bgb.clicked.connect(self._pick_bg)
        bg_row = QHBoxLayout()
        bg_row.addWidget(self.bg_edit, 1)
        bg_row.addWidget(bgb)
        fp.addRow("背景图", bg_row)

        self.por_preview = PortraitPreview()
        fp.addRow("预览", self.por_preview)
        self.por_preview_tip = muted("", 11)
        self.por_preview_tip.setWordWrap(True)
        fp.addRow("", self.por_preview_tip)

        lay.addWidget(por)

        # ---- 竖屏字幕（不合成时显示） ----
        self.por_sub = QGroupBox("竖屏字幕（不合成背景时使用）")
        fpr = QFormLayout(self.por_sub)
        self.por_size = QSpinBox()
        self.por_size.setRange(20, 120)
        self.por_size.setValue(int(self.cfg.get("portrait_font_size")))
        self.por_size.setSuffix(" px")
        self.por_margin = QSpinBox()
        self.por_margin.setRange(10, 600)
        self.por_margin.setValue(int(self.cfg.get("portrait_margin_v")))
        self.por_margin.setSuffix(" px")
        self.por_chars = QSpinBox()
        self.por_chars.setRange(6, 40)
        self.por_chars.setValue(int(self.cfg.get("portrait_max_chars")))
        self.por_chars.setSuffix(" 字")
        self.por_offset = QSpinBox()
        self.por_offset.setRange(-300, 300)
        self.por_offset.setValue(int(self.cfg.get("portrait_offset_x")))
        self.por_offset.setSuffix(" px")
        prow = QHBoxLayout()
        prow.addWidget(self.por_size)
        prow.addWidget(QLabel("底部"))
        prow.addWidget(self.por_margin)
        prow.addWidget(QLabel("单行"))
        prow.addWidget(self.por_chars)
        prow.addWidget(QLabel("水平"))
        prow.addWidget(self.por_offset)
        prow.addStretch(1)
        fpr.addRow("字幕", prow)

        self.por_align = QComboBox()
        for label, value in (("居中", "center"), ("左对齐", "left"), ("右对齐", "right")):
            self.por_align.addItem(label, value)
        idx_pa = self.por_align.findData(str(self.cfg.get("portrait_align") or "center"))
        self.por_align.setCurrentIndex(max(0, idx_pa))
        fpr.addRow("对齐", self.por_align)

        self.por_text = ColorButton(str(self.cfg.get("portrait_text_color")))
        self.por_outline = ColorButton(str(self.cfg.get("portrait_outline_color")))
        self.por_shadow = ColorButton(str(self.cfg.get("portrait_shadow_color")))
        for w in (self.por_text, self.por_outline, self.por_shadow):
            w.setMaximumWidth(200)
        colors = QHBoxLayout()
        colors.addWidget(QLabel("文字"))
        colors.addWidget(self.por_text)
        colors.addWidget(QLabel("描边"))
        colors.addWidget(self.por_outline)
        colors.addWidget(QLabel("阴影"))
        colors.addWidget(self.por_shadow)
        colors.addStretch(1)
        fpr.addRow("颜色", colors)

        self.por_outline_size = QSpinBox()
        self.por_outline_size.setRange(0, 12)
        self.por_outline_size.setValue(int(self.cfg.get("portrait_outline_size")))
        self.por_shadow_size = QSpinBox()
        self.por_shadow_size.setRange(0, 12)
        self.por_shadow_size.setValue(int(self.cfg.get("portrait_shadow_size")))
        srow = QHBoxLayout()
        srow.addWidget(QLabel("描边"))
        srow.addWidget(self.por_outline_size)
        srow.addWidget(QLabel("阴影"))
        srow.addWidget(self.por_shadow_size)
        srow.addStretch(1)
        fpr.addRow("粗细", srow)
        lay.addWidget(self.por_sub)

        # ---- 合成字幕（启用合成时显示） ----
        self.comp_box = QGroupBox("合成字幕（合成到背景时使用）")
        fc = QFormLayout(self.comp_box)
        self.blur_slider = QSlider(Qt.Horizontal)
        self.blur_slider.setRange(0, 40)
        self.blur_slider.setValue(int(self.cfg.get("portrait_blur")))
        self.blur_val = muted(str(self.cfg.get("portrait_blur")), 11)
        self.blur_slider.valueChanged.connect(lambda v: self.blur_val.setText(str(v)))
        blur_row = QHBoxLayout()
        blur_row.addWidget(self.blur_slider, 1)
        blur_row.addWidget(self.blur_val)
        fc.addRow("背景模糊", blur_row)

        self.comp_size = QSpinBox()
        self.comp_size.setRange(20, 140)
        self.comp_size.setValue(int(self.cfg.get("comp_font_size")))
        self.comp_size.setSuffix(" px")
        self.comp_margin = QSpinBox()
        self.comp_margin.setRange(0, 700)
        self.comp_margin.setValue(int(self.cfg.get("comp_margin_v")))
        self.comp_margin.setSuffix(" px")
        self.comp_chars = QSpinBox()
        self.comp_chars.setRange(6, 40)
        self.comp_chars.setValue(int(self.cfg.get("comp_max_chars")))
        self.comp_chars.setSuffix(" 字")
        crow = QHBoxLayout()
        crow.addWidget(self.comp_size)
        crow.addWidget(QLabel("底部"))
        crow.addWidget(self.comp_margin)
        crow.addWidget(QLabel("单行"))
        crow.addWidget(self.comp_chars)
        crow.addStretch(1)
        fc.addRow("字幕", crow)

        self.comp_offset = QSpinBox()
        self.comp_offset.setRange(-600, 600)
        self.comp_offset.setValue(int(self.cfg.get("comp_offset_x")))
        self.comp_offset.setSuffix(" px")
        orow = QHBoxLayout()
        orow.addWidget(self.comp_offset)
        orow.addWidget(muted("负值左移、正值右移（相对画面中心）", 11))
        orow.addStretch(1)
        fc.addRow("水平偏移", orow)

        self.comp_align = QComboBox()
        for label, value in (("居中", "center"), ("左对齐", "left"), ("右对齐", "right")):
            self.comp_align.addItem(label, value)
        idx_ca = self.comp_align.findData(str(self.cfg.get("comp_align") or "center"))
        self.comp_align.setCurrentIndex(max(0, idx_ca))
        fc.addRow("对齐", self.comp_align)
        self.comp_avoid = QCheckBox("自动避开视频区（字幕只在背景区域排版）")
        self.comp_avoid.setChecked(bool(self.cfg.get("comp_avoid_video")))
        fc.addRow("", self.comp_avoid)

        self.comp_text = ColorButton(str(self.cfg.get("comp_text_color")))
        self.comp_outline = ColorButton(str(self.cfg.get("comp_outline_color")))
        self.comp_shadow = ColorButton(str(self.cfg.get("comp_shadow_color")))
        for w in (self.comp_text, self.comp_outline, self.comp_shadow):
            w.setMaximumWidth(180)
        ccol = QHBoxLayout()
        ccol.addWidget(QLabel("文字"))
        ccol.addWidget(self.comp_text)
        ccol.addWidget(QLabel("描边"))
        ccol.addWidget(self.comp_outline)
        ccol.addWidget(QLabel("阴影"))
        ccol.addWidget(self.comp_shadow)
        ccol.addStretch(1)
        fc.addRow("颜色", ccol)

        self.comp_outline_size = QSpinBox()
        self.comp_outline_size.setRange(0, 12)
        self.comp_outline_size.setValue(int(self.cfg.get("comp_outline_size")))
        self.comp_shadow_size = QSpinBox()
        self.comp_shadow_size.setRange(0, 12)
        self.comp_shadow_size.setValue(int(self.cfg.get("comp_shadow_size")))
        cr = QHBoxLayout()
        cr.addWidget(QLabel("描边"))
        cr.addWidget(self.comp_outline_size)
        cr.addWidget(QLabel("阴影"))
        cr.addWidget(self.comp_shadow_size)
        cr.addStretch(1)
        fc.addRow("粗细", cr)
        lay.addWidget(self.comp_box)

        for w in (self.blur_slider, self.por_size, self.por_margin, self.por_chars,
                  self.por_offset, self.por_outline_size, self.por_shadow_size,
                  self.comp_size, self.comp_margin, self.comp_chars, self.comp_offset,
                  self.comp_outline_size, self.comp_shadow_size):
            w.valueChanged.connect(self._sync_por_preview)
        for w in (self.por_text, self.por_outline, self.por_shadow,
                  self.comp_text, self.comp_outline, self.comp_shadow):
            w.colorChanged.connect(self._sync_por_preview)
        self.bg_edit.textChanged.connect(self._sync_por_preview)
        self.por_check.toggled.connect(self._sync_por_preview)
        self.por_align.currentIndexChanged.connect(self._sync_por_preview)
        self.comp_avoid.toggled.connect(self._sync_por_preview)
        self.comp_align.currentIndexChanged.connect(self._sync_por_preview)
        self.por_check.toggled.connect(self._toggle_sub_groups)
        self._toggle_sub_groups()
        self._sync_por_preview()

        bar = QHBoxLayout()
        self.btn_test = QPushButton("测试 API 连接")
        self.btn_test.clicked.connect(self.test_api)
        save = QPushButton("保存设置")
        save.setObjectName("Primary")
        save.clicked.connect(self.save)
        bar.addWidget(self.btn_test)
        bar.addStretch(1)
        bar.addWidget(save)
        lay.addLayout(bar)
        lay.addWidget(self._build_env_group())
        lay.addStretch(1)

        # 除字幕相关控件外，滚轮一律不生效，避免误触改值
        allowed = {w for w in (
            getattr(self, "font_spin", None), getattr(self, "margin_spin", None),
            getattr(self, "chars_spin", None), getattr(self, "por_size", None),
            getattr(self, "por_margin", None), getattr(self, "por_chars", None),
            getattr(self, "por_offset", None), getattr(self, "por_outline_size", None),
            getattr(self, "por_shadow_size", None), getattr(self, "comp_size", None),
            getattr(self, "comp_margin", None), getattr(self, "comp_chars", None),
            getattr(self, "comp_offset", None), getattr(self, "comp_outline_size", None),
            getattr(self, "comp_shadow_size", None), getattr(self, "blur_slider", None),
        ) if w is not None}
        guard = WheelGuard(self)
        for widget in (self.findChildren(QAbstractSpinBox) + self.findChildren(QComboBox)):
            if widget not in allowed:
                widget.installEventFilter(guard)
        self._wheel_guard = guard

    def _sync_preview(self, *_args) -> None:
        self.font_preview.set_style(
            family=self.font_box.currentText(),
            size=self.font_spin.value(),
            margin_v=self.margin_spin.value(),
            outline=self.outline_spin.value(),
            outline_color=self.outline_btn.color(),
            shadow=self.shadow_spin.value(),
            shadow_color=self.shadow_btn.color(),
            text_color=self.text_btn.color(),
        )

    def _toggle_sub_groups(self, *_args) -> None:
        composite = self.por_check.isChecked()
        if hasattr(self, "por_preview_tip"):
            if composite:
                self.por_preview_tip.setText(
                    "预览的是「合成字幕」预设（竖屏合成才生效）；横屏素材实际用「字幕样式」那套")
            else:
                self.por_preview_tip.setText(
                    "预览的是「竖屏字幕」预设（不合成背景时生效）")
        self.por_sub.setVisible(not composite)
        self.comp_box.setVisible(composite)

    def _sync_por_preview(self, *_args) -> None:
        if not hasattr(self, "por_preview"):
            return
        composite = self.por_check.isChecked()
        if composite:
            # 合成到背景：用普通字幕预设
            self.por_preview.set_style(
                mode="composite",
                bg_path=self.bg_edit.text().strip(),
                blur=self.blur_slider.value(),
                size=self.comp_size.value(),
                margin_v=self.comp_margin.value(),
                max_chars=self.comp_chars.value(),
                offset_x=self.comp_offset.value(),
                align=str(self.comp_align.currentData() or "center"),
                avoid=bool(self.comp_avoid.isChecked()),
                text_color=self.comp_text.color(),
                outline=self.comp_outline_size.value(),
                outline_color=self.comp_outline.color(),
                shadow=self.comp_shadow_size.value(),
                shadow_color=self.comp_shadow.color(),
            )
        else:
            # 不合成：用竖屏字幕预设
            self.por_preview.set_style(
                mode="plain",
                bg_path=self.bg_edit.text().strip(),
                blur=self.blur_slider.value(),
                size=self.por_size.value(),
                margin_v=self.por_margin.value(),
                max_chars=self.por_chars.value(),
                offset_x=self.por_offset.value(),
                align=str(self.por_align.currentData() or "center"),
                text_color=self.por_text.color(),
                outline=self.por_outline_size.value(),
                outline_color=self.por_outline.color(),
                shadow=self.por_shadow_size.value(),
                shadow_color=self.por_shadow.color(),
            )

    def _pick_bg(self) -> None:
        f, _ = QFileDialog.getOpenFileName(self, "选择背景图", "",
                                           "图片 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if f:
            self.bg_edit.setText(f)

    def _pick_dir(self, edit: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, "选择目录", edit.text())
        if d:
            edit.setText(d)

    def _build_env_group(self) -> None:
        from app import downloader as dl
        box = QGroupBox("环境 / 首次安装")
        lay = QVBoxLayout(box)
        self.env_rows: dict[str, QLabel] = {}
        form = QFormLayout()
        for item in dl.check_env(self.cfg):
            lab = QLabel("")
            self.env_rows[item["key"]] = lab
            form.addRow(item["label"], lab)
        lay.addLayout(form)
        row = QHBoxLayout()
        self.inc17 = QCheckBox("同时下载 1.7B 模型（约 4.4GB，可选）")
        row.addWidget(self.inc17)
        row.addStretch(1)
        self.btn_install = QPushButton("一键下载缺失项")
        self.btn_install.setObjectName("Primary")
        self.btn_install.clicked.connect(self.install_missing)
        row.addWidget(self.btn_install)
        lay.addLayout(row)
        lay.addWidget(muted("下载走 hf-mirror，失败自动换官方源；FFmpeg 约 100MB，模型 3–8GB。", 11))
        self.env_box = box
        self._refresh_env()
        return box

    def _refresh_env(self) -> None:
        from app import downloader as dl
        items = dl.check_env(self.cfg)
        have17 = any(i["key"] == "qwen17" and i["ok"] for i in items)
        if hasattr(self, "inc17"):
            self.inc17.setVisible(not have17)
        for item in items:
            lab = self.env_rows.get(item["key"])
            if lab is None:
                continue
            if item["ok"]:
                lab.setText(f"✓ {item['detail']}")
                lab.setStyleSheet("color:#178a3a;")
            else:
                lab.setText(f"✗ {item['detail']}")
                lab.setStyleSheet("color:#c0392b;")

    def install_missing(self) -> None:
        from app import downloader as dl
        missing = dl.missing_keys(self.cfg)
        if not missing:
            QMessageBox.information(self, "环境完整", "所有组件都已安装。")
            return
        full = self.inc17.isChecked()
        self.btn_install.setEnabled(False)

        def work(log, progress):
            dl.install_all(self.cfg, full=full, log=log, progress=progress)
            return dl.check_env(self.cfg)

        def done(items):
            self.btn_install.setEnabled(True)
            self._refresh_env()
            self.win.refresh_health()
            self.win.log("环境安装完成，可关闭本页重新打开确认状态")

        self.win.run_job(work, on_ok=done,
                         on_fail=lambda m: (self.btn_install.setEnabled(False),
                                            QMessageBox.warning(self, "安装失败", m)),
                         label="安装缺失组件…")

    def collect(self) -> None:
        self.cfg.set("llm_base_url", self.base_edit.text().strip())
        self.cfg.set("llm_model", self.model_edit.text().strip())
        self.cfg.api_key = self.key_edit.text().strip()
        self.cfg.set("llm_concurrency", self.conc_spin.value())
        self.cfg.set("llm_chunk_minutes", self.chunk_spin.value())
        self.cfg.set("llm_min_score", self.score_spin.value())
        self.cfg.set("auto_semantic", self.auto_semantic.isChecked())
        self.cfg.set("recording_root", self.rec_edit.text().strip())
        self.cfg.set("output_root", self.out_edit.text().strip())
        self.cfg.set("model_dir", self.model_dir_edit.text().strip())
        self.cfg.set("ffmpeg_dir", self.ffmpeg_edit.text().strip())
        self.cfg.set("vlc_dir", self.vlc_edit.text().strip())
        self.cfg.set("portrait_composite", self.por_check.isChecked())
        self.cfg.set("portrait_bg", self.bg_edit.text().strip())
        self.cfg.set("portrait_blur", self.blur_slider.value())
        self.cfg.set("portrait_font_size", self.por_size.value())
        self.cfg.set("portrait_margin_v", self.por_margin.value())
        self.cfg.set("portrait_max_chars", self.por_chars.value())
        self.cfg.set("portrait_text_color", self.por_text.color())
        self.cfg.set("portrait_outline_color", self.por_outline.color())
        self.cfg.set("portrait_shadow_color", self.por_shadow.color())
        self.cfg.set("portrait_outline_size", self.por_outline_size.value())
        self.cfg.set("portrait_shadow_size", self.por_shadow_size.value())
        self.cfg.set("portrait_offset_x", self.por_offset.value())
        self.cfg.set("comp_font_size", self.comp_size.value())
        self.cfg.set("comp_margin_v", self.comp_margin.value())
        self.cfg.set("comp_max_chars", self.comp_chars.value())
        self.cfg.set("comp_offset_x", self.comp_offset.value())
        self.cfg.set("comp_text_color", self.comp_text.color())
        self.cfg.set("comp_outline_color", self.comp_outline.color())
        self.cfg.set("comp_shadow_color", self.comp_shadow.color())
        self.cfg.set("comp_outline_size", self.comp_outline_size.value())
        self.cfg.set("comp_shadow_size", self.comp_shadow_size.value())
        self.cfg.set("comp_align", self.comp_align.currentData())
        self.cfg.set("comp_avoid_video", self.comp_avoid.isChecked())
        self.cfg.set("portrait_align", self.por_align.currentData())
        self.cfg.set("vlc_vout", self.vout_box.currentData())
        self.cfg.set("encoder", self.enc_box.currentData())
        self.cfg.set("clip_workers", self.workers_spin.value())
        self.cfg.set("submit_api", self.submit_box.currentData())
        self.cfg.set("asr_engine", self.engine_box.currentData())
        self.cfg.set("asr_model_size", self.size_box.currentData())
        self.cfg.set("asr_device", self.device_box.currentData())
        self.cfg.set("qwen_aligner", self.aligner_chk.isChecked())
        self.cfg.set("language", self.lang_edit.text().strip() or "zh")
        self.cfg.set("cand_min_seconds", self.min_cand_spin.value())
        self.cfg.set("trim_silence", self.trim_chk.isChecked())
        self.cfg.set("silence_gap", round(self.gap_spin.value(), 1))
        self.cfg.set("speaker_count", self.spk_count.value())
        self.cfg.set("speaker_mode", self.spk_mode.currentData())
        self.cfg.set("ass_font", self.font_box.currentText())
        self.cfg.set("ass_font_size", self.font_spin.value())
        self.cfg.set("ass_margin_v", self.margin_spin.value())
        self.cfg.set("ass_max_chars", self.chars_spin.value())
        self.cfg.set("ass_text_color", self.text_btn.color())
        self.cfg.set("ass_outline_size", self.outline_spin.value())
        self.cfg.set("ass_outline_color", self.outline_btn.color())
        self.cfg.set("ass_shadow_size", self.shadow_spin.value())
        self.cfg.set("ass_shadow_color", self.shadow_btn.color())
        self.cfg.save()

    def save(self) -> None:
        self.collect()
        self.win.engine = eng.Engine(self.cfg.get("ffmpeg_dir"), self.cfg.get("model_dir"))
        for page in self.win.pages:
            if hasattr(page, "engine"):
                page.engine = self.win.engine
        self.win.refresh_health()
        task_page = self.win.pages[0]
        if hasattr(task_page, "_qwen"):
            task_page._qwen = None
        QMessageBox.information(self, "已保存", "设置已写入配置。")
        self.win.log("设置已保存")

    def test_api(self) -> None:
        self.collect()
        key = self.cfg.api_key
        if not key:
            QMessageBox.warning(self, "缺少 Key", "先填 API Key。")
            return
        client = SelectionClient(str(self.cfg.get("llm_base_url")), key,
                                 str(self.cfg.get("llm_model")))

        def work(log, progress):
            return client.test()

        self.btn_test.setEnabled(False)
        self.win.run_job(work, on_ok=self._tested,
                         on_fail=lambda m: (self.btn_test.setEnabled(True),
                                            QMessageBox.warning(self, "连接失败", m)),
                         label="测试 API…")

    def _tested(self, models: list[str]) -> None:
        self.btn_test.setEnabled(True)
        QMessageBox.information(self, "连接成功", "可用模型：\n" + "\n".join(models))
        self.win.log(f"API 可用：{', '.join(models)}")
