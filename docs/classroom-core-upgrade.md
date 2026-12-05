# 俄语课堂离线配置

在项目根目录双击 `start-classroom.cmd`。本机配置使用已准备好的项目 Python 环境、Silero、GigaAM v3 E2E RNNT INT8、NLLB INT8 和随项目提供的数学词表。两个推理后端显式选择 CPU。启动器沿用窗口的自动开始偏好。若旧版字幕窗口已打开，先退出旧版再切换；重复启动会唤回当前实例。

## 运行与回退

启动器相对于自身定位 `.venv`、`src` 和 `output/core-models`。常规 `live-overlay --offline` 入口继续使用原模型。已有安装版和历史模型可独立启动。本次是本地开发版，配套模型在工作目录中，单独复制 CMD 或源码到另一台电脑还需要准备运行环境和权重。

使用课堂配置时，GUI 在启动工作进程前检查所选模型的文件。ASR、翻译和词表在子进程加载。麦克风产生固定大小的块，Silero 完成分段后，识别、翻译和双语 SRT 按序提交。若希望排除数学词表的影响，可从终端照启动器的参数运行并省去 `--glossary`。也可以传入自己的 UTF-8 JSON 短语表。匹配忽略大小写，要求完整词边界，优先匹配长词组；俄语不同词形需要分别列出。每次翻译整段；只有所有占位符完整且唯一才还原术语，否则重新翻译原文。

## 模型与复现

开发环境为 Windows x64、Python 3.11、i7-13700H。可选依赖组 `translation-int8` 提供 CTranslate2 和 tokenizers。权重转换另需已有 Torch、Transformers 和固定 NLLB 快照。运行时使用原生 CTranslate2 推理。两套新增模型目录合计 872,538,884 字节，量化后的 NLLB 仍限非商业用途。每个文件的大小、SHA-256 和评测依赖版本均已记录。[模型指纹与环境](../benchmarks/core-results/model-fingerprints.json)

```powershell
.\.venv\Scripts\python.exe -m live_subtitles.translation.convert_nllb --output output/core-models/nllb-ct2-int8
```

