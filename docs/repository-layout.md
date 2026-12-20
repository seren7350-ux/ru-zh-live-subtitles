# 项目目录

| 路径 | 内容 |
| --- | --- |
| `src/live_subtitles/asr/`、`realtime/`、`audio/` | 原生 RNNT 流式识别、Silero 端点、实时采集、翻译排队及计量 |
| `src/live_subtitles/pipeline/`、`translation/` | 唯一正式模型组合的加载和生命周期，术语、推理请求及 Windows 子进程管理 |
| `src/live_subtitles/gui/`、`subtitles.py` | 窗口、显示状态、跨进程协议和两份 SRT 的写入 |
| `src/live_subtitles/vendor/`、`THIRD_PARTY_NOTICES.md` | 采用的上游实现、许可证和修订出处 |
| `tests/`、`.github/workflows/` | 行为、进程、故障、界面与打包检查 |
| `benchmarks/` | 可复现实验、固定参考、历次对照结果。不同历史实验使用各自注明的环境 |
| `packaging/` | 锁定资产的准备工具、PyInstaller 规格和 Inno Setup 工程 |
| `docs/` | 现行说明、上游研究和历史实验索引 |

`output/classroom/assets/` 存放 1.3.0 独立校验的模型、术语和清单，`output/unified-release-130/split/` 存放本地安装包。开发评测使用 `benchmarks/computing/` 的原创样本。私有课件、录音、提取结果和逐条模型输出均不入库。

本地 `output/unified-assets/` 保存离线权重与推理运行库。`output/unified-release-062/split/` 保存 0.6.2 轻量升级程序，依赖沿用 0.6.1 的五个 ZIP。逐帧验收录像与升级日志在 `output/validation-062/`。`output/unified-release-061/split/` 保存 0.6.1 Setup、五个依赖 ZIP 和构建索引，安装和测试日志在 `output/validation-061/`。上一版分包基线和验证记录分别保存在 `output/unified-release-060/` 和 `output/validation-060/`。源码推送排除上述目录及 `.codex-tmp/`。本地安装和个人字幕目录独立于源码树。[现行架构](architecture.md)
