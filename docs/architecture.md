# 1.1.0 运行架构

Windows x64 上，Tk 主进程负责显示和 SRT 文件。每次开始监听时，主进程通过 Windows spawn 创建一个工作进程。工作进程持有一个 Silero 会话、一套 GigaAM-v4 RNNT FP32 图和一个 Hy-MT3-1.8B Q8_0 翻译服务。服务通过带随机密钥的本机回环接口接收请求，Windows Job Object 随工作进程退出而释放子进程。程序从安装目录加载已校验的资产。[资产检查](../src/live_subtitles/installed_assets.py) · [工作进程](../src/live_subtitles/gui/process_controller.py)

## 一句话如何成为两行字幕

工作进程先加载翻译模型，再分配识别模型常驻内存，减少两者加载时的内存峰值。独立的[设备策略](../src/live_subtitles/translation/devices.py)校验插件并探测 Vulkan 设备，依据共享内存属性、空闲显存和用户选择确定候选。[服务进程](../src/live_subtitles/translation/llama_server.py)管理 HTTP 连接、Windows 作业和启动状态。只有服务就绪，同时确认对应设备分配了模型缓冲区且有模型层加载到 GPU，才向界面报告 GPU。校验、探测或启动失败时退回 CPU。[翻译与重试](../src/live_subtitles/translation/hy_mt.py) · [实测记录](acceleration-091.md)

