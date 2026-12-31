# 1.5.2 开发、验证和离线打包

## Rust 桌面版

黑胶界面的「界面外观」位于左栏语言切换上方。支持浅色、深色、七种预设主题色和自定义 RGB。常规运行将 `ui_mode` 和 `ui_accent` 写入原偏好文件，旧配置默认使用深色和紫色。切换外观只重绘主窗，恢复字幕样式不会清除界面偏好。演示与录音回放不会改写偏好。用 `target/release/ru-zh-subtitles.exe overlay-demo --language zh --show-russian --text-outline --duration 0` 可播放内置台词，无需接入麦克风。

使用 Windows x64、稳定版 MSVC Rust 工具链和 Windows SDK。默认入口为 `native/main.rs`。运行时从 EXE 旁加载 `assets`、`runtime` 和 `accelerators`。开发时也可设置 `RU_ZH_HOME` 指向完整离线安装根目录。隔离回放可分别设置 `RU_ZH_DATA`、`RU_ZH_SUBTITLES`、`RU_ZH_DOWNLOADS`。Python 仅用于对照测试和构建工具。运行窗口测试需要安装 pywin32 和 psutil。

```powershell
cargo fmt --all --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cargo build --locked --release
$env:REFERENCE_PYTHON = (Resolve-Path .venv/Scripts/python.exe).Path
cargo test --locked reference::parity -- --ignored --nocapture
python -B benchmarks/verify_native_windows.py --exe target/release/ru-zh-subtitles.exe --work .codex-tmp/native-demo
```

黑胶版主窗与字幕窗使用同一条连续曲线，外沿、面板和嵌套控件的圆角半径分别为 36、20 和 12 个逻辑像素。两级内缩分别为 16 和 8。首次打开时，如果两窗均未保存位置且屏幕空间足够，两窗等宽并上下间隔 16 个逻辑像素。之后可独立移动和缩放。主窗口保留系统菜单、任务栏和原生移动缩放，应用绘制右上角的最小化与关闭按钮。拖动顶部空白区域可以移动主窗口。字幕窗边缘维持最低一档非零透明度，确保鼠标可以命中。

在独立桌面生成实窗截图还需要 Pillow。下列命令按 150% 缩放绘制两个窗口。UI 测试导出主窗四角覆盖率及三个内置字幕场景的原始图层。截图脚本先核对实窗的颜色，再保留 PNG 透明度。省略 `--layers` 时保留 Windows 打印接口提供的合成背景。输出和工作目录均使用新目录。

```powershell
$layers = New-Item -ItemType Directory -Path .codex-tmp/ui-layers
$env:RU_ZH_DEMO_LAYERS = $layers.FullName
try { cargo test --locked ui:: } finally { $env:RU_ZH_DEMO_LAYERS = $null }
python -B benchmarks/capture_native_ui.py --exe target/release/ru-zh-subtitles.exe --home dist/native/ru-zh-subtitles --work .codex-tmp/ui-profile --out output/ui-gallery --layers $layers.FullName
```

安装有本地 FLEURS 语料时，可设置 `RU_ZH_HOME` 为 Rust 安装目录，`FLEURS_MANIFEST` 为语料的 manifest.json，运行 `cargo test --release --locked reference::corpus -- --ignored --nocapture`。程序校验各录音的 SHA-256，同一 WAV 依次送入两套实现，逐条比较原文、样本位置和断句信息。

窗口验证脚本仅在隔离桌面发送窗口消息。使用新的工作目录。增加 `--home 安装目录 --wav 录音.wav --mode cpu` 可运行 16 kHz 单声道端到端测试。另可用 `--cancel` 检查准备期间退出。安装后的 `verify-install --audio 测试.wav --report 新文件.json` 接收 PCM16。实时回放使用 `live-overlay --replay 文件.wav`，也支持 32 位浮点录音。

构建离线安装程序时，先按下文准备 `output/classroom/assets` 和同级的 Vulkan 组件。构建机需要 v0.6.0 的原始运行库 ZIP，从中提取已校验的 ONNX Runtime、PortAudio 与 MSVC DLL。分发时仅需安装程序和四个语音、翻译依赖 ZIP。外部组件的归档哈希与文件清单由 [native-deps.json](../packaging/native-deps.json) 固定。安装器沿用原 AppId 和原有组件校验流程。

```powershell
python -B packaging/build_native.py --exe target/release/ru-zh-subtitles.exe --assets output/classroom/assets --packages output/unified-release-060/split --work build/native-inno --output dist/native/v1.5.2 --iscc "$env:LOCALAPPDATA/Programs/Inno Setup 7/ISCC.exe"
```

