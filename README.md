# 柚叶切片台（live-clip 桌面版）

Windows 桌面直播切片工具：**扫描录播 → 本地转写 → 弹幕/台词找高光 → 语义选片 → 审核 → 切片烧字幕 → 投稿 B 站**。
用 PySide6 写的独立桌面程序，不依赖浏览器、不依赖 Codex CLI。

![任务页](docs/page-task.png)

| 候选 | 发布 |
|---|---|
| ![候选页](docs/page-candidates.png) | ![发布页](docs/page-publish.png) |
| **成片** | **设置** |
| ![成片页](docs/page-clips.png) | ![设置页](docs/page-settings.png) |

> 更多页面截图见 [`docs/`](docs/)（审核、画像、热词等）。

## 功能

- **本地转写**：faster-whisper（large-v3-turbo）或 Qwen3-ASR（0.6B / 1.7B，可加速对齐），词级时间码
- **候选生成**：弹幕密度 + 台词情绪分 + 语义选片（DeepSeek，可选自动/手动），类型/金句/评分
- **字幕**：字体/字号/颜色/描边/阴影可调，支持竖屏合成到 16:9 背景、自动避开视频区、ASS 硬字幕 + 外挂 SRT
- **静音修剪**：自动剪掉片段里的长时间静音（阈值可调），可手动按句删视频
- **多人分轨**：sherpa-onnx 离线说话人分离，字幕按人分色或加名前缀
- **AI 校对整场**：把整场台词交给 DeepSeek 只改错别字（术语表约束，不改语义）
- **候选审核**：加星/删除候选并学习（后续同类加权/降权）
- **封面**：从源视频取帧、4:3 裁切、标题绘制、拖拽编辑器、批量生成
- **投稿**：biliup 投稿（多账号、评分规则锁定账号、频率限制自动等待/换号），或「网页投稿」打开官方投稿页并自动复制标题/标签
- **账号与数据**：B 站扫码登录（TV 端接口），每个切片独立保存投稿信息，待发布目录按主播分类
- **热词/修正**：热词表 + 自动学习纠错；可加星/删除候选影响后续打分
- **其它**：画像排序、余额显示、深浅色之外的浅色主题、程序内日志

## 环境要求

- Windows 10 / 11
- Python 3.12
- FFmpeg（BtbN `win64-gpl` 构建即可）
- VLC（仅预览用；libvlc，LGPL）
- 可选：NVIDIA 显卡（CUDA 加速转写；CPU 也能跑）

## 快速开始

**推荐：一键安装（首次使用跑一次）**

```powershell
git clone https://github.com/yb13887/youye-clip.git
cd youye-clip
.\setup.cmd            # 或：powershell -ExecutionPolicy Bypass -File setup.ps1
.\setup.cmd -Full      # 额外下载 Qwen3-ASR 1.7B（约 4.4GB）
```

脚本会完成：创建 `.python` 虚拟环境 → 安装依赖（检测到 NVIDIA 显卡自动装 CUDA 版 torch）→ 下载 FFmpeg 到 `tools/ffmpeg` → 下载 Whisper / Qwen3-ASR 0.6B / 对齐模型 / 说话人模型到 `models/` → 创建桌面快捷方式。下载走 `hf-mirror.com`，失败自动切官方源。

**手动安装（或想自己控制）**

```powershell
python -m venv .python
.\.python\Scripts\pip install -r requirements.txt
# 有 NVIDIA 显卡时：
.\.python\Scripts\pip install torch --index-url https://download.pytorch.org/whl/cu128
.\.python\python.exe -X utf8 -m app.downloader
```

装完后也可以在程序里「设置 → 环境 / 首次安装」看到每项状态，缺什么点「一键下载缺失项」。

### 外部工具

| 工具 | 放哪 | 获取 |
|---|---|---|
| FFmpeg | `<项目>/tools/ffmpeg/ffmpeg.exe`、`ffprobe.exe` | https://github.com/BtbN/FFmpeg-Builds/releases （win64-gpl） |
| VLC | `<项目>/tools/vlc/`（含 `libvlc.dll`）或安装 VLC 后在设置里填路径 | https://www.videolan.org/vlc/ |
| biliup | `pip install biliup`，设 `biliup.exe` 路径（或在设置里选） | https://github.com/biliup/biliup |

