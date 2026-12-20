# 1.2.0 开发与验证

开发环境使用 Windows x64 和 Python 3.11–3.13。以下命令在已激活的项目虚拟环境里从仓库根目录运行。模型、编译工具和评测数据只用于相应阶段。

```powershell
python -m pip install -e ".[dev,packaging]"
python -m ruff check src tests packaging benchmarks
python -m mypy
python -m pytest -q --cov --cov-report=term:skip-covered --cov-fail-under=76
```

Ruff 检查所有运行时源码与测试，mypy 对整个应用及无注解函数体执行检查。字幕事件、传输、状态、排队和归档等九个模块还要求所有函数提供参数及返回值类型。pytest 的覆盖率同时统计语句与分支。Windows CI 在三种 Python 版本上执行同样的源码检查。公开课堂回放和模型实测单独运行，使用分发包所需的真实资产。[CI 配置](../.github/workflows/tests.yml)

后台线程的未处理异常和对象销毁时未能抛出的异常会使 pytest 失败。Tk 测试会在创建窗口的线程上释放资源。遇到跨线程析构错误时检查此前的窗口生命周期，错误可能在后续用例触发垃圾回收时才出现。

## Windows 界面验收

在已激活的开发环境运行 `python -m live_subtitles overlay-demo --duration 0` 可查看演示字幕。该命令还会模拟一次翻译故障和长句。追加 `--classroom` 改用循环的数学课例句，演示俄文预览、双行、分页和短问句，并关闭故障注入。追加 `--caption-mode reading` 可验证旧版滚动，追加 `--caption-mode study` 可验证严格对齐。演示不调用麦克风或模型，会按现有归档规则写入演示 SRT。使用 `live-overlay --no-auto-start` 可检查真实输入和模型设置。

`tests/test_desktop_ui.py` 在同一个 Tcl 解释器里为每个用例创建独立窗口，在屏幕工作区外测试中、俄、英三种语言，模拟 96、144、192 DPI。输入、模型和剪贴板由测试替身隔离。该组用例覆盖回顾、选区、新会话、滑块、键盘、错误导航、窗口位置和滚动。真实多显示器间移动仍需在相应硬件上测试。

## 翻译设备验收

用 `RU_ZH_TRANSLATION_DEVICE` 分别选择 `auto`、`cpu` 和有硬件条件时的 `shared`。回放报告的 `translation_backends` 记录工具栏变化。传入 `--resources` 时每 250 毫秒采样，配合 `--kill-after 1` 检查两句之间的中断与恢复。结束后还原原来的环境变量。

用已安装程序执行 `ru-zh-subtitles.exe verify-install --audio sample.wav --report result.json`，输入为单声道 16 kHz PCM16 WAV，报告文件须尚不存在。报告中的 `translation` 列出最后一次实际使用的设备、模型层数和 CPU 回退原因。省略音频时只检查文件，不加载模型。[实测条件](acceleration-091.md)

## Windows 麦克风刷新验收

同时连接内置和 USB 麦克风，在已打开的设置窗口中点击“刷新”，检查设备名、音频接口和默认标记。选择一个具体设备后拔出，再点“刷新”，应提示该设备不可用。重新插回后再检查一次。选择“系统默认”时，即使未手动刷新，开始前仍会重新查询。

0.6.3 在本机使用实际 HyperX Cloud III 和 Realtek 端点，通过测试进程的 `PA_RECOMMENDED_INPUT_DEVICE` 覆盖 MME 默认设备，在同一 Tk 窗口中来回切换四次。每次直接查询仍返回旧默认，点击刷新后四次均显示新默认，从按钮调用到控件更新为 27–33 ms。HyperX 的 WASAPI 端点通过 16 kHz 单声道格式协商。此次自动化验证用设备表回放覆盖拔出、编号重用及重插。原始记录在本地 `output/validation-063/windows-microphone.json`。

## 课堂评测

