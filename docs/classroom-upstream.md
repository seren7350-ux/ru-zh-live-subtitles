# 上游源码与采用决策

下表固定到本次查看的 Git 提交。源码中的机制、项目里的选择及对应实验可以分别复查。直接运行的第三方组件使用原包接口。未引入外部项目的整段源码。

| 项目 / 许可 | 源码中的机制与本项目的处理 |
| --- | --- |
| [TheDeathDragon/LiveTranslate](https://github.com/TheDeathDragon/LiveTranslate/blob/190ef027f38e577b0d2ecd06058ff6cbd236496b/vad_processor.py#L156-L204) · MIT | 每块估计置信度，前滚缓冲保留起音，达到上限时搜索停顿。现有 Silero 已有前滚，候选只改长句端点，避免改变正常短句。 |
| [QuentinFuxa/WhisperLiveKit](https://github.com/QuentinFuxa/WhisperLiveKit/blob/474284dedb3f068e33ecf3245abf1fd2cefe9923/whisperlivekit/processing_queue.py#L38-L89) · Apache-2.0 | 队列同时限制元素数和音频样本数，并报告等待超时。项目的音频块固定为 512 帧，段数与段长也有上限，沿用已有有界队列，另修复队列外整堂课 PCM 的持有。 |
| [QuentinFuxa/NoLanguageLeftWaiting](https://github.com/QuentinFuxa/NoLanguageLeftWaiting/blob/74d21d32f276616c61e2bf7eea60b1e7285b5f73/nllw/core.py#L227-L257) · [MIT（pyproject.toml 声明）](https://github.com/QuentinFuxa/NoLanguageLeftWaiting/blob/74d21d32f276616c61e2bf7eea60b1e7285b5f73/pyproject.toml) | 比较连续两次翻译的目标 token，按公共前缀与句末符号提交。课堂中的中俄语序差异会让过早提交难以修订。保留整段翻译，未移植该实现。 |
| [ufal/whisper_streaming](https://github.com/ufal/whisper_streaming/blob/6da90b44b7e50d79695e68166d2a2c7609c75abb/whisper_online.py#L359-L401) · MIT | HypothesisBuffer 依据绝对时间与邻接词串消除重复，再在下一次解码确认公共前缀。当前以 VAD 终点提交一次，没有连续两次局部假设可比。保留真实重复的讲课用语。 |
| [ufal/SimulStreaming](https://github.com/ufal/SimulStreaming/blob/077ea37d5ab4ff98bc567e4507f140dc4e5d5ad6/simulstreaming/whisper/simul_whisper/eow_detection.py#L53-L68) · MIT（LICENCE.txt） | CIF 边界判断将编码器输出送入训练好的线性层，根据累计激活判断词尾。该权重和 Whisper 编码器成套，未套用到 GigaAM。 |
| [collabora/WhisperLive](https://github.com/collabora/WhisperLive/blob/209fc24911415930d166d3b405065f97b0f9b5ad/whisper_live/transcriber/transcriber_faster_whisper.py#L1128-L1155) · MIT | 按 seek 位置复用或重算 encoder 输出，可按窗口重新判别语言，再使用之前的 token。针对已知俄语的对照固定 language=ru，同时关闭前文提示来隔离模型差异。 |
| [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper/blob/6cb639e70786aea42b9233006ae60eaf07190bdb/faster_whisper/vad.py#L120-L175) · MIT | Silero 使用进入和退出阈值；达到最长段附近利用已观察到的停顿，分配相邻段 padding。试验保留双阈值，在长段缩短静音等待。直接调用 faster-whisper 做独立模型对照。 |
| [OpenNMT/CTranslate2](https://github.com/OpenNMT/CTranslate2/blob/270f605ba80d3c4dc5a73e6a40351420b3deab25/python/ctranslate2/converters/transformers.py#L72-L100) · MIT | 直接使用官方 TransformersConverter 从固定本地快照导出 INT8，复制对应 tokenizer，再调用原生 Translator。CPU 单 worker，显式目标语言，推理时不转换模型。 |
| [k2-fsa/sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx/blob/f9313978dfe31778941f8b14d64903dfb03b8cd0/sherpa-onnx/csrc/voice-activity-detector.cc#L50-L100) · Apache-2.0 | AcceptWaveform 在长段切换静音参数；用环形缓冲按样本偏移交付结果。移植长段放宽端点的思路，时钟和分段仍共用原有样本计数。 |
| [ggml-org/whisper.cpp](https://github.com/ggml-org/whisper.cpp/blob/197887742188b0ca0368e350b6815e57a80e1375/examples/stream/stream.cpp#L267-L291) · MIT | 滑动窗口只复制限定长度的上一段尾音，再拼上新输入。重叠缓冲能保住边界词，也会产生重复解码。现有硬切保留有界前滚，正常静音端点优先。 |
| [royshil/obs-localvocal](https://github.com/royshil/obs-localvocal/blob/4905261e1d10f689c7d7cf26a46dab980ef7579d/src/whisper-utils/vad-processing.cpp#L423-L447) · GPL-2.0 许可证文本 | OBS 管线按源时钟重采样，partial 段解码后留 250 ms 尾音。Windows 端直接用 WASAPI 共享模式转换，保留原采样时间戳，未复制插件代码。 |
| [sayksii/aria](https://github.com/sayksii/aria/blob/bfd4483bb5526711cac6102625991b91f8c04d5a/src/realtime_subtitles/audio/buffer.py#L137-L181) · GPL-3.0 许可证文本 | 滑动缓冲在锁内累计样本，结束后启动分段回调线程。课堂连续短句会把模型调用叠在一起，这里沿用已有的单模型工作线程。 |
| [vincentnes/LiveCaptions](https://github.com/vincentnes/LiveCaptions/blob/3837ebfea463279dbe6c630f28bfe886c7d37d1a/app.py#L1021-L1035) · MIT | 离线 NLLB 把源语言代码、正文 token 与 EOS 一起送入 CT2，以目标语言作为解码前缀，输出后剥除该前缀。本项目直接复用 CT2，结合固定词表和已有长度校验独立接线。 |
| [fmadore/Live-translation](https://github.com/fmadore/Live-translation/blob/29b511f37ae502b171cb711048b2ab89a2a6677d/src-tauri/src/whisper/segment.rs#L20-L74) · MIT | 窗口区分已覆盖的重叠和新增样本，时间锚点用于定位输入间隙。沿用按录音样本生成 SRT 的办法，避免把翻译完成时间当作说话时间。 |

语言学讲座中出现标点和短语循环后，进一步检查了 CTranslate2 的 `NoRepeatNgram::apply`。它按当前候选译文的 token 前缀找出会造成重复 n-gram 的下一个 token，在搜索时禁用；约束限于当前译文。本项目在相同输入上比较关闭约束和四 token 约束，保留原文与 SRT 的确认次序。[CTranslate2 解码器实现](https://github.com/OpenNMT/CTranslate2/blob/270f605ba80d3c4dc5a73e6a40351420b3deab25/src/decoding_utils.cc#L62-L95)

研究范围还包括 GigaAM 的固定 CTC 解码模块、ONNX-ASR 0.12.0 的本地解析器及 CPU 推理接口。识别、分段和翻译的比较结果见[课堂验证](classroom-core-upgrade.md)。
