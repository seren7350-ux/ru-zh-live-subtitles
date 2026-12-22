# 1.3.1 字幕窗口边界

字幕浮窗与设置窗口共用 Tk 主线程。五个设置页分别负责字幕、麦克风、窗口与保存、诊断、快捷键。工具栏优先留出启停和设置按钮。宽度不足时俄文开关和置顶入口移入“更多”。双击空白处切换工具栏，右击可唤回设置。

仅主窗在任务栏保留入口。设置使用工具窗，绘制层和透明背景下的交互层归主窗所有。普通点击、拖动、缩放及双击切换工具栏均保留原前台窗口。显式打开设置允许输入，最小化或隐藏工具栏后仍可通过任务栏或再次启动找回。字幕快捷键仍限应用窗口内使用。[鼠标消息](../src/live_subtitles/gui/windows_pointer.py) · [窗口协调](../src/live_subtitles/gui/window_coordinator.py)

Tk 主线程接收事件、维护当前显示、写入本次会话的文件，并安排下一次刷新。工作进程通过管道发送不可变事件。父进程的读取线程接收完整帧，Tk 只从本地有界队列取消息。进程结束后须先排空尾部消息和统计摘要，才能开始下一次会话。[事件传输](../src/live_subtitles/gui/transport.py) · [进程管理](../src/live_subtitles/gui/process_controller.py)

翻译设备选项是持久偏好，实际设备只存在于当前会话的快照。工作进程确认设备后发送 `TranslationRuntimeEvent`。GUI 不在主线程探测硬件。清空字幕保留设备状态，停止、失败或结束会话时清除。工具栏和[诊断页](../src/live_subtitles/gui/diagnostics_page.py)共用[设备文案与状态](../src/live_subtitles/gui/runtime_view.py)。

屏幕只保存当前页、有限的待显示队列和首条译文前的俄文预览。开启俄文时显示一行，与中文从同一条已确认记录中取值。只有俄文过宽时会横移。中文按实测像素排成一行或两行，超长内容按页显示。字号或宽度改变时，以旧页首字符为锚点定位。切页不触发翻译或保存。[像素分页](../src/live_subtitles/gui/pagination.py) · [可选中文分词](../src/live_subtitles/gui/word_breaks.py) · [行绘制](../src/live_subtitles/gui/single_line.py) · [Windows 图层](../src/live_subtitles/gui/caption_layer.py)

F8、工具栏和设置页使用共同的启停入口。停止期间继续接收尾部结果。清空显示不修改本次的磁盘文件。清屏时记住已确认的序号，防止晚到的译文重新上屏。窗口位置、透明度、拖动和设置仍由各自的窗口控制器持有。[用户设置](application-settings.md) · [管线架构](architecture.md)