该命令只适用于新的输出目录。RNNT 使用下列固定快照的 `config.json`、`v3_e2e_rnnt_vocab.txt`、encoder / decoder / joint 三个 `*.int8.onnx`、`README.md` 与 `LICENSE.txt`，放入 `output/core-models/gigaam-v3-e2e-rnnt-int8`。本机已经取得并核对了三个 ONNX 文件与仓库 LFS SHA-256。两套课堂模型都可从原始模型独立重建。[RNNT ONNX 快照](https://huggingface.co/istupakov/gigaam-v3-onnx/tree/322c3b29492673eb7d0b434bfa9dfb8653e34d02) · [NLLB 原始快照](https://huggingface.co/facebook/nllb-200-distilled-600M/tree/f8d333a098d19b4fd9a8b18f94170487ad3f821d)

新工作副本可以在联网准备阶段使用已有的 Hugging Face CLI 取得这七个文件。本机课堂启动器可直接使用已就绪的目录。

```powershell
.\.venv\Scripts\hf.exe download istupakov/gigaam-v3-onnx config.json LICENSE.txt README.md v3_e2e_rnnt_vocab.txt v3_e2e_rnnt_encoder.int8.onnx v3_e2e_rnnt_decoder.int8.onnx v3_e2e_rnnt_joint.int8.onnx --revision 322c3b29492673eb7d0b434bfa9dfb8653e34d02 --local-dir output/core-models/gigaam-v3-e2e-rnnt-int8
```

## 质量与验证口径

基线为本地提交 `a9c27ddded56fd821c9635b12108e3cb37aa4e51`。词错率 WER 以替换、删除和插入数除以参考词数。评分忽略大小写、标点并合并 ё/е，保留数字与文字写法的差异。中文采用 sacreBLEU 的语料级 chrF，加上预列的术语命中组数。一个参考译法不能覆盖所有正确译法。

- FLEURS 使用俄语 test 归档中最先出现、具有简体中文对应提示的 24 个不同句子，合计 281.88 秒。三个识别器均按相同 Silero 边界处理。完整句模式仅比较长度不超过 25 秒的共同子集。原长段策略、达到上限一半后缩短静音、达到三分之二后缩短静音均复用同一段已解码的相同音频。具体波形区间、输出文本、评分和哈希保存在 JSON 中。[FLEURS](https://huggingface.co/datasets/google/fleurs/tree/70bb2e84b976b7e960aa89f1c648e09c59f894dd)
- 连续课堂使用 `savvateev` 俄语数学授课的整条音频，时长 1033.23 秒。数据集标注有混响和背景说话声，提供俄语参考。整段 ASR 统计和按原速回放的双语字幕延迟分别测量；双语回放按 512 帧送入真正的应用采集回调、VAD 和字幕队列，并检查导出的 SRT 条数。[科学讲座数据集](https://huggingface.co/datasets/dangrebenkin/long_audio_youtube_lectures/tree/a25340ff06f52197571e93bed55435d57f4825ca)
- 翻译试验含原项目样例、另编的课堂句及 FLEURS 对照句。课堂集词表专测技术短语和容易混淆的日常用语，不能作为盲测的人类译者评分。[逐句翻译报告](../benchmarks/core-translation-results)

| 配置 | 原项目 chrF | 课堂 chrF | 课堂术语 | FLEURS chrF |
| --- | ---: | ---: | ---: | ---: |
| 原 NLLB FP32，beam 1 | 19.97 | 23.09 | 23/32 | 18.01 |
| CT2 INT8，beam 1 | 21.24 | 20.37 | 21/32 | 17.73 |
| CT2 INT8，beam 3 | 22.05 | 24.19 | 24/32 | 18.58 |
| CT2 INT8，beam 3 加数学词表 | 25.75 | 27.64 | 28/32 | 与无词表相同¹ |
| 最终课堂配置，另限四 token 重复 | 25.75 | 27.55 | 28/32 | 18.58 |

¹ 这 24 条俄语参考文本的词表命中数为零。该分支直接把原文交给同一译器；表中没有把这项核对算作独立重跑。

最终配置在这三个文本集分别实跑 32、12、24 条。与未约束的首轮相比，课堂 chrF 下降 0.09，术语命中维持 28/32。结合连续授课中观察到的生成循环，选择在 CT2 引擎内启用四 token 约束。[最终配置逐句报告](../benchmarks/core-translation-results/int8-glossary-constrained.json)

在 FLEURS 24 条的三分之二端点配置上，GigaAM Large CTC 的 WER 是 8.44%，faster-whisper small INT8 是 12.22%，俄语专用 E2E RNNT INT8 是 6.22%。RNNT 同时恢复标点、大小写和部分数字形式。用更激进的一半时长端点时，三种模型的 WER 均变差，因而课堂配置采用三分之二。不同模型的速度在同时运行实验时容易受 CPU 争用影响，实时体验以原速回放为准。[识别与回放证据](../benchmarks/core-results)

整段 Savvateev 数学课有 2,016 个归一化参考词。保留 Large CTC、只改用新音频路径和分段后，少了 8 次词错误。相同分段改用 RNNT 后，又少了 29 次。三次各有一个检测段识别为空，评分保留相应缺失。

| 整段讲座 | 词错误数 | WER | 检测段数 | 达到上限强切 |
| --- | ---: | ---: | ---: | ---: |
| 原版 Large CTC | 355 | 17.61% | 149 | 17 |
| 新分段和内存输入，Large CTC | 347 | 17.21% | 155 | 2 |
| 新分段和内存输入，RNNT INT8 | 318 | 15.77% | 155 | 2 |

## 实时、上下文与运行稳定性

原速回放的延迟从字幕标记的语音段末端算到中文就绪，包括等待静音、排队、识别和翻译。数学课取开头 64 秒，在同机以 4 个 CPU 推理线程依次运行。原版输出 12 条双语 SRT，中文中位延迟 5.97 秒、P95 10.89 秒，ASR 与翻译共用 26.11 秒完成预加载。保留 Large CTC、改用内存输入与 CT2 beam 3 后，同一段音频的中位数为 2.93 秒、P95 为 7.13 秒。不同分段配置可以产生不同句界，延迟按各自输出统计。[原版](../benchmarks/core-results/live-original.json) · [Large CTC 与 CT2](../benchmarks/core-results/live-int8.json)

| 数学课前 64 秒 | 中文延迟中位数 | 中文延迟 P95 | 临时 WAV 数 | 结束时留存历史 PCM |
| --- | ---: | ---: | ---: | ---: |
| 原版 | 5.97 秒 | 10.89 秒 | 12 | 3,623,168 字节 |
| 首轮课堂配置 | 2.28 秒 | 4.91 秒 | 0 | 0 字节 |
| 最终课堂配置，限制四 token 重复 | 0.96 秒 | 2.00 秒 | 0 | 0 字节 |

三次均完整处理 2,000 个采集块并输出 12 条 SRT，丢块、跳段和失败数均为零。首轮与最终课堂配置的俄语文本和时间码逐条相同，12 条中有 1 条中文发生变化。最终配置的识别与翻译预加载共 3.00 秒。延迟是各次实际观察值，不能把两次运行时间的全部差额归因于一个开关。[首轮课堂配置](../benchmarks/core-results/live-classroom.json) · [最终课堂配置](../benchmarks/core-results/live-classroom-constrained.json) · [两段讲座逐条核对](../benchmarks/core-results/repetition-audit.json)

上下文试验复用 24 条 FLEURS 的实际识别输出。每段独立翻译时，原版 chrF 16.93，首轮课堂配置 18.45。假设可以提前知道每条录音的句末，把各段拼回整句再翻译，两者分别为 15.84 和 18.10。只有三条录音跨段。课堂入口继续逐段提交，跨句指代仍有误译，例如数学课里修饰“运动”的俄语从句被译为“保护它的人”。此组结果不足以判断长篇上下文的收益。[原版逐句结果](../benchmarks/core-translation-results/cascade-original.json) · [首轮课堂配置](../benchmarks/core-translation-results/cascade-classroom.json)

加入解码约束后，这 24 条从俄语音频到中文的两种译法都与首轮逐条相同。最终实际逐段字幕的 chrF 仍为 18.45。[最终端到端结果](../benchmarks/core-translation-results/cascade-constrained.json)

在 90 分钟等量的 FLEURS 循环音频上，以 CPU 可处理的速度运行实际采集回调、Silero 和分段线程，耗时 111.41 秒。168,750 个块全部处理完毕，丢块和序号间隙均为零，队列最高占用 192/320。共发出 517 个语音段、284,427,136 字节 PCM，结束后留存 0 段、0 字节。每五分钟采样的进程工作集为 125.18–128.27 MiB。原版在 64 秒双语回放结束时仍持有 3,623,168 字节 PCM。90 分钟试验覆盖采集与 VAD，双语推理的持续回放另列。[长音频压测明细](../benchmarks/core-results/vad-90min.json)

第二段验证取 Zaliznyak 语言学课前 4 分钟。首轮课堂配置的第 10 条出现连续 126 个逗号，第 18 条只有 40 个“哈”。第 25 条也反复生成“你”。使用 CTranslate2 的四 token 解码约束后，第 10 条译出了名字、绰号与姓氏，第 18 条译出了世纪信息，但仍有短促的“哈哈哈哈”和姓名误译。两次都产出 30 条 SRT，对应 7,500 个音频块，丢块、跳段和失败数均为零。中文延迟中位数分别为 3.63、1.30 秒，P95 为 13.33、2.01 秒。这是同机不同时段的原速回放，队列等待和整机负载也会影响延迟。[首轮回放](../benchmarks/core-results/live-philology.json) · [约束后回放](../benchmarks/core-results/live-philology-constrained.json)

为单独测量解码开销，又将这三条俄语送入同一个已预热的 CT2 实例，按关、开、开、关的顺序交叉运行，后半轮反转句序。每项配置各 6 次，翻译中位耗时从 0.89 秒降至 0.50 秒。六次无约束输出均触发长串重复检测，开启后六次均未触发。检测条件为 1–12 个字符组成的片段连续出现至少六次。源端允许教师重复讲话。这项计数用于发现异常，无法替代语义评估。[配对运行明细](../benchmarks/core-results/decoder-paired.json)

真实麦克风另经双击启动器对应的 GUI 路径验证。模型在 CPU 上就绪后，安静环境中的 3.06 秒采集收发均为 93 块，丢块、序号间隙、设备状态告警和字幕积压均为零。工作进程正常退出，麦克风和窗口均已关闭。这次没有人说话，字幕内容的验证使用讲座回放。[麦克风及 GUI 记录](../benchmarks/core-results/gui-microphone.json)

最终源码在本机通过全部 752 项 pytest 测试，耗时 45.71 秒，`pip check` 通过。回归覆盖原 GUI 与 SRT 行为、内存输入和仅支持文件的识别器、WASAPI 协商、模型离线预检、词表损坏回退及解码约束。数据覆盖两位授课者中的部分课堂场景。语速、麦克风距离、混响和专业词汇都会影响实际表现。完整讲座只有俄语参考，中文采用对齐语料的自动评分和字幕抽查，没有进行整堂课的人工双盲翻译评审。

本机 `output/core-validation-20261205` 保留六份实测双语 SRT 与两份真实 GUI 采集日志。文件名区分原版、中间方案和最终课堂配置，便于直接核对时间码、翻译和生成循环。机器可读报告、模型来源与复现脚本保存在本地 Git 分支。

## 复现实验

使用 Python 3.11，评测环境另装 `sacrebleu`、`soundfile` 和 `pyarrow`。只在获取公开研究语料时联网。选择每次运行专用的新报告路径和暂存目录。初始基线可将 `PYTHONPATH` 指向旧提交的 src，使用同一份回放脚本。两次运行的模型目录和线程数应一致，除非该变量就是比较对象。

```powershell
$env:PYTHONPATH = 'src'
$env:OMP_NUM_THREADS = '4'
$env:MKL_NUM_THREADS = '4'
.\.venv\Scripts\python.exe benchmarks/fetch_fleurs.py .codex-tmp/eval-fleurs
.\.venv\Scripts\python.exe benchmarks/compare_asr.py .codex-tmp/eval-fleurs/manifest.json .codex-tmp/asr-report.json --asr-int8 output/core-models/gigaam-v3-e2e-rnnt-int8
.\.venv\Scripts\python.exe benchmarks/evaluate_classroom_translation.py --engine nllb-ct2 --model output/core-models/nllb-ct2-int8 --beams 3 --glossary benchmarks/mathematics_glossary.json --output .codex-tmp/mt-report.json
.\.venv\Scripts\python.exe benchmarks/evaluate_cascade.py .codex-tmp/eval-fleurs/manifest.json .codex-tmp/asr-report.json .codex-tmp/cascade.json --segmentation two_thirds --engine nllb-ct2 --model output/core-models/nllb-ct2-int8 --beams 3 --glossary benchmarks/mathematics_glossary.json
.\.venv\Scripts\python.exe benchmarks/soak_audio.py .codex-tmp/eval-fleurs/manifest.json --minutes 90
```

从上述讲座快照取得 `data.parquet`，传给 `benchmarks/replay_lecture.py asr` 或 `live`；脚本核对固定 SHA-256，`--help` 列出参数。基线与候选对照的语料下载只供开发，应用本身不需要它们。完整源码研究和许可选择见[上游源码与采用决策](classroom-upstream.md)。