[1.2.0 记录](caption-engine-120.md)涵盖实时、阅读和学习模式。[上轮回归记录](review-regression.md)列出了基线、故障注入和安装验证。日常回归可使用下面的 260 秒样本。

[字幕稳定性验证](reading-080.md) 说明如何重放两个版本、对比逐句上屏记录及两份 SRT。[加速配置](low-latency.md) 另列可选 Vulkan 组件、CPU 回退和早期版本的性能数据。

固定录音为 `dangrebenkin/long_audio_youtube_lectures` 的 `a25340ff06f52197571e93bed55435d57f4825ca`，回放前验证整个 parquet 的 SHA-256。数学课为 savvateev，语言学课为 zaliznyak。短句质量评测使用固定版本 FLEURS 的 24 条俄语音频和对齐中文参考。以下示例中的 `$lecture` 指向录音，`$run` 指向新的本地实验目录。回放器以真实时钟替代麦克风输入，保留 GUI、子进程、ONNX、llama.cpp、字幕动画和 SRT。[录音读取与校验](../benchmarks/replay_lecture.py)

```powershell
$assets = "output/unified-assets"
python benchmarks/fetch_fleurs.py "$run/fleurs" --count 24
python benchmarks/evaluate_release.py $assets "$run/fleurs" $lecture "$run/legacy.json" --short-only
python benchmarks/evaluate_release.py $assets "$run/fleurs" $lecture "$run/accuracy.json" --short-only --smart-segments
python benchmarks/classroom_latency.py prepare $lecture "$run/class.wav"
$env:LOCALAPPDATA = Join-Path $run "user"
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
python benchmarks/replay_gui_incident.py "$run/class.wav" "$assets/vad/silero_vad.onnx" "$run/class" --seconds 260 --resources
python benchmarks/check_classroom_release.py "$run/class" "$run/audit.json"
```

GUI 回放默认使用全新配置的双行实时模式。将回放命令中的输出目录分别改成新目录，再用 `--caption-mode reading`、`--caption-mode study` 复核滚动和对齐。可选参数 `--strict`、`--no-smart-segments`、`--no-pretranslate`、`--width` 和 `--height` 用于单项对照。报告的 `display_audit` 列出跳过上屏、只显示了部分页面、会话历史完整性和实测对齐情况。默认验收要求所有译文完整上屏，允许实时追赶的产品行为不会放宽验收标准。逐词比较使用相同的基线词尾时间文件，遇到任何增删词或跳过上屏会中止。

```powershell
python benchmarks/classroom_latency.py compare "$run/class.wav" $clock $baseline "$run/class" "$run/comparison.json" --require-targets
```

`$clock` 和 `$baseline` 分别指向[对照实验](classroom-latency-110.md)的词尾 JSONL 和旧版 GUI 回放目录。比较计算包含该词的字幕第一次出现的时间。另记最后一页上屏时间和每页实际停留，避免让分页或跳过掩盖阅读延迟。

加上 `--require-targets` 时，检查器会用未舍入的数值核对 35 个句末、456 个单词的中位数及 P95，以及译文就绪至首次显示的 P95。未达标时仍保存比较文件，并返回失败状态。严格对齐回放还要求每条译文都有实际配对检查记录。比较短句质量时，两次运行要使用相同的音频、模型和实际翻译设备。CPU 和 Vulkan 的提示词不同，不宜跨设备直接比较 chrF。

在 Python 中调用 `replay_lecture.read_lecture(path, name)` 读取额外的课堂样本，其中 `path` 是数据文件的 `Path` 对象。用 `zaliznyak` 的前 300 秒或 `savvateev` 的前 240 秒，以 16 kHz 单声道浮点 WAV 保存为回放输入，分别附加 `--seconds 300` 或 `--seconds 240`。这两个样本不使用固定 260 秒样本的词尾文件。固定 260 秒样本沿用 1.0.0 的词尾时钟。额外两段使用 1.1.1 的声学端点，暂时关闭它的提前断句，先核对整个俄语词序列再测延迟。以数学样本为例，在独立的 PowerShell 进程中将 `$env:PYTHONPATH` 指向 1.1.1 的 `src` 目录或归档。以下命令使用当前工作区的评测脚本和旧版模块。

