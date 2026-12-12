# 俄中字幕的本地加速与验证

## 本地运行

保留 GigaAM-v4 640 ms FP32 和 Hy-MT3 1.8B Q8_0。识别仍由 CPU 负责，音频分块、静音确认、最长时长回切和术语表沿用原配置。翻译服务优先使用通过验证、报告至少 3 GiB 可用显存的 NVIDIA Vulkan 设备。未安装加速组件、校验失败、显存不足或服务启动失败时使用 CPU。运行时不联网。设置环境变量 `RU_ZH_TRANSLATION_DEVICE=cpu` 可强制使用原 CPU 翻译路径。

加速组件来自 [llama.cpp b13007](https://github.com/ggml-org/llama.cpp/releases/tag/b13007) 的 `llama-b13007-bin-win-vulkan-x64.zip`。新建模型目录时，在原有 `packaging/stage_assets.py` 命令后加 `--vulkan-zip <压缩包路径>`。已有模型目录时可单独运行以下命令，参数为下载的 ZIP。两种方式都会校验压缩包，且不会覆盖已存在的 DLL。

```powershell
python -c "from pathlib import Path; import sys; sys.path.insert(0,'packaging'); from stage_assets import stage_vulkan; stage_vulkan(Path(sys.argv[1]),Path('output/accelerators'))" $zip
```

可选 DLL 存放在与模型目录同级的 `accelerators` 下，避免 CPU 服务自动加载。构建脚本会校验 DLL 后将其带入应用安装包。五个依赖包的划分不变。已发布的安装包不会自动更新。

GPU 翻译进程默认每秒执行一次 [Vulkan 保活操作](https://github.com/ggml-org/llama.cpp/blob/b13007/ggml/src/ggml-vulkan/ggml-vulkan.cpp#L15984-L16004)，减少相邻字幕之间的唤醒等待。这可能增加笔记本空闲功耗。设置 `GGML_VK_KEEPALIVE=0` 可关闭保活，仍使用 GPU。不修改系统电源设置。

## 0.7.0 历史测量

下文的中文前缀和预览仅适用于 0.7.0。0.8.0 已移除中文预览显示，保留后台预译。见[新旧版同机回放](reading-080.md)。

### 字幕从何时开始计时

GUI 模式下，语音置信度开始下降时，在识别状态副本上尝试解码句尾。如果候选原文有句末标点，可以提前翻译。翻译线程优先处理确认队列，只保留一个候选。为避免词间短暂停顿造成闪烁，检测到静音后再等 7 个音频块（224 毫秒）才允许显示。中文前缀达到六个汉字时可以先显示一次，完整候选到达时再更新，末尾的省略号表示仍可能修订。前一条字幕未读完时保留原来的阅读时间。恢复说话会撤掉预览。

最终俄文来自完整的实时解码。序号和原文逐字匹配时复用候选译文，否则按最终原文翻译。确认前的内容不会进入历史、SRT 或成功计数。无加速组件时不做候选推理。

以下测量从同一份 SRT 的语音结束时间算至 Tk 调用原生字幕渲染器返回。它包含识别、翻译、队列等待、显示轮询和阅读等待，未测麦克风硬件缓冲与显示器扫描。首段可读中文只计最终译文保留的前缀。已撤回的候选不计，没有匹配预览时使用正式显示时刻。完整译文按与定稿逐字一致的首个完整候选计时，不计附加的预览标识。定稿时间还要求确认完成、从阅读队列实际显示。

## 本机实测

2026 年 12 月 12 日，Windows、i7-13700H、16 GiB 内存、RTX 4060 Laptop 8 GiB。在同一台机器上分别以原速回放 81 秒，经过真实的 Tk 窗口、子进程、原生绘字与双份 SRT 写盘。输入来自录音。下表是各一次回放的 7 条字幕统计，P95 使用线性插值。样本较少，结果不代表长课或其他显卡的表现。[逐条计时与质量记录](../benchmarks/unified-results/latency-windows-20261212.json)

| 从语音段尾算起 | 原版 CPU 中位数 | 新版中位数 | 原版 P95 | 新版 P95 |
| --- | ---: | ---: | ---: | ---: |
| 首段可读中文 | 1.979 秒 | 0.192 秒 | 2.786 秒 | 1.324 秒 |
| 与定稿一致的完整译文 | 1.979 秒 | 0.352 秒 | 2.786 秒 | 1.397 秒 |
| 正式定稿上屏 | 1.979 秒 | 0.642 秒 | 2.786 秒 | 1.439 秒 |

首段中文中位数约快 10.3 倍，完整译文约快 5.6 倍，正式定稿约快 3.1 倍。默认 600 毫秒静音确认仍是定稿的主要等待时间。第六条为了等上一条读完，到 1.779 秒才显示。两次均处理全部 2,532 块，7 份俄文和时间戳一致，没有丢块、跳段或翻译失败。新版在句中停顿时曾撤回两次预览，均未入档。按原始六段录音合并对应的 SRT，词错误同为 3/108，中文 chrF 从 26.69 到 26.85。

关闭保活的对照回放中，首段中文中位数为 0.221 秒，完整译文为 0.450 秒，定稿为 0.632 秒。保活的收益受显卡状态影响。测试未测量耗电量。

| 进程树资源 | 原版 CPU | 新版 Vulkan |
| --- | ---: | ---: |
| 开始监听至结束的 CPU 时间 | 58.34 秒 | 24.28 秒 |
| 含加载阶段的工作集峰值 | 3,175 MiB | 1,600 MiB |
| 含加载阶段的私有提交峰值 | 2,668 MiB | 4,920 MiB |

每 250 毫秒采集一次 GUI、识别进程和翻译服务的数据，同一时刻相加后取峰值。CPU 时间下降约 58%，工作集下降约 49.6%。工作集可能重复计入共享页，私有提交量包含已提交但未驻留的内存。GPU 还需显存，不能据此认定总内存开销减半。整场测试从启动到退出由 90.38 秒增加到 97.54 秒，实时字幕延迟指标不包含模型加载。

## 质量对照

24 条 FLEURS 俄语录音（281.88 秒）与人工中文参考对齐，原版和修改版都使用同一批样本。识别用词错误数除以参考词数，翻译用 sacreBLEU 的语料级 chrF，分数越高表示字符序列重合越多。分数不等于人工判断的准确率。GPU 保留原来的确定性解码和术语提示，并在[模型提示词](https://huggingface.co/tencent/Hy-MT3-1.8B)中明确源语言为俄语。CPU 保留原提示词。

| 测试 | 原版 CPU | 新版 Vulkan |
| --- | ---: | ---: |
| 俄语词错误 | 25/450 | 25/450 |
| 音频经识别和翻译后的中文 chrF | 28.28 | 30.07 |
| 12 条课堂原文 chrF，术语命中 | 50.51，30/32 | 47.02，31/32 |
| 32 条通用原文 chrF，术语命中 | 53.75，48/64 | 55.05，49/64 |
| 同批 FLEURS 人工俄文直接翻译 chrF | 32.41 | 31.51 |
| 另选 24 条未用于选提示词的 FLEURS 人工俄文 chrF | 27.67 | 27.92 |

前三组纯文本对照的原版数据取自仓库的 [Q8_0 测试记录](../benchmarks/unified-results/mt-Q8_0.json)。额外的纯文本对照从同一固定版本的俄中测试集取交集，去除已有 24 个编号，按数值顺序取最小的 24 个，两种后端均在本机运行。课堂样本中，原本错译为“交卷”的指令改为“合上笔记本”，但“录像”仍可能误译为“报名情况”。样本较少，不能推断所有课堂场景都会受益。

## 复现

在 Windows 的项目开发环境中运行，`$run` 指向新的实验目录。用 `benchmarks/fetch_fleurs.py` 取得 24 条录音，用清单前 6 条生成原速回放文件。每条后插入 1 秒静音，最后补齐到 81 秒。进程树资源采样依赖开发环境的 psutil，应用本身不导入它。

```powershell
$assets = "output/unified-assets"
python benchmarks/fetch_fleurs.py "$run/fleurs" --count 24
@'
from pathlib import Path
import json, numpy as np, soundfile as sf, sys
p = Path(sys.argv[1])
rows = json.loads((p / "fleurs/manifest.json").read_text("utf8"))["samples"]
x = np.concatenate([np.append(sf.read(p / "fleurs" / r["file"], dtype="int16")[0],
                              np.zeros(16000, dtype="int16")) for r in rows[:6]])
sf.write(p / "six.wav", np.pad(x, (0, 81*16000-len(x))), 16000)
'@ | python - $run
$env:LOCALAPPDATA = Join-Path $run "user"
python benchmarks/replay_gui_incident.py "$run/six.wav" "$assets/vad/silero_vad.onnx" "$run/gui" --seconds 81 --resources
python benchmarks/evaluate_release.py $assets "$run/fleurs" unused "$run/quality.json" --short-only
python benchmarks/compare_hy.py "$assets/llama/llama-server.exe" "$assets/mt/Hy-MT3-1.8B-Q8_0.gguf" "$run/fleurs" "$run/mt.json"
```