## Python 1.4.3 对照与历史构建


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

`python -m live_subtitles overlay-demo --duration 0 --srt-dir "$run/demo"` 使用合成事件测试长句、分页、闪烁和错误恢复，既不调用模型也不使用麦克风。`live-overlay --no-auto-start` 可在停止状态检查真实设备和设置。

`tests/test_desktop_ui.py` 在屏幕工作区外创建独立 Tk 窗口，测试中、俄、英三种语言与 96、144、192 DPI。设备、模型和剪贴板由替身隔离。额外检查启动、设置页导航、小窗口下的入口、俄文开关、单行与双行切换、拖动、隐藏工具栏、停止后末页保留和再次启动。显示验证使用真实 Windows 控件。

## 术语和计算机课堂样本

已校验的 1.2.0 开发资产可复制到新的独立目录。以下命令重建应用的术语表和 manifest，逐项核对原模型与 Vulkan 插件。`output/classroom` 须不存在，旧资产保留给基线。后续 GUI 和构建使用同一目录。发布前用新清单复核整份副本，成功后一次改名。若 Windows 临时占用新文件，改名在一秒内有限重试。目标已存在时直接退出。失败的副本留在报错所列临时目录，不会成为默认资产。

```powershell
python packaging/restage_classroom.py output/unified-assets output/classroom
$assets = "output/classroom/assets"
python benchmarks/evaluate_computing.py $assets "$run/text.json" --split dev tune --require-gpu
```

[课堂评测说明](../benchmarks/computing/README.md)区分原文翻译、独立语音、合成语音和录音回放。在校验参考和冻结候选后再加入 `holdout`。比较旧版时在独立进程中指定旧版 src 的 `PYTHONPATH` 和其原配的 `output/unified-assets`，使用当前文本评测脚本。GUI 回放使用各自版本的脚本。请勿将私有录音、模型输出和原课件加入 Git。

程序支持 `live-overlay --glossary FILE.json` 扩展本地计算机术语。示例文件为 `{"план счётов": "会计科目表"}`，编码 UTF-8，最多 256 对。自定义词按词边界和原词形匹配，同长度优先。内置词的词头、别名、发音、优先级和语境约束见[资源](../resources/terminology.json)。安装目录内的资产受清单保护，直接修改会使校验失败。

## 翻译设备验收

用 `RU_ZH_TRANSLATION_DEVICE` 分别选择 `auto`、`cpu` 和有硬件条件时的 `shared`。回放报告的 `translation_backends` 记录工具栏变化。传入 `--resources` 时每 250 毫秒采样，配合 `--kill-after 1` 检查两句之间的中断与恢复。结束后还原原来的环境变量。

用已安装程序执行 `ru-zh-subtitles.exe verify-install --audio sample.wav --report result.json`，输入为单声道 16 kHz PCM16 WAV，报告文件须尚不存在。报告中的 `translation` 列出最后一次实际使用的设备、模型层数和 CPU 回退原因。省略音频时只检查文件，不加载模型。[实测条件](acceleration-091.md)

## Windows 麦克风刷新验收

同时连接内置和 USB 麦克风，在已打开的设置窗口中点击“刷新”，检查设备名、音频接口和默认标记。选择一个具体设备后拔出，再点“刷新”，应提示该设备不可用。重新插回后再检查一次。选择“系统默认”时，即使未手动刷新，开始前仍会重新查询。

0.6.3 在本机使用实际 HyperX Cloud III 和 Realtek 端点，通过测试进程的 `PA_RECOMMENDED_INPUT_DEVICE` 覆盖 MME 默认设备，在同一 Tk 窗口中来回切换四次。每次直接查询仍返回旧默认，点击刷新后四次均显示新默认，从按钮调用到控件更新为 27–33 ms。HyperX 的 WASAPI 端点通过 16 kHz 单声道格式协商。此次自动化验证用设备表回放覆盖拔出、编号重用及重插。原始记录在本地 `output/validation-063/windows-microphone.json`。

## 放映窗口回归

在 Windows 测试环境安装 pywin32、psutil。执行 `python benchmarks/verify_overlay_windows.py` 可在独立桌面上测试字幕窗口的点击、拖动、缩放、工具栏和找回。另加 `--powerpoint` 可改用本机 64 位 Office 和自动生成的三张纯色幻灯片。脚本遇到已运行的 PowerPoint 会拒绝启动第二个实例。

