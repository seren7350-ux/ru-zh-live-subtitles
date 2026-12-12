# 0.9.1 字幕窗口边界

字幕浮窗与伴随窗口共用同一个 Tk 主线程。浮窗负责实时阅读，伴随窗口按需创建回顾、字幕、麦克风、窗口与保存、诊断和快捷键页。显示回顾页时，只在确认译文或清空历史后刷新正文。搜索和复制使用当前会话有界内存中的句对，无需读取历史 SRT 或再次调用模型。选区与滚动状态只影响回顾页。

Tk 主线程接收事件、维护当前显示、写入本次会话的文件，并安排下一次刷新。工作进程通过管道发送不可变事件。父进程的读取线程接收完整帧，Tk 只从本地有界队列取消息。进程结束后须先排空尾部消息和统计摘要，才能开始下一次会话。[事件传输](../src/live_subtitles/gui/transport.py) · [进程管理](../src/live_subtitles/gui/process_controller.py)

翻译设备选项是持久偏好，实际设备只存在于当前会话的快照。工作进程确认设备后发送 `TranslationRuntimeEvent`。GUI 不在主线程探测硬件。清空字幕保留设备状态，停止、失败或结束会话时清除。工具栏和[诊断页](../src/live_subtitles/gui/diagnostics_page.py)共用[设备文案与状态](../src/live_subtitles/gui/runtime_view.py)。

俄文行选择最新预览或最近确认原文，中文行取最近译文。每行按自己的段号和内容维护滚动时钟，同段俄文增长不会让中文滚回起点。两行的字形、DPI、透明度和无边框命中仍由原有 Windows 图层处理。[单行绘制](../src/live_subtitles/gui/single_line.py) · [Windows 图层](../src/live_subtitles/gui/caption_layer.py)

F8、工具栏和设置页使用共同的启停入口。停止期间继续接收尾部结果。清空显示不修改本次的磁盘文件。隐藏俄文只影响显示。窗口位置、透明度、拖动和设置仍由各自的窗口控制器持有。[用户设置](application-settings.md) · [管线架构](architecture.md)