设置窗口中的“刷新”和开始会话前的检查都会重新枚举输入设备。PortAudio v19 在初始化时建立设备表，Tk 进程不持有采集流，可以在空闲时重新初始化。刷新时用设备名和音频接口匹配原先的选择；原编号被其他设备占用时，按旧编号启动会录错麦克风，因此工作进程在加载模型前还会核对一次。选择“系统默认”时由采集进程解析默认输入。[PortAudio 源码](https://github.com/PortAudio/portaudio/blob/v19.7.0/src/common/pa_front.c#L183-L239) · [设备枚举](../src/live_subtitles/audio/recording.py) · [选择逻辑](../src/live_subtitles/gui/microphone_selector.py)

| 阶段 | 输入与输出 | 负责模块 |
| --- | --- | --- |
| 采集 | PortAudio 回调复制 16 kHz 单声道的 512 个样本，送入有界音频队列。每块带序号和采集时刻 | [microphone.py](../src/live_subtitles/realtime/microphone.py) |
| 检测和识别 | 同一工作线程计算 Silero 概率并推进 RNNT。达到 10,240 个样本时提交一次增量解码。可读文本来自解码器发布的完整词 | [native_segments.py](../src/live_subtitles/realtime/native_segments.py) |
| 显示俄文 | 连续预览只替换俄文行。遇到句末标点时，完整显示刚结束的句子，直到下一句出现。提前确认时，确认事件同时携带剩余预览。停顿、时长上限或正常停止确认剩余原文 | [断句实现](../src/live_subtitles/vendor/whisperlivekit_sentences.py) |
| 预译中文 | GPU 模式下，检测到停顿并多收到一个 32 毫秒音频块后，用识别状态副本试解句尾。每次停顿只试一次。原文有句末标点才预译。翻译线程优先取已确认的语句，只留一项待译候选和一份完整缓存 | [句尾解码](../src/live_subtitles/asr/native_cpu.py) · [翻译队列](../src/live_subtitles/realtime/segment_processor.py) |
| 确认原文 | 同一录音段的序号和样本起止位置贯穿管线。工作进程发送确认事件，再把文本放入正式翻译队列。仅当序号和俄文均匹配时复用预译。GUI 收到确认事件后即将原文写入单独的俄文 SRT | [segment_processor.py](../src/live_subtitles/realtime/segment_processor.py) · [字幕归档](../src/live_subtitles/subtitles.py) |
| 翻译和保存 | 一个翻译线程按序处理仍在队列里的文本。Tk 收到译文即按音频时间追加双语 SRT，并把它排入中文显示队列。屏幕上的俄文可以已经进入下一句 | [翻译器](../src/live_subtitles/translation/hy_mt.py) · [事件消费](../src/live_subtitles/gui/app.py) |
| 中文上屏 | 每次界面轮询最多显示一条已完成译文。用单调时钟从绘制完成开始计时，结合当前句长度和最早等待译文的年龄决定切换时间。普通显示按每秒 6 个全角字符估算。每条至少停留 1.5 秒。下一条已等待 1.25 秒时最多按每秒 10 个字符追赶。超宽中文只向前滚动，句尾到达后至少保留 450 毫秒。没有待显示译文时，通常在读完 3 秒后清屏。下一段已经开始识别或等待翻译时，清屏宽限延长到最多 15 秒。停止监听或报错后恢复原规则 | [阅读队列](../src/live_subtitles/gui/reading.py) · [单行绘制](../src/live_subtitles/gui/single_line.py) |

俄文预览、原文确认、翻译完成都是不可变事件。中文预译留在工作进程内，只有完整定稿能改变中文行。只有确认后的内容进入归档。每种 SRT 单独维护已保存的最大序号，并使用连续的本文件条号。清空屏幕保留文件和去重位置。每次开始创建一对同名文件，俄文文件位于双语文件旁的 `russian/` 子目录。任一文件写入失败，另一份继续工作，并在界面显示错误。[事件协议](../src/live_subtitles/gui/events.py) · [状态转换](../src/live_subtitles/gui/session_view.py)

## Windows 显示

启用的语言各保留一行空间。窗口尺寸、字体、描边或俄文可见性变化时，Tk 重新确定两行位置。普通文字更新只测量本行，保留另一行的滚动位置和已经预约的动画回调。关闭俄文时，俄文预览不进入显示内容的变更判断。识别状态和错误的变化单独刷新控件。

Windows 文字窗口持有一张预乘 BGRA 后台位图。每行缓存当前可见宽度及最多一个额外视口的字形像素。动画移动源矩形，只有文字、样式或所需像素范围变化才重新栅格化。每次提交的数据同时包含两行文字和对应的偏移。窗口映射、置顶和命中表面的同步由现有窗口生命周期处理。[单行布局和动画](../src/live_subtitles/gui/single_line.py) · [位图合成](../src/live_subtitles/gui/caption_bitmap.py) · [逐帧验证](rendering-062.md)

## 断句、上下文与过载

识别和翻译各自维护边界。连续讲话中，识别器发布完整词后，若下一句已经有稳定词，前一句至少有三个词且长达 1.6 秒，就可以先翻译。句号还需要检查缩写和后续大写。长句达到 5 秒和六个词后，才考虑冒号或少数有明确连接词的逗号，遇到 если 保留条件关系。只移走已经交给翻译的词，识别器、音频和词时间轴继续使用原来的起点。禁止提前提交落在强制回切保护区内的词。[真实课堂对照](classroom-latency-110.md)

Silero 的启停迟滞和尾部刷新沿用 Whisper-Streaming 的 VADIterator。对连续发言，保留 0.5.1 验证过的 15 秒时长上限和近 64 块置信度谷点搜索。回切处按词中点划归左段，右侧音频在下一段解码。预览使用 WhisperLiveKit 最后一个带句末标点词的边界。最终字幕保留整段文字，包括老师真实说出的重复词。[上游代码对照](classroom-upstream.md) · [许可记录](../THIRD_PARTY_NOTICES.md)

切点必须落在本段语音开始之后，并保证前半段达到最短分段时长。若低谷不满足条件，就切到当前音频块末尾。持续发音跨过切点时，保留不足最短时长的尾音。切点落在停顿中时，暂存余下的静音作为下一段的识别上下文。只有静音时不单独送出，停顿后新出现的短声仍按最短时长过滤。[分段器](../src/live_subtitles/realtime/upstream_segments.py) · [边界测试](../tests/test_vad_segmenter.py)

每次翻译都可以使用本句命中的术语表条目。运行时的上下文以当前确认段为单位。上下文对照实验单独比较上一句原文、上一组已完成的俄中译对和单句输入。评测工具保存逐条译文、时间和参考译文。[对照程序](../benchmarks/translation_context.py)

翻译默认最多等待 8 段。队满时，仅移除尚未开始翻译的最旧一段，保留当前在译段，通知界面并累计跳过数。一个条件变量保护检查、移除、加入和唤醒。停止时先刷新识别尾段，再排空剩余翻译。音频队列溢出按采集故障报告。GUI 的进程管道预留可靠事件容量，待处理事件达到容量一半时可以跳过俄文预览。读取管道的线程与 Tk 分离。[管道和容量管理](../src/live_subtitles/gui/transport.py)

## 故障与资源

分段器和语音检测线程就绪后才打开麦克风。音频一旦溢出就停止接收新块，避免把缺口两侧的语音拼接在同一时间轴。连续 10 秒没有采集回调会结束本次监听。定时会话到期时若没有收到任何音频块，也会报错。持续收到静音块和用户主动取消都属于正常情况。[采集生命周期](../src/live_subtitles/realtime/live_vad.py)

翻译线程在队列空闲时每秒检查一次子进程。空闲退出后标识变为中断，下次请求再启动。确认句在 GPU 上遇到通信故障时改用 CPU 重试一次。若 CPU 服务在翻译途中断开连接，也会重启后重试当前句。CPU 超时和预译失败不立即重试。单句 HTTP 4xx 不引发整场回退。字符或短片段异常循环时至多重试一次。原文已先独立发送。

主窗口和工作进程分别用 [Windows 作业对象](../src/live_subtitles/windows_job.py)管理各自的子进程。创建工作进程时，事件管道句柄直接复制到子进程，防止进程在读入启动参数前退出时，父进程仍握有额外的写端。正常停止、取消和关窗共用[退出策略](../src/live_subtitles/gui/shutdown.py)。先留 35 秒处理剩余工作，超时后终止进程，若 3 秒后仍在运行则强制结束。主线程继续接收尾部事件，确认进程退出并排空管道后才能复用窗口。

进程退出摘要只传计数、时延和模型加载指标。GUI 的近期历史有长度上限，尚未显示的译文按序单独保留，显示后从等待队列移除。两种语言独立计时。停止监听后窗口继续排空显示队列；主动清屏、新开会话或关闭窗口会结束此前的显示，已经归档的字幕仍可读取。若译文长期以高于可读速度的速率到达，等待时间和队列长度会增长。诊断中的 displayed_subtitles 和 render_latencies 在实际提交绘制后计入。[验收方法](development.md) · [阅读时间评测](classroom-reading-061.md)