独立桌面可以检查放映线程的活动窗口、键盘焦点、翻页和各图层的任务栏样式。这里没有 Explorer，系统前台句柄可能为空。还需在交互桌面全屏放映，按住和松开鼠标时分别核对前台、底边遮挡和方向键，检查设置打开后是否只有一个任务栏入口。

## 课堂评测

Windows 命令行回放会在独立桌面上绘制真实字幕窗口。首次显示时应用会把窗口移回屏幕内，单靠负坐标无法隔离回放。独立桌面创建或绑定失败时，脚本会在打开录音前退出。直接导入并调用 `main()` 的测试需要自行隔离桌面。

比较两版的连续讲话节奏时，先按下文在每个版本中用同一份 WAV、模型和显示参数各运行一次完整的 `replay_gui_incident.py --resources`。每轮使用全新的应用数据目录，串行运行。分别成对比较 `RU_ZH_TRANSLATION_DEVICE=cpu` 和 `auto`，检查实际设备。两次回放均须通过归档与显示审计。保留原始结果在本机。可在开发前按音频时间指定分界点，以下为一小时录音的示例。若要记录各阶段耗时，使用同一份新版回放脚本，分别把 `PYTHONPATH` 指到两个版本的源目录。两次都追加 `--stages --dpi 96 --width 2048 --height 185` 并保持语音识别、设备、交互桌面及字体条件一致。

```powershell
python benchmarks/classroom_pacing.py "$run/before" "$run/after" "$run/pacing.json" --split 1500 2400
```

受限 CPU 对照可在独立 PowerShell 窗口中指定四个可用的逻辑处理器。先用 `python -c "import psutil; print(psutil.Process().cpu_affinity())"` 核对编号和本机拓扑。以下例子只限制启动回放的进程树。`$wav` 是同一份 16 kHz 单声道录音，`$trial` 为本轮全新的输出目录，`$seconds` 为回放秒数。正常 CPU 组去掉亲和性限制。两组都核对日志中的实际推理设备，受限组另行抽查 GUI、工作进程和翻译服务各自的亲和性。这种限制无法模拟另一台机器的内存带宽和功耗策略。

```powershell
$env:RU_ZH_TRANSLATION_DEVICE = 'cpu'
$env:LOCALAPPDATA = "$trial-user"
python -c "import psutil,subprocess,sys; psutil.Process().cpu_affinity([12,13,14,15]); sys.exit(subprocess.call([sys.executable,*sys.argv[1:]]))" benchmarks/replay_gui_incident.py $wav "$assets/vad/silero_vad.onnx" $trial --seconds $seconds --resources --stages --dpi 96 --width 2048 --height 185
```

按语音起点把一条字幕的所有页面归入同一段，另算整场。连续讲话统计同一条内的翻页和相邻语音间隔不超过 1 秒的换句。间隔取实际页面首次绘制时间差，停顿时上一页仍在。另列全部间隔、换句间隔、每页字符数及相邻页字数变化的绝对值。阅读速度按每页字符数或等效全角字数除以实际停留秒数，段末页缺少下一次绘制时间，单独由回放器检查整场末页最低停留。按语音结束到首、末页分别计算延迟。逐条一致性检验可发现文本变化，准确率仍需独立参考。

开启分阶段记录后，`stages.jsonl` 只保存序号、时间和状态。每条记录区分语音末尾至原文确认、排队、实际推理、确认后的处理、首个可用分句和完整译文就绪。GPU 命中预译时，推理时间包含已经与讲话重叠的部分。各阶段的 P95 来自不同样本，不能直接相加。

运行 `python benchmarks/verify_stream_recovery.py output/classroom/assets`，可用内置测试句在本地验证 CPU 流式恢复。脚本先翻译完整句子作对照，再在首个分句到达时中断自己启动的翻译子进程，核对重启次数、前缀、定稿和后续请求。

用 `python benchmarks/verify_translation_links.py output/classroom/assets --device cpu` 检查接续翻译。再用 `--device auto` 重跑并核对实际设备。对同一条俄文分别单独翻译、给出正确上文、故意给出错误上文。记录下一句的变化、特定语义标记的得失和应当独立翻译的样例。标记只能发现部分错误，不能当作整句准确率。

原有完整页和整句的计时口径保留。`delivery` 另计首次有效中文、只算一次的新增字符、前缀位置变化及完整页被替换前的阅读速度。前缀必须逐字匹配第一张完整页和归档，回改、重复或侵占最低阅读时间会导致审计失败。`aligned_delivery` 在两版原文词序完全相同时，找出覆盖旧句末词的新字幕末页，沿用旧句的音频终点计时。对齐结果不对未知词语对应关系的提前显示计分。