```powershell
python benchmarks/classroom_latency.py clock "$run/math-240.wav" $assets "$run/clock-math.jsonl" --reference-version 1.1.1
```

回到当前开发环境。假设数学课的 GUI 回放保存在 `$run/math`，用下列命令核对录音格式、时长对应的块数、档案和俄语词序列，再生成独立的延迟统计。

```powershell
python benchmarks/classroom_latency.py measure "$run/math-240.wav" "$run/clock-math.jsonl" "$run/math" "$run/timing-math.json"
```

额外片段只报告整体分布，不套用固定样本的分课程时间范围和目标判定。输出包含音频和词尾文件的 SHA-256，便于核对实验输入。计时基于识别器估计的词尾，未经人工逐词校准。

需要单独分析整段讲座时，可省略 `--short-only`。比较翻译上下文使用 `python benchmarks/translation_context.py $assets "$run/context.json" --paired`。排查持续内存增长时，可将回放输入换成 `$lecture`，按需调整观察时长。回放进行时可在另一个 PowerShell 窗口运行 `benchmarks/watch_replay_memory.ps1 -LogDirectory "$run/user/ru-zh-live-subtitles/logs" -GuiOutput "$run/class"`，记录各进程私有内存、工作集、累计 CPU、句柄和 GUI 资源。

检查器核对音频块数、两份 SRT 的文件名、正文和时间轴。用 `--baseline` 指定从同一位置开始的旧版双语 SRT。等长回放应当逐句匹配，包括末句。若基线更短，且末句在长回放中从同一时刻开始、继续到更晚的位置，才排除这条被提前截断的字幕。

可在 Windows 上重放两种主动操作。两条命令都接收完整的 260 秒 WAV。第一条在前 46 秒按实际显示进度暂停两次，分别继续和跳回最新。第二条截取最后 68 秒，在窄窗和大字号下触发自动追赶。

```powershell
python benchmarks/replay_caption_controls.py pause "$run/class.wav" "$assets/vad/silero_vad.onnx" "$run/pause"
python benchmarks/replay_caption_controls.py overrun "$run/class.wav" "$assets/vad/silero_vad.onnx" "$run/overrun"
```

普通回放的完整显示检查在这两个场景下预期会失败。专用检查器会核对失败项目、画面和进程是否保持、手动与自动跳过计数，以及完整存档。查看各目录的 `exercise.json` 获取结果。两个场景均不纳入延迟验收。

同一回放器支持两种可复现故障。分别使用新的输出目录和用户日志目录，运行 `--seconds 55 --stall-after 25` 或 `--seconds 64 --kill-after 1`。前者在保留设备句柄时停止回调，后者关闭本次模型实例的翻译子进程。单元测试还覆盖译文排队、持久化失败、管道半帧和字幕重复生成。

## 字幕阅读回放

在 Windows 上，将 `$ClassZip` 指向含原始 worker 日志、俄文和双语 SRT、preferences.json 的课堂导出。第一条命令按翻译完成时刻重放所有策略。第二条命令以相同时间序列驱动原生 Tk/GDI 窗口并回读两份归档，再按原速播放一对连续字幕。`$PrivateOut` 必须是新的本地目录，其中包含课堂内容。[测量口径和结果](classroom-reading-061.md)

```powershell
python benchmarks/replay_reading.py $ClassZip
python benchmarks/replay_reading_windows.py $ClassZip $PrivateOut
```

## Windows 字幕渲染验收

