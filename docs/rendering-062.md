# 0.6.2 字幕滚动闪烁复现与修复

在 Windows 桌面上给真实字幕窗口每秒输入 20 次俄文预览，同时让一条中文长句滚动。0.6.1 的半透明描边场景录到了 31 次肉眼可见的位置回跳。录像的第 105、106、107 帧（从零计数）分别显示滚动中的中文、同句的开头、继续滚动的中文。该场景中没有整行空白帧。

## 哪个调用提交了错误画面

0.6.1 收到新词后，`render_lines` 进入全局 `_layout`，取消动画回调，并把两个 Tk 文本项放回测量原点。`_present` 更新 Windows 文字层。任一绘制规格变化时，`CaptionLayer.render` 都会把所有行的偏移设为零，立即提交整窗。随后 `_tick` 按正确的原始时钟重新计算偏移，再提交一次。回调返回时位置已经恢复，因此只检查最终坐标的测试可以通过。屏幕是否采到中间帧取决于桌面合成时刻。

另外，隐藏俄文后其文本和编号仍进入显示签名。旧版因此反复测量、取消定时器并执行动画。在一次 90 个隐藏预览的对照里，51 个预览回调发生了 Windows 位图提交。两行根据当时非空的文本共同垂直居中，也会使一行的出现或消失改变另一行的位置。

0.6.2 将每行的文字、布局和滚动位置一起交给文字层。行高按启用的语言预留，清空或确认其中一行时，另一行保持原位。显示层复用后台 DIB，按行保留已画好的字形和描边。普通文字更新沿用已经预约的动画回调。文字全透明时隐藏文字层，独立的命中表面继续负责鼠标操作。窗口恢复和切换无边框仍走原有的窗口生命周期。[实现](../src/live_subtitles/gui/single_line.py) · [透明文字层](../src/live_subtitles/gui/caption_layer.py)

## 参考过的上游实现

- libass 的 `render_glyph` 通过源像素地址、行跨度和目标坐标裁剪位图。`ass_image_compare` 区分位置改变与图像内容改变。本版将裁剪方法适配为预乘 BGRA 行缓存，并附带 ISC 许可。[裁剪源码](https://github.com/libass/libass/blob/e46aedea0a0d17da4c4ef49d84b94a7994664ab5/libass/ass_render.c#L398-L470) · [变化检测](https://github.com/libass/libass/blob/e46aedea0a0d17da4c4ef49d84b94a7994664ab5/libass/ass_render.c#L3070-L3127) · [许可](../src/live_subtitles/vendor/libass-LICENSE.txt)
- OBS 的 Windows 文字源在文字设置或文件内容变化时调用 `RenderText`，渲染视频帧时使用已生成的纹理。这里同样将字形生成与滚动分开，继续使用现有 CPU 绘制路径。[OBS GDI+ 文字源](https://github.com/obsproject/obs-studio/blob/31.0.0/plugins/obs-text/gdiplus/obs-text.cpp#L519-L590) · [视频帧绘制](https://github.com/obsproject/obs-studio/blob/31.0.0/plugins/obs-text/gdiplus/obs-text.cpp#L785-L826)
- Tk Canvas 在后台 pixmap 完成绘制后复制更新区域。Qt 的 QWidgetRepaintManager 先处理失效区域，再刷新后台存储。本项目复用 Tk 已有的文本测量和定时回调。Win32 的 UpdateLayeredWindow 每次提交整窗，因此提交前必须同时确定文字和位置。[Tk Canvas](https://github.com/tcltk/tk/blob/core-8-6-15/generic/tkCanvas.c#L2400-L2505) · [Qt 后台绘制](https://github.com/qt/qtbase/blob/v6.8.0/src/widgets/kernel/qwidgetrepaintmanager.cpp#L799-L880) · [Windows API](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-updatelayeredwindow)

## 实测

两版在同一台 Windows x64 机器、2560 × 1440 桌面、约 96 DPI 下使用相同输入和设置。每个场景运行约 5 秒。对每次成功的 UpdateLayeredWindow 提交直接读取源 DC 中的整张 DIB，在录制后逐像素对照独立重画的 GDI+ 结果。桌面另用 FFmpeg 以标称 60 fps 录制窗口内的固定区域，解码所有帧，按滚动行的像素位置检查同一几何下的逆向移动，并对整个录制区域逐像素核对合成颜色。该短用例期间滚动的长句不会发生正常循环或换句。[验收程序](../benchmarks/audit_render_windows.py)

| 场景 | 0.6.1 提交回跳 | 0.6.1 录屏回跳 | 0.6.2 提交回跳 | 0.6.2 录屏回跳 |
| --- | ---: | ---: | ---: | ---: |
| 不透明，俄文更新、中文滚动 | 77 | 15 | 0 | 0 |
| 背景 45%、文字 60%、带描边 | 76 | 31 | 0 | 0 |
| 完全透明背景、隐藏俄文 | 0 | 0 | 0 | 0 |
| 滚动中先扩大再缩小窗口宽高 | 76 | 26 | 0 | 0 |
| 中文更新、俄文滚动 | 76 | 18 | 0 | 0 |

新版六个场景（含文字透明度为零）共记录 889 次提交，全部通过整图像素校验。1,970 个录屏帧均与期望画面匹配，RGB 通道最大误差为 1/255。其中 328 帧是全透明文字的预期背景。隐藏俄文期间，90 次预览更新触发了 0 次提交。半透明描边场景中，每逢文字更新或动画就重画中文的 200 次 GDI+ 栅格化降至 2 次。该计数从首次显示完成后开始。

另以每秒 90 次输入测试两个滚动方向和俄文隐藏。每个场景收到 405 次更新，三段录像共 924 帧，全部通过逐帧核对。再将底层窗口换为蓝灰色，验证背景半透明、背景全透明、文字全透明时对底色的实际合成。测试覆盖本机显示环境，其他缩放比例和显卡驱动的桌面合成仍取决于现场环境。[两版数据、压力测试和安装验证](../benchmarks/unified-results/render-062.json)

按老师设置，另将原课堂导出的 1,101 条译文重放到两版原生窗口，完整展示次序和两份 SRT 的文本、编号、音频时间均通过校验。本机两版各有 92 句超宽，就绪至上屏的 P95 均为 5.786 秒，峰值排队均为 5 条。全课使用虚拟时钟，另外按原速播放一对相隔 0.782 秒完成的字幕，第二句在第一句仍显示时已归档。

## 离线升级

在隔离目录先装 0.6.1，再从只有 Setup 的目录原地升级。五个组件的 1,111 个依赖文件全部保留原修改时间，安装目录的 1,127 个文件逐一通过 SHA-256 校验。升级后的程序通过离线资产自检，实际启动字幕窗口并保存了两份各四句的演示 SRT。安装程序的字节数和 SHA-256 见上方验证数据。
