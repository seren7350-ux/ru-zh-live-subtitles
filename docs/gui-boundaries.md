# 0.6.0 字幕窗口边界

Tk 主线程接收事件、维护当前显示、写入本次会话的文件，并安排下一次刷新。工作进程通过管道发送不可变事件。父进程的读取线程接收完整帧，Tk 只从本地有界队列取消息。进程结束后须先排空尾部消息和统计摘要，才能开始下一次会话。[事件传输](../src/live_subtitles/gui/transport.py) · [进程管理](../src/live_subtitles/gui/process_controller.py)

俄文行选择最新预览或最近确认原文，中文行取最近译文。每行按自己的段号和内容维护滚动时钟，同段俄文增长不会让中文滚回起点。两行的字形、DPI、透明度和无边框命中仍由原有 Windows 图层处理。[单行绘制](../src/live_subtitles/gui/single_line.py) · [Windows 图层](../src/live_subtitles/gui/caption_layer.py)

F8、工具栏和设置页使用共同的启停入口。停止期间继续接收尾部结果。清空显示不修改本次的磁盘文件。隐藏俄文只影响显示。窗口位置、透明度、拖动和设置仍由各自的窗口控制器持有。[用户设置](application-settings.md) · [管线架构](architecture.md)