### 模型（按需下载，不进仓库）

| 用途 | 目录（默认） | 来源 |
|---|---|---|
| Whisper 转写 | `<项目>/models/faster-whisper-large-v3-turbo/` | https://huggingface.co/deepdml/faster-whisper-large-v3-turbo-ct2 |
| Qwen3-ASR 0.6B | `<项目>/models/qwen3-asr/` | https://huggingface.co/Qwen/Qwen3-ASR-0.6B |
| Qwen3-ASR 1.7B（可选） | `<项目>/models/qwen3-asr-1.7b/` | https://huggingface.co/Qwen/Qwen3-ASR-1.7B |
| 强制对齐 0.6B | `<项目>/models/qwen3-aligner/` | https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B |
| 说话人分割 | `<项目>/models/diarization/segmentation.onnx` | https://huggingface.co/csukuangfj/sherpa-onnx-pyannote-segmentation-3-0 |
| 声纹嵌入 | `<项目>/models/diarization/embedding.onnx` | https://huggingface.co/csukuangfj/speaker-embedding-models （`3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx`） |

模型目录可在「设置 → 引擎」里改。热词/纠错/画像等配置存在 `%LOCALAPPDATA%\liveclip-desktop\config.json`。

### 启动

```powershell
.\.venv\Scripts\pythonw.exe -X utf8 app\main.py
```

或双击 `liveclip.cmd`（需先按你的环境改路径）。程序启动后到「设置」里填 DeepSeek API Key、路径和引擎。

## 页面

| 页面 | 作用 |
|---|---|
| 任务 | 扫描录播目录、选模式（混合/弹幕/仅转写）、开始分析；打开上次工程、释放显存 |
| 候选 | 候选表、类型筛选、语义选片、AI 校对整场、说话人分离、加星/删除、清除删除标记、生成切片 |
| 审核 | 内嵌 VLC 播放器，双击候选跳到对应时间点 |
| 成片 | 预览本次生成（或全部）切片 |
| 发布 | 按主播筛选待发布切片、逐条投稿信息、封面、批量上传、网页投稿 |
| 画像 | 类型权重、偏好时长、钩子词、避开特征（会被加星/删除候选自动更新） |
| 热词 | 热词表与纠错规则 |
| 设置 | API Key（DPAPI 加密）、路径、转写、字幕样式、竖屏合成、账号与余额 |

## 目录

```
youye-clip/
├─ app/
│   ├─ main.py        窗口、任务线程
│   ├─ engine.py      FFmpeg / 弹幕 / 转写 / 候选 / 切片 / ASS
│   ├─ asr_qwen.py    Qwen3-ASR 本地转写
│   ├─ diarize.py     说话人分离（sherpa-onnx）
│   ├─ llm.py         DeepSeek 语义选片 / 标题 / 校对
│   ├─ cover.py       封面绘制
│   ├─ accounts.py    多账号
│   ├─ store.py       配置与 DPAPI
│   ├─ vlc.py         内嵌 VLC 播放器
│   ├─ ui/            各页面
│   └─ ...
├─ assets/            图标、预览底图、内置字体
├─ docs/              截图
├─ tools/             辅助脚本（ffmpeg/vlc 需自己放这里，已被 gitignore）
└─ NOTICE.md          第三方组件与许可证
```

## 说明

- 程序只读取本地文件，API 调用（DeepSeek、B 站接口）由你在设置里自行配置，费用与账号风险由使用者承担
- 弹幕仅解析 B 站录播 XML；文件损坏时会尽量容错解析
- 切片产物默认放在 `录播输出根目录/_待发布/<主播>/`（按录播文件夹名分类），可配置
- 发布前请确认你拥有内容版权，遵守 B 站投稿规则

## 致谢与许可

- 本项目代码为独立实现，流程参考了 `FuYun1213/bilibili-live-clip-workbench` 的设计；未复制其代码或素材
- 第三方组件与许可证见 [NOTICE.md](NOTICE.md)（Qt / FFmpeg / VLC / 字体等）
- 字体使用思源黑体（SIL OFL 1.1），许可证见 `assets/fonts/OFL.txt`
