# 0.5.0 统一离线版本

## 构建和复现

使用 Windows x64、Python 3.11 和 Inno Setup 7。将锁定的 GigaAM ONNX 导出、腾讯 GGUF、Silero 6.2.1 文件、llama.cpp CPU ZIP 与对应 LICENSE 放在本地。stage_assets.py 接收 ASR 仓库根目录、GGUF 仓库根目录、Silero 目录、llama.cpp ZIP、llama.cpp 许可证及新的目标目录。它读取 packaging/assets-lock.json 并逐个核对权重和归档指纹。目标目录为 output/unified-assets。特征系数已随源码保存。

~~~powershell
python -m pip install -e ".[dev,packaging]"
python packaging/stage_assets.py $AsrRoot $MtRoot $VadRoot $LlamaZip $LlamaLicense output/unified-assets
python -m pytest -q
python -m PyInstaller --distpath dist/unified-release-050 --workpath build/unified-release-050 packaging/offline.spec
ISCC /DRuntimeDir="$PWD/dist/unified-release-050/ru-zh-subtitles" /DAssetsDir="$PWD/output/unified-assets" /O"$PWD/output/unified-release-050" packaging/offline.iss
~~~

0.4.2 的模型、接口和对照程序固定在提交 cd993d672c088f381c8b38032f3b02eaabcc5205。当前安装程序拥有单一入口、模型目录和按用户安装的 AppId。更早的打包快照与验证记录保留其当时的命令和文件名。

复现评测时，`$Fleurs` 为 fetch_fleurs.py 生成的 24 条 WAV 和 manifest.json 所在目录。`$Lecture` 是下述固定修订的 data.parquet，读入时会检查 SHA-256。`$Run` 可指向新的评测输出目录，每份报告使用新文件名。官方推理器对照还需在研究环境中安装对应修订的 GigaAM、Torch 和 torchaudio。

本次 Windows 验证目录 `output/unified-validation-20261205/GigaAM-e9bbf2e` 保留了用于逐包一致性测试的干净上游检出。可从这个目录复核官方解码器。要重现完整谷点范围的对照，给端点评测或回放命令传入 `--valley-window-blocks 512`，这样覆盖整个 15 秒缓冲区。

~~~powershell
python benchmarks/evaluate_release.py output/unified-assets $Fleurs $Lecture "$Run/quality.json"
python benchmarks/bilingual_trial.py $Lecture output/unified-assets "$Run/srt" "$Run/live.json"
python benchmarks/stream_parity.py "$AsrRoot/rnnt-streaming-640ms/fp32" output/unified-assets/asr/features.npz $Fleurs "$Run/parity.json"
python benchmarks/compare_live_quant.py $Lecture output/unified-assets "$AsrRoot/rnnt-streaming-640ms" $MtRoot "$Run/paired-srt" "$Run/paired-live.json"
~~~

## 实验设计

两段公开课堂录音来自 dangrebenkin/long_audio_youtube_lectures 的修订 a25340ff06f52197571e93bed55435d57f4825ca。萨夫瓦捷耶夫数学课含 2,016 个参考词，扎利兹尼亚克语言学课含 2,758 个。逐包输入原音频，WER 统一忽略标点、大小写及 е/ё 差异。paired 报告记录每组切分的 PCM SHA-256。两节课之外另取 24 条带俄文与中文参考的 FLEURS test 音频。文本级翻译使用课堂留出集 12 条、原有样本 32 条及相同的 FLEURS 24 条。

| 相同分段的识别器 | 数学课词错误 | 语言学课词错误 | 合计 / 4,774 词 |
| --- | ---: | ---: | ---: |
| v3 RNNT INT8 | 316 | 617 | 933 |
| v4 RNNT INT4 | 366 | 362 | 728 |
| v4 RNNT INT8 | 347 | 346 | 693 |
| v4 RNNT FP32 | 329 | 331 | 660 |

两节课合计支持 FP32。v3 在数学课仍有优势。INT8 是同一 FP32 编码器的 ORT 动态 MatMul 量化，INT4 使用同一导出的公开版本。INT4、INT8 和 FP32 编码器分别占 151,006,066、240,130,155 和 948,130,170 字节，共用前端、解码头和分词器。Q4_K_M 和 Q8_0 的翻译权重分别占 1,348,432,160 和 1,908,528,448 字节。

端点检测、最长段切分和流末刷新会影响实际字幕。FP32 搭配上游完整搜索范围时，数学课为 341/2,016，语言学课为 323/2,758。正式版将谷点搜索的输入限制为最近 64 个音频块，数学课为 347/2,016（17.21%），语言学课为 317/2,758（11.49%），两科合计仍为 664/4,774（13.91%）。上版数学课为 318/2,016（15.77%）。[完整搜索](../benchmarks/unified-results/release-accuracy.json) · [正式端点](../benchmarks/unified-results/valley-64-accuracy.json) · [上版结果](classroom-core-upgrade.md)

