# 1.3.0 运行架构

Windows x64 上，Tk 主进程负责显示和 SRT 文件。每次开始监听时，主进程通过 Windows spawn 创建一个工作进程。工作进程持有一个 Silero 会话、一套 GigaAM-v4 RNNT FP32 图和一个 Hy-MT3-1.8B Q8_0 翻译服务。服务通过带随机密钥的本机回环接口接收请求，Windows Job Object 随工作进程退出而释放子进程。程序从安装目录加载已校验的资产。[资产检查](../src/live_subtitles/installed_assets.py) · [工作进程](../src/live_subtitles/gui/process_controller.py)

## 从声音到双语字幕

工作进程先加载翻译模型，再分配识别模型常驻内存，减少两者加载时的内存峰值。独立的[设备策略](../src/live_subtitles/translation/devices.py)校验插件并探测 Vulkan 设备，依据共享内存属性、空闲显存和用户选择确定候选。[服务进程](../src/live_subtitles/translation/llama_server.py)管理 HTTP 连接、Windows 作业和启动状态。只有服务就绪，同时确认对应设备分配了模型缓冲区且有模型层加载到 GPU，才向界面报告 GPU。校验、探测或启动失败时退回 CPU。[翻译与重试](../src/live_subtitles/translation/hy_mt.py) · [实测记录](acceleration-091.md)

