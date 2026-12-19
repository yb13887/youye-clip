# 来源与第三方组件说明

## 与 bilibili-live-clip-workbench 的关系

本项目的**流程设计**参考了 `FuYun1213/bilibili-live-clip-workbench`（任务队列 → 候选审核 → 切片 → 投稿），
但**没有复制它的任何代码、界面素材或文档文本**：

- 全部 Python / Qt 代码为独立实现，未从该仓库拷贝源文件
- 未使用其封面模板、表情包素材、字体、图标
- 未复用其 `SKILL.md`、提示词文本或 README 文案
- 原仓库未声明 LICENSE（默认保留所有权利），因此本项目仅借鉴思路，不引用其代码

弹幕 XML 格式、ASR、视频切片等属于通用技术，不构成侵权对象。

## 第三方组件与许可证

| 组件 | 用途 | 许可证 |
|---|---|---|
| PySide6 / Qt | 界面框架（动态链接） | LGPL-3.0（或 GPL） |
| FFmpeg（BtbN win64-gpl 构建） | 转码、切片、烧字幕 | GPL-3.0 |
| VLC / libvlc | 内嵌预览 | LGPL-2.1+ |
| faster-whisper / CTranslate2 | 语音识别 | MIT |
| Silero VAD / Whisper 模型 | 语音识别权重 | MIT |
| biliup | 投稿 | MIT |
| Pillow | 封面绘制 | MIT-CMU |
| qrcode | 登录二维码 | BSD-3-Clause |
| httpx / requests | HTTP | BSD-3-Clause / Apache-2.0 |
| 思源黑体 Source Han Sans SC | 字幕/封面字体 | SIL OFL 1.1 |

字体许可证全文见 `assets/fonts/OFL.txt`。

## 分发时的义务

如果要把本程序打包分发给别人：

1. 随包附带本文件与各许可证原文（LGPL / GPL / OFL）
2. FFmpeg 与 VLC 以独立可执行文件/动态库形式调用，需提供其许可证与源码获取方式
3. PySide6 为 LGPL 动态链接，需允许用户替换 Qt 库
4. 字体遵循 OFL：保留版权声明，不得单独售卖字体

个人自用不受上述分发义务约束。