24 条 FLEURS 录音上，正式版词错率从上版 6.22% 降至 25/450（5.56%），从俄语音频到中文的逐段 chrF 从 18.45 升至 28.33。完整搜索范围的 chrF 为 29.58。两节课上，限制范围后由回切本身造成的最长等待为 1.44 秒。正式版选择了这项延迟收益，并记录了短句集上的翻译分数回落。

在同一批 FLEURS 录音上，分别向精简 CPU 实现和上游 FP32 推理器输入每包 512、9,713 或 10,240 个采样点。共比较 2,827 次增量返回，文字全部相同，24 条最终文本也相同，观测到的最大词起点偏移为 0 秒。该测试独立运行识别器，使端点策略和翻译无法掩盖移植差异。[逐条移植校验](../benchmarks/unified-results/port-fp32-parity.json)

| 翻译配置 | 课堂 chrF / 术语命中 | 原样本 chrF | FLEURS chrF | 课堂单条中位耗时 |
| --- | --- | ---: | ---: | ---: |
| 上一版 NLLB CT2 INT8 | 25.75 / 28/32 | 27.55 | 18.58 | 见旧版回放 |
| Hy-MT3 Q4_K_M | 43.90 / 31/32 | 55.50 | 31.24 | 0.79 秒 |
| Hy-MT3 Q8_0 | 50.51 / 30/32 | 53.75 | 32.41 | 1.10 秒 |

选用 Q8_0。独立的 10 个连续课堂片段测试中，加入上一段俄文后，chrF 从 26.32 降至 23.45。个别数学术语译得更准确，但在这组开发者撰写的参考译文上未达到总体提升。正式入口只翻译已确认的当前片段，提供命中的术语对。chrF 只衡量字符重合度，测试样本也未涵盖所有学科。Q8 在留出集中将“不要合上笔记本”误译为“不要交卷”，应以原文复核此类教学指令。

## 端点、并发和来源

从 Whisper-Streaming 移植双阈值 VADIterator，沿用 Silero ONNX 的模型状态。连续讲话达到时长上限时调用 LiveTranslate 的置信度谷点搜索，保留未提交的尾段。完整的 LiveTranslate 自适应和渐进停顿策略也跑过对照，INT4 在数学课的词错率升至 20.29%，因此没有作为课堂默认。原生 RNNT 缓存编码器、预测器和词的发布时间戳。只将确认的文字放进有界翻译队列。音频回调不等待翻译，Windows Job Object 随工作进程结束释放 llama-server。

WhisperLiveKit 的加权队列针对可变长度的音频块。本程序输入块固定为 512 帧，翻译队列只含文字，沿用已有限长队列和溢出指标。Whisper-Streaming 的 LocalAgreement 和假设缓冲服务于重解码的 Whisper 窗口。GigaAM 的接口本已只发布增量词，直接使用其发布状态保存讲者真实的重复。14 个上游项目的固定源码位置和对照依据见历史研究与本版来源说明。

## 完整搜索范围的整节课对照

在 i7-13700H（20 个逻辑处理器、16 GiB 内存）的 Windows 主机上，逐块按录音时钟把 30 分 10.77 秒的语言学课送入同一音频回调。运行覆盖语音检测、增量识别、确认、翻译队列和双语 SRT 写盘。56,587 块全部处理，音频队列峰值 28/320，翻译队列峰值 1/8，两者最终均为空，两个工作线程正常退出。209 条确认字幕全部写入，65 条来自时长上限回切。另有 4 个检测段没有识别出文字，1 个短段被滤掉。回读 SRT 得到 323 个词错误，与离线计分相同。207 条含汉字，另外两条是数字。[逐项回放记录](../benchmarks/unified-results/fp32-q8-live-philology.json) · [SRT 复核](../benchmarks/unified-results/long-srt-validation.json)

使用上游完整谷点搜索范围时，从片段末尾到俄文确认的中位数为 0.64 秒，P95 为 8.42 秒。到中文就绪分别为 2.36 秒、9.52 秒。这里计至推理结果就绪，屏幕绘制时间未计入。每个模型加载一次。两个进程合计 CPU 时间除以经过时间为 1.09 个逻辑核，按 2 秒采样的合计工作集峰值 4.12 GiB。记录包含回放程序持有的音频、系统工作集调整及同机其他活动。该次完整回放覆盖一节课，尚无跨日连续运行和第二台独立 Windows 主机的数据。

同一段 64 秒数学课依次原速回放四次。使用相同的完整谷点范围，每组均产生 13 条双语字幕，所有队列正常排空。表内 CPU 秒含模型启动、采集、识别、翻译和排空。每组只有 13 个端点，P95 容易受一次长停顿影响。[四组逐项记录](../benchmarks/unified-results/paired-live-64.json)

| 识别 / 翻译 | 中文中位延迟 | 中文 P95 | 主进程 / 翻译 CPU 秒 | 翻译进程峰值工作集 |
| --- | ---: | ---: | ---: | ---: |
| INT4 / Q8_0 | 1.18 秒 | 10.23 秒 | 36.7 / 60.5 | 2,050 MiB |
| FP32 / Q4_K_M | 1.05 秒 | 9.61 秒 | 39.8 / 47.8 | 1,955 MiB |
| INT8 / Q8_0 | 1.07 秒 | 9.98 秒 | 19.8 / 56.3 | 2,051 MiB |
| FP32 / Q8_0 | 1.19 秒 | 9.99 秒 | 37.0 / 56.3 | 2,052 MiB |

