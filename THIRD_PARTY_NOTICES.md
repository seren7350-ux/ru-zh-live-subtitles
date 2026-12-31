# 第三方来源与许可

Rust 桌面版保留以下 GigaAM、Silero、Whisper-Streaming、WhisperLiveKit 和 LiveTranslate 的来源声明，STFT 实现使用 RustFFT。安装目录的 `runtime/licenses/rust-licenses.txt` 收录 Cargo 锁定的 Windows 目标依赖及其许可文本。ONNX Runtime 和 PortAudio 继续使用原版离线包中的原生 DLL 及许可。下文涉及 NumPy、Tk、Python 的部分适用于旧版及对照工具。


| 离线推理组件 | 来源和许可 |
| --- | --- |
| GigaAM-v4 RNNT 640 ms FP32 | [官方权重](https://huggingface.co/ai-sage/GigaAM-v4/tree/9fe3ebf50c9e0cce5eed60d546938632238b6a96)，[ONNX 导出](https://huggingface.co/ai-babai/gigaam-v4-onnx/tree/b383b237364db47ff2e0682cde51be5396c97b7b)。原模型 MIT，保留导出的 Apache-2.0 声明与 NOTICE。 |
| 原生流式缓存、贪心解码和词时间戳 | [GigaAM 源码](https://github.com/salute-developers/GigaAM/tree/e9bbf2e773eedd217c6f0d3b89b9728c41332b7d/gigaam)，MIT。将单流 CPU 推理适配到 NumPy/ORT，直接移植词边界和发布时间戳函数。 |
| 音频特征 | [onnx-asr](https://github.com/istupakov/onnx-asr)，0.12.0，MIT。NumPy STFT 与自然对数梅尔谱取自 GigaAM 预处理器。窗口及滤波器从 v4 官方特征提取器导出。 |
| Silero VAD 与端点状态机 | [Silero VAD](https://github.com/snakers4/silero-vad)，模型 6.2.1，MIT。[Whisper-Streaming VADIterator](https://github.com/ufal/whisper_streaming/blob/6da90b44b7e50d79695e68166d2a2c7609c75abb/silero_vad_iterator.py)，MIT。单一 ONNX 会话提供概率。 |
| 最长段切分 | [LiveTranslate vad_processor.py](https://github.com/TheDeathDragon/LiveTranslate/blob/190ef027f38e577b0d2ecd06058ff6cbd236496b/vad_processor.py)，MIT。保留置信度平滑、谷点搜索、回切和剩余音频续接。 |
| 增量字幕断句 | WhisperLiveKit，Apache-2.0。将已发布词中最后一个含标点的边界适配为当前俄文行，保留声学确认原文。[固定版 audio_processor.py](https://github.com/QuentinFuxa/WhisperLiveKit/blob/474284dedb3f068e33ecf3245abf1fd2cefe9923/whisperlivekit/audio_processor.py) · [许可](src/live_subtitles/vendor/WhisperLiveKit-LICENSE.txt) |
| Hy-MT3-1.8B GGUF Q8_0 | [腾讯官方权重及许可证](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/tree/02969629feae5b30a9c084179517a5de188f8862)，Apache-2.0。 |
| macOS arm64 CPU 与 Metal 后端 | [llama.cpp b13007](https://github.com/ggml-org/llama.cpp/releases/tag/b13007)，MIT。 |
| macOS 识别运行库 | [ONNX Runtime v1.28.0](https://github.com/microsoft/onnxruntime/releases/tag/v1.28.0)，随附 LICENSE 和 ThirdPartyNotices。 |
| macOS 音频输入 | [sounddevice 0.5.5](https://pypi.org/project/sounddevice/0.5.5/) 的 universal2 包提供 PortAudio 动态库，取 arm64 部分使用，保留 PortAudio 来源及许可。 |
| llama.cpp Windows x64 CPU 和可选 Vulkan 后端 | [b13007](https://github.com/ggml-org/llama.cpp/releases/tag/b13007)，MIT。保留 LLVM OpenMP 许可证。 |

Mac 应用的模型和运行库许可位于包内的 `Contents/Resources/assets/licenses` 与 `Contents/Resources/licenses`。Windows 模型和本地推理服务的完整许可随安装保存在 assets/licenses 及 assets/llama。移植代码及 Python 依赖的许可随运行时交付。评测使用的讲课录音及 FLEURS 录音独立于安装包。历史版本的许可记录可在对应的 Git 提交中核对。

0.6.1 的中文显示队列沿用 LiveTranslate 的单调时钟插入间隔和 1.5 秒下限，适配为 Tk 主循环中的顺序调度。上游作者为 Shiro，许可证为 MIT。[固定版本的显示逻辑](https://github.com/TheDeathDragon/LiveTranslate/blob/190ef027f38e577b0d2ecd06058ff6cbd236496b/subtitle_window.py#L820-L911) · [随包许可](src/live_subtitles/vendor/LiveTranslate-LICENSE.txt)

0.6.2 的 Windows 合成器参考 libass 0.17.3 的图像源矩形、行跨度与目标位置分离的实现，适配为预乘 BGRA 字形条带。随包附 ISC 许可。[render_glyph 源码](https://github.com/libass/libass/blob/e46aedea0a0d17da4c4ef49d84b94a7994664ab5/libass/ass_render.c#L398-L470) · [许可](src/live_subtitles/vendor/libass-LICENSE.txt)

## 1.3.0 计算机术语与开发评测

[内置术语](resources/terminology.json)和词形规则由项目自行编写，不分发课件、外部词典或自动抽取的段落。通用译名与技术名称参考 [PostgreSQL 约束](https://postgrespro.ru/docs/postgresql/current/ddl-constraints)、[连接查询](https://www.postgresql.org/docs/current/tutorial-join.html)、[gRPC 概念](https://grpc.io/docs/what-is-grpc/core-concepts/)、[Protocol Buffers](https://protobuf.dev/overview/) 和 [Java RMI](https://docs.oracle.com/javase/8/docs/technotes/guides/rmi/hello/hello-world.html)。技术上下文输入参考 [Hy-MT3 模型卡](https://huggingface.co/tencent/Hy-MT3-1.8B)。

[索引对照](benchmarks/compare_matchers.py)在独立开发环境使用 [pymorphy3](https://pypi.org/project/pymorphy3/) 2.0.6（MIT）、[pymorphy3-dicts-ru](https://pypi.org/project/pymorphy3-dicts-ru/) 2.4.417150.4580142（Python 代码为 MIT，词典数据为 [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/)）和 [pyahocorasick](https://pypi.org/project/pyahocorasick/) 2.3.1（BSD-3-Clause 及公有领域代码）。安装包不包含这些依赖、生成的词典或测试语音。合成语音验证要求本机已有 Microsoft Irina 语音。