[1.3.0 对照](classroom-core-130.md)使用[1.2.0 固定回放](caption-engine-120.md)的输入与门槛。[上轮回归记录](review-regression.md)列出了基线、故障注入和安装验证。日常回归可使用下面的 260 秒样本。

[字幕稳定性验证](reading-080.md) 说明如何重放两个版本、对比逐句上屏记录及两份 SRT。[加速配置](low-latency.md) 另列可选 Vulkan 组件、CPU 回退和早期版本的性能数据。

固定录音为 `dangrebenkin/long_audio_youtube_lectures` 的 `a25340ff06f52197571e93bed55435d57f4825ca`，回放前验证整个 parquet 的 SHA-256。数学课为 savvateev，语言学课为 zaliznyak。短句质量评测使用固定版本 FLEURS 的 24 条俄语音频和对齐中文参考。以下示例中的 `$lecture` 指向录音，`$run` 指向新的本地实验目录。回放器以真实时钟替代麦克风输入，保留 GUI、子进程、ONNX、llama.cpp、静态字幕分页和 SRT。[录音读取与校验](../benchmarks/replay_lecture.py)

```powershell
$assets = "output/classroom/assets"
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

扩大普通俄语对照时，保留上述 24 条基线，另取固定版 FLEURS 测试集里全部 343 个能配对的题目，每题只取第一次出现的录音。两组有重叠，不能相加。下载仅用于准备评测数据。对比时两版应有相同的 `manifest_sha256`，并逐条核对实际翻译设备。评测脚本逐文件校验音频哈希和声道。识别的替换、删除、插入三个计数之和等于原有编辑距离，同成本时优先对角对齐。删除数包含分词和书写差异，不能直接等同于漏听了多少知识点。

```powershell
python benchmarks/fetch_fleurs.py "$run/fleurs-all" --count 343
python benchmarks/evaluate_release.py $assets "$run/fleurs-all" $lecture "$run/expanded.json" --smart-segments
```

1.4.0 的公开录音对照使用同一份 343 条清单和 `--short-only --smart-segments`。保留原有的前 24 条用于开发。其余条目按 ID 的 UTF-8 字符串计算 SHA-256，首字节小于 50 的一起归入开发集，共 87 条。另 256 条等产品代码冻结后再评测。两版输出分别存成 `before.json` 和 `after.json`，再运行 `python benchmarks/compare_fleurs.py "$run/before.json" "$run/after.json"`。它会核对清单、参考文本、时长、设备与断句选项，并分别报告全量和两个子集的词错率、识别变化数和中文 chrF。短录音的语料分数不衡量实时延迟。

GUI 默认模拟全新配置，双行中文、无俄文行。`--layout single --show-russian` 检查单行和原文。`--no-smart-segments`、`--no-pretranslate`、`--width` 和 `--height` 用于单项对照。检查器从两份真实 SRT 和页面提交记录核对正文、时间、显示顺序、行数、停留时间与完整性。`loss_counts` 分列音频、空识别、翻译、上屏和归档。识别遗漏需用参考转写另测。逐词比较使用相同的基线词尾文件，遇到增删词或跳过上屏会中止。

比较延迟时，保持显示缩放、窗口尺寸和字号一致。新版回放记录原 WAV 的 SHA-256 和首屏实际 DPI、画布尺寸及字号。对照脚本拒绝哈希不符的 WAV，同时输出词尾文件哈希。`same_page_pattern` 只比较逐页的字幕编号、页码、页数、行数与字符数，不能代替正文核对。译文和断句都相同时，若该项为假，先检查排版差异。旧报告没有录音哈希或布局数据时，对应项为 `null`。

```powershell
python benchmarks/classroom_latency.py compare "$run/class.wav" $clock $baseline "$run/class" "$run/comparison.json" --require-targets
```

`$clock` 和 `$baseline` 分别指向[对照实验](classroom-latency-110.md)的词尾 JSONL 和旧版 GUI 回放目录。比较计算包含该词的字幕第一次出现的时间。另记最后一页上屏时间和每页实际停留，避免让分页或跳过掩盖阅读延迟。

加上 `--require-targets` 时，检查器会用未舍入的数值核对 35 个句末、456 个单词的中位数及 P95，以及译文就绪至首次显示的 P95。未达标时仍保存比较文件，并返回失败状态。每条译文还须有实际配对检查记录。比较短句质量时，两次运行要使用相同的音频、模型和实际翻译设备。CPU 和 Vulkan 的提示词不同，不宜跨设备直接比较 chrF。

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

长稳测试以 `$lecture` 替代 WAV，运行 `--seconds 5400 --resources`。实际按时钟循环播放两段公开讲座，报告包含测试进程自身的采样开销。用独立进程采样时区分 GUI 记录器、识别工作进程和翻译服务，检查结束时的队列和子进程释放。

同一回放器支持两种可复现故障。分别使用新的输出目录和用户日志目录，运行 `--seconds 55 --stall-after 25` 或 `--seconds 64 --kill-after 1`。前者在保留设备句柄时停止回调，后者关闭本次模型实例的翻译子进程。单元测试还覆盖译文排队、持久化失败、管道半帧和字幕重复生成。

若有授权的旧课堂导出，可用 `python benchmarks/replay_reading.py $ClassZip` 估算立即显示和现行分页调度的差异。仅作文字时序估算。真实显示需要运行上面的 GUI 回放。

## 中文显示层离线对照

对已经留存完整 `--stages` 记录和两份 SRT 的同一回放，可直接用 [1.4.1 显示层回放步骤](adaptive-display-141.md#本地复现) 比较两个源代码版本。它用同一组到达时刻驱动真实窗口的排版和调度，检查顺序、可见字数、停留与文件一致性。复现显示问题无需重跑模型。原始记录、逐次显示数据与课堂片段都保存在本地。

## Windows 字幕渲染验收

`--offscreen` 在工作区外检查原生 BGRA 位图，无需录屏或 FFmpeg。需要额外核对桌面合成时，在无遮挡的测试桌面省略该参数并提供 FFmpeg。每次使用新的输出目录。[历史桌面验收](rendering-062.md)

```powershell
python benchmarks/audit_render_windows.py "$run/render" --offscreen --verify
python benchmarks/audit_render_windows.py "$run/render-fast" --verify --hz 90 --scenes outline hidden reverse
python benchmarks/audit_render_windows.py "$run/render-alpha" --verify --contrast --scenes outline hidden invisible
```

## 本地离线包

构建过程使用 `packaging/windows_resources.py` 从应用图标绘制代码生成十种 Windows 图标尺寸。资源管理器显示的版本来自 `pyproject.toml`。安装器使用 Inno Setup 7 自带的英语、简体中文和俄语语言文件。

按上文准备 `output/classroom/assets`。构建含 GPU 加速的发行版时，先按[加速组件准备步骤](low-latency.md)在重新生成资源目录前放置 `output/accelerators/ggml-vulkan.dll`，否则仅打包 CPU 版本。在仓库根目录执行以下命令，`$iscc` 指向 Inno Setup 7 的 ISCC.exe。为每次发行选择新的 `--workpath`、`--distpath` 和 `--output`，避免增量打包带入旧模块。可指定独立的新目录 `--work-dir build/inno-131` 留存编译输入，核对 `application.iss` 和 `dependencies.txt`。其中包含本机路径，无需分发。第一次构建生成 Setup、五个依赖 ZIP，以及供维护者留存的 `dependencies.json`。

```powershell
python -m PyInstaller --distpath dist/current --workpath build/current packaging/offline.spec
python packaging/build_offline.py --dist dist/current/ru-zh-subtitles --assets output/classroom/assets --iscc $iscc --output output/full-package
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
python packaging/build_offline.py --dist dist/current/ru-zh-subtitles --assets output/classroom/assets --iscc $iscc --reuse-index output/unified-release-060/split/dependencies.json --output output/app-update
```

用户首次安装只需 EXE 和五个 ZIP。在原目录升级只需 EXE，安装器直接对已装文件计算 SHA-256，兼容此前使用相同依赖的单文件安装版。若本机组件不匹配，Setup 列出缺失或损坏的压缩包，并在写入应用之前校验所需 ZIP 的完整哈希。安装目录以外的个人设置、日志和字幕独立保存。

独立目录验收使用 `/VERYSILENT /SUPPRESSMSGBOXES /VALIDATION=1 /NOICONS /NORESTART /DIR=<目录>`。在安装后的程序上运行 `verify-install --audio <PCM16 WAV> --report <新 JSON>` 可核对字幕和时间戳。[模型与资产来源](unified-release.md) · [分包构建](../packaging/build_offline.py) · [安装程序](../packaging/offline.iss)