## 正式版整节课结果

用同一份语言学课录音原速回放 30 分 10.77 秒。56,587 个音频块全部处理，50 次时长上限回切，193 条双语字幕全部成功，零丢块、序列缺口、积压跳过或字幕失败。另有 4 个检测段识别为空、1 个短段被滤掉。音频队列最高 10/320，翻译队列最高 1/8，两者最终均为空，工作线程均正常退出。模型各加载一次，结果对象保留的音频字节数为零。回读 SRT 核对了每条双语内容、连续编号及时间顺序，识别词错误为 317/2,758，和独立离线测量一致。[完整回放记录](../benchmarks/unified-results/bounded-fp32-q8-live-philology.json) · [最终 SRT 复核](../benchmarks/unified-results/bounded-long-srt-validation.json)

| 从片段末尾计时 | 完整谷点搜索中位数 / P95 | 正式版中位数 / P95 |
| --- | ---: | ---: |
| 俄文确认 | 0.64 / 8.42 秒 | 0.63 / 1.22 秒 |
| 中文就绪 | 2.36 / 9.52 秒 | 1.90 / 4.00 秒 |

正式版主进程累计占用 609.42 个 CPU 秒，翻译进程占用 1,139.83 个 CPU 秒。两者之和除以 1,826.49 秒的运行时间，相当于平均 0.96 个逻辑核。每 2 秒采样的两进程工作集合计峰值为 4.18 GiB，包含回放器持有的录音。预热后第 1–3 分钟的合计工作集中位值为 4,041 MiB，最后两分钟为 3,424 MiB。两次整课在同机执行，期间有其他开发活动。数据覆盖同一节课的两次回放，尚无跨日连续运行数据。

整课回放结束后，再用正式端点分别原速播放同一段 64 秒数学课。每组得到 12 条成功字幕。INT8 编码器节省了主进程 CPU 时间，Q4_K_M 生成中文更快。保留 FP32 / Q8_0 的依据是两课合计识别词错及课堂留出集的中文质量。上版同一录音的历史中文中位延迟为 0.96 秒、P95 为 2.00 秒，快于新版。各次测试使用同一录音，端点可以不同。[最终量化对照](../benchmarks/unified-results/bounded-paired-live-64.json) · [上版同段结果](../benchmarks/core-results/live-classroom-constrained.json)

| 正式端点下的识别 / 翻译 | 中文中位延迟 / P95 | 主进程 / 翻译 CPU 秒 | 翻译进程峰值工作集 |
| --- | ---: | ---: | ---: |
| INT4 / Q8_0 | 1.05 / 3.76 秒 | 21.9 / 52.2 | 2,056 MiB |
| FP32 / Q4_K_M | 1.00 / 3.20 秒 | 29.7 / 43.0 | 1,958 MiB |
| INT8 / Q8_0 | 1.13 / 3.83 秒 | 15.8 / 56.6 | 2,056 MiB |
| FP32 / Q8_0 | 1.18 / 3.99 秒 | 33.1 / 56.4 | 2,021 MiB |

## 安装验证

在同一台 Windows 11 x64 主机的新目录内静默安装，验证模式关闭开始菜单、桌面快捷方式和卸载注册。安装共 1,125 个文件。实际运行安装后的 EXE，使用独立的用户数据目录与空模型缓存，核对随包资产指纹后从一段 FLEURS 录音生成俄中双语字幕。字幕窗口可正常打开与关闭。另将数学课开头 64 秒转为固定 PCM16 WAV，安装版与源码版产出的 12 条字幕在俄文、中文、所有时间戳及序列化文件上完全一致。自动回归测试通过 423 项。完整回放采用定时录音输入，物理麦克风与其他 Windows 设备的表现仍取决于驱动和硬件。[安装证据](../benchmarks/unified-results/installed-windows.json) · [安装版逐条输出](../benchmarks/unified-results/installed-probe-math64.json)

安装包 `RuZhSubtitles-0.5.0-Windows-x64.exe` 共 2,394,088,386 字节，SHA-256 为 `482e862d33fdf20b88a20b3e07716133ae2b7ba05ffa018d5e6b2105299ef025`。此构建未经 Authenticode 签名。

本机回滚标签为 `local-pre-unified-0.4.2`。13 个旧模型文件已归档至 `output/rollback-0.4.2` 并逐文件校验 SHA-256。自动安全审查以 `blocked by policy` 拒绝删除旧原件，因此 `output/core-models` 仍占 872,538,884 字节。正式安装包和统一入口均使用新版资产。当前版本的量化候选、重复试装目录与下载暂存已经清理。

- [本版第三方来源](../THIRD_PARTY_NOTICES.md)
- [14 个上游的源码研究](classroom-upstream.md)
- [候选权重与评测录音指纹](../benchmarks/unified-results/comparison-assets.json)
- [逐条实验数据](../benchmarks/unified-results)