设置窗口中的“刷新”和开始会话前的检查都会重新枚举输入设备。PortAudio v19 在初始化时建立设备表，Tk 进程不持有采集流，可以在空闲时重新初始化。刷新时用设备名和音频接口匹配原先的选择。原编号被其他设备占用时，按旧编号启动会录错麦克风，因此工作进程在加载模型前还会核对一次。选择“系统默认”时由采集进程解析默认输入。[PortAudio 源码](https://github.com/PortAudio/portaudio/blob/v19.7.0/src/common/pa_front.c#L183-L239) · [设备枚举](../src/live_subtitles/audio/recording.py) · [选择逻辑](../src/live_subtitles/gui/microphone_selector.py)

| 阶段 | 输入与输出 | 负责模块 |
| --- | --- | --- |
| 采集 | PortAudio 回调复制 16 kHz 单声道的 512 个样本，送入有界音频队列。每块带序号和采集时刻 | [microphone.py](../src/live_subtitles/realtime/microphone.py) |
| 检测和识别 | 同一工作线程计算 Silero 概率并推进 RNNT。智能断句按首包额外的 160 个采样点和 640 毫秒编码步长调度。增量解码只发布完整词。问号后出现至少 120 毫秒空白帧时可以提前发布问句末词 | [native_cpu.py](../src/live_subtitles/asr/native_cpu.py) |
| 显示俄文 | 默认关闭。开启后在首条译文前显示识别进度，此后与当前中文页同源 | [对齐与状态](../src/live_subtitles/gui/state.py) |
| 预译中文 | GPU 空闲时，按句末、从句、停顿推测的优先顺序调度。停顿处用副本预解尾音。最多一项待译候选和两份已完成的预测。也可提前试译包含待定尾词的较长前缀。已确认文本优先，运行中的请求正常完成 | [翻译队列](../src/live_subtitles/realtime/segment_processor.py) |
| 确认原文 | 同一录音段的序号和样本起止位置贯穿管线。工作进程发送确认事件，再把文本放入正式翻译队列。智能断句下，预译和正式翻译均从本句语音起点计算与上句结束的间隔，含结转词时沿用结转起点。间隔在 8 秒以内（含）才会考虑引用上文。仅当序号、俄文、参考上文、术语配置、课程快照及后端代次均匹配时复用预译。GUI 收到确认事件后即将原文写入单独的俄文 SRT | [segment_processor.py](../src/live_subtitles/realtime/segment_processor.py) · [字幕归档](../src/live_subtitles/subtitles.py) |
| 翻译和保存 | 一个翻译线程按序处理仍在队列里的文本。Tk 收到译文即按音频时间追加双语 SRT，并把它排入中文显示队列。翻页不重复写文件 | [翻译器](../src/live_subtitles/translation/hy_mt.py) · [事件消费](../src/live_subtitles/gui/app.py) |
| 中文上屏 | 每次界面轮询最多前进一页或一条。按页计算阅读时间，最短 1.5 秒。当前页读完再翻页，最后一条一直保留 | [阅读队列](../src/live_subtitles/gui/reading.py) · [静态分页](../src/live_subtitles/gui/pagination.py) |

俄文预览、原文确认、翻译完成都是不可变事件。中文预译留在工作进程内，只有完整定稿能改变中文行。只有确认后的内容进入归档。每种 SRT 单独维护已保存的最大序号，并使用连续的本文件条号。清空屏幕保留文件和去重位置。每次开始创建一对同名文件，俄文文件位于双语文件旁的 `russian/` 子目录。任一文件写入失败，另一份继续工作，并在界面显示错误。[事件协议](../src/live_subtitles/gui/events.py) · [状态转换](../src/live_subtitles/gui/session_view.py)

## Windows 显示

中文一至两行，俄文可选一行。Tk 按可用像素、字体和描边测量内容并缓存分页结果。短句在中文区域内垂直居中。重新排版用当前页首字符定位，保护 SQL 短语、英文标识符、版本和单位。新的未确认语音不会重置中文阅读时间。[窗口职责](gui-boundaries.md)

Windows 文字窗口持有一张预乘 BGRA 后台位图。每行缓存当前可见宽度及最多一个额外视口的字形像素。动画移动源矩形，只有文字、样式或所需像素范围变化才重新栅格化。每次提交的数据同时包含当前各行文字和对应的偏移。窗口映射、置顶和命中表面的同步由现有窗口生命周期处理。[布局和动画](../src/live_subtitles/gui/single_line.py) · [位图合成](../src/live_subtitles/gui/caption_bitmap.py) · [逐帧验证](rendering-062.md)

## 断句、上下文与过载

[俄语规则](../src/live_subtitles/realtime/semantic.py)在已发布的完整词上查找问句、句末和分句。约 5 秒后开始主动寻找合适的切点，约 8 秒后扩大候选范围。保护否定、条件结构、数字范围、介词、SQL 片段和多词术语。利用词组的有效前缀判断输入是否仍可能续接。只移走已经提交的词，保留识别器缓存和原始时间轴。问号提前提交后，识别器按已发布的 token 位置继续处理。随后到达的引号、括号和词尾会随增量输出，已提交的字幕保持原样。声学回切保护区内的词等待归属确定后再发布。强制切分时可将未完成的短词组和原时间段保留到下一次提交。关闭智能断句可恢复原分句规则。[分段器](../src/live_subtitles/realtime/native_segments.py)

Silero 的启停迟滞和尾部刷新沿用 Whisper-Streaming 的 VADIterator。对连续发言，保留 0.5.1 验证过的 15 秒时长上限和近 64 块置信度谷点搜索。回切处按词中点划归左段，右侧音频在下一段解码。预览使用 WhisperLiveKit 最后一个带句末标点词的边界。最终字幕保留整段文字，包括老师真实说出的重复词。[上游代码对照](classroom-upstream.md) · [许可记录](../THIRD_PARTY_NOTICES.md)

切点必须落在本段语音开始之后，并保证前半段达到最短分段时长。若低谷不满足条件，就切到当前音频块末尾。持续发音跨过切点时，保留不足最短时长的尾音。切点落在停顿中时，暂存余下的静音作为下一段的识别上下文。只有静音时不单独送出，停顿后新出现的短声仍按最短时长过滤。[分段器](../src/live_subtitles/realtime/upstream_segments.py) · [边界测试](../tests/test_vad_segmenter.py)

[术语表](../resources/terminology.json)由工作进程加载。带词头标记的词组只展开支持的名词格和形容词一致变体。词树匹配先检验邻近词和排除词，再按匹配长度、优先级及位置消除冲突。用户词条在同等长度下优先。对大小写、ё 和连字符的归一化仅用于匹配。只有白名单中的读音或缩写能替换译前副本，路径、标识符和原始 SRT 分开保护。提示最多包含 6 个当前命中项，合计预算为 240 个字符单位。[术语实现](../src/live_subtitles/translation/terminology.py) · [词形展开](../src/live_subtitles/translation/inflection.py)

智能断句可以让符合条件的短问句、部分因果连接和技术指代参考相邻原文。涉及已知术语的短指代用 Hy-MT3 的背景分隔模板，避免把上句也当作翻译对象。跨序号、长停顿、失败和推测性文本不会成为新上下文。可选的 `LessonContext` 只向有条件的词义匹配提供有限的课程、章节、幻灯片和关键词证据。程序不读取 PowerPoint，也不把整页课件传给模型。[对照实验](../benchmarks/evaluate_computing.py)

翻译默认最多等待 8 段。队满时，仅移除尚未开始翻译的最旧一段，保留当前在译段，通知界面并累计跳过数。一个条件变量保护检查、移除、加入和唤醒。停止时先刷新识别尾段，再排空剩余翻译。音频队列溢出按采集故障报告。GUI 的进程管道预留可靠事件容量，待处理事件达到容量一半时可以跳过俄文预览。读取管道的线程与 Tk 分离。[管道和容量管理](../src/live_subtitles/gui/transport.py)

中文显示队列在最早待显示译文已等 0.65 秒和 1.5 秒时分别缩短额外阅读时间。积压达到 24 条，或至少 12 条且最早一条已等待 25 秒时，新译文入队前才逐条移除最旧的未上屏内容。保护已经开始显示的页面。停止监听后排完队列。[显示队列](../src/live_subtitles/gui/reading.py)

## 故障与资源

分段器和语音检测线程就绪后才打开麦克风。音频一旦溢出就停止接收新块，避免把缺口两侧的语音拼接在同一时间轴。连续 10 秒没有采集回调会结束本次监听。定时会话到期时若没有收到任何音频块，也会报错。持续收到静音块和用户主动取消都属于正常情况。[采集生命周期](../src/live_subtitles/realtime/live_vad.py)

翻译线程在队列空闲时每秒检查一次子进程。空闲退出后标识变为中断，下次请求再启动。确认句在 GPU 上遇到通信故障时改用 CPU 重试一次。若 CPU 服务在翻译途中断开连接，也会重启后重试当前句。GPU 预译超过 5 秒但服务进程仍在运行时，丢弃本次候选，记录一条不含字幕内容的警告，下一句仍可使用 GPU。连接中断仍按通信故障处理。CPU 超时和预译失败不立即重试。单句 HTTP 4xx 不引发整场回退。字符或短片段异常循环时至多重试一次。原文已先独立发送。

主窗口和工作进程分别用 [Windows 作业对象](../src/live_subtitles/windows_job.py)管理各自的子进程。创建工作进程时，事件管道句柄直接复制到子进程，防止进程在读入启动参数前退出时，父进程仍握有额外的写端。正常停止、取消和关窗共用[退出策略](../src/live_subtitles/gui/shutdown.py)。先留 35 秒处理剩余工作，超时后终止进程，若 3 秒后仍在运行则强制结束。主线程继续接收尾部事件，确认进程退出并排空管道后才能复用窗口。

进程退出摘要只传计数、时延和模型加载指标。界面不保留可搜索的会话正文。清屏保留归档，迟到的已清屏译文只写入文件。分别记录采集丢块、空识别、跳过或失败或放弃的翻译、自动与手动跳过的显示、未完整显示、配对异常和两个文件的写入计数。空识别数无法衡量词级遗漏，需另用参考转写计算词错率。[验收方法](development.md)