在可见的 Windows 桌面运行以下命令，PATH 中需要 FFmpeg。每次指定一个新目录。脚本创建合成测试窗口，只录制窗口内 480 × 144 像素的区域。它检查真实提交的 BGRA 位图以及解码后的桌面帧。用旧源码复现时省略 `--verify`，保留回跳计数。[检测方法与对照](rendering-062.md)

```powershell
python benchmarks/audit_render_windows.py "$run/render" --verify
python benchmarks/audit_render_windows.py "$run/render-fast" --verify --hz 90 --scenes outline hidden reverse
python benchmarks/audit_render_windows.py "$run/render-alpha" --verify --contrast --scenes outline hidden invisible
```

## 本地离线包

构建过程使用 `packaging/windows_resources.py` 从应用图标绘制代码生成十种 Windows 图标尺寸。资源管理器显示的版本来自 `pyproject.toml`。安装器使用 Inno Setup 7 自带的英语、简体中文和俄语语言文件。

使用锁定模型准备 `output/unified-assets`。构建含 GPU 加速的发行版时，先按[加速组件准备步骤](low-latency.md)放置 `output/accelerators/ggml-vulkan.dll`，否则仅打包 CPU 版本。在仓库根目录执行以下命令，`$iscc` 指向 Inno Setup 7 的 ISCC.exe。为每次发行选择新的 `--workpath`、`--distpath` 和 `--output`，避免增量打包带入旧模块。第一次构建生成 Setup、五个依赖 ZIP，以及供维护者留存的 `dependencies.json`。

```powershell
python -m PyInstaller --distpath dist/current --workpath build/current packaging/offline.spec
python packaging/build_offline.py --dist dist/current/ru-zh-subtitles --assets output/unified-assets --iscc $iscc --output output/full-package
```

| 交付物 | 文件归属 |
| --- | --- |
| 版本化 Setup | 应用 EXE、可选 Vulkan 后端、PyInstaller 生成的 base_library.zip、术语表、资产清单、特征参数、流式配置、应用文档及所移植源码的许可 |
| python-cpu | 固定 Python、Tcl/Tk、音频和 ONNX 等第三方原生运行库及对应许可 |
| gigaam-v4-fp32 | 俄语识别 ONNX 权重、分词器及上游许可 |
| hy-mt3-q8_0 | 中文翻译 GGUF 权重及上游许可 |
| silero-vad | 语音活动检测权重及上游许可 |
| llama-cpu | llama.cpp CPU 服务、CPU 指令集 DLL 及对应许可 |

普通更新复用上一版构建索引。打包器比较每个组件的相对路径和全部文件的 SHA-256，一致时只生成新版 Setup。复用既有 Python 组件时，请使用原发行环境。即使包版本相同，切换安装工具或虚拟环境路径也可能使 NumPy 的安装记录发生变化。某个依赖有变化时重新运行完整构建，按内容命名的 ZIP 可用于识别需要分发的组件。各 ZIP 包的成员顺序、时间戳和权限元数据固定。应用自有的新文件默认进入 Setup。

```powershell
python packaging/build_offline.py --dist dist/current/ru-zh-subtitles --assets output/unified-assets --iscc $iscc --reuse-index output/unified-release-060/split/dependencies.json --output output/app-update
```

用户首次安装只需 EXE 和五个 ZIP。在原目录升级只需 EXE，安装器直接对已装文件计算 SHA-256，兼容此前使用相同依赖的单文件安装版。若本机组件不匹配，Setup 列出缺失或损坏的压缩包，并在写入应用之前校验所需 ZIP 的完整哈希。安装目录以外的个人设置、日志和字幕独立保存。

独立目录验收使用 `/VERYSILENT /SUPPRESSMSGBOXES /VALIDATION=1 /NOICONS /NORESTART /DIR=<目录>`。在安装后的程序上运行 `verify-install --audio <PCM16 WAV> --report <新 JSON>` 可核对字幕和时间戳。[模型与资产来源](unified-release.md) · [分包构建](../packaging/build_offline.py) · [安装程序](../packaging/offline.iss)
