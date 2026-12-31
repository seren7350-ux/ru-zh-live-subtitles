# 俄中实时字幕 1.5.2 · Apple Silicon 试用版

面向 M 系列 Mac，最低系统版本为 macOS 14。这个分支沿用 Windows v1.5.2 的识别、翻译、双语归档和字幕阅读逻辑。窗口使用 AppKit，界面和字幕由 Core Graphics 与 Core Text 绘制。

## 安装

1. 从 [macOS 构建记录](https://github.com/seren7350-ux/ru-zh-live-subtitles/actions/workflows/macos.yml?query=branch%3Acodex%2Fmacos-152) 选择带 `[mac-trial]` 的成功构建。登录 GitHub 后，在 Artifacts 下载 `RuZhSubtitles-macOS-Apple-Silicon` 并解压。已拿到 DMG 和校验文件可跳过这一步。
2. 在两个文件所在目录的终端中运行 `shasum -a 256 -c SHA256SUMS.txt`。确认通过后挂载 DMG，将 RuZhSubtitles 拖入“应用程序”并从那里打开。模型随应用提供，无需另装 Python、Homebrew 或 Windows 组件。
3. 这是本地签名的测试构建，未使用 Developer ID 签名，未经 Apple 公证。若 macOS 无法验证开发者，请先确认来源和校验值，再参阅 [Apple 的应用打开说明](https://support.apple.com/zh-cn/102445)。若系统提示应用已损坏或包含恶意软件，请停止运行。
4. 首次监听时允许麦克风访问。若先前拒绝，在[系统设置的麦克风权限](https://support.apple.com/zh-cn/guide/mac-help/mchla1b1e1fe/mac)中授权，退出后重新打开。

## 课堂使用

- 主窗口包含字幕样式、麦克风、识别与翻译、文件与诊断、快捷键。左下角可切换深浅色、主题色和中英俄界面。字幕颜色独立设置。
- 直接拖动字幕，拉动四边或四角缩放。主窗最小化后字幕继续更新，点 Dock 图标恢复。关闭主窗口或按 ⌘Q 退出。演示时请使用最小化，⌘H 是 macOS 隐藏整个应用的快捷键。
- F8 或 ⌘Return 开始和停止。⌘⇧H 切换字幕，⌘L 清屏，⌘, 打开字幕样式，⌘/ 显示快捷键，⌃Tab 切换页面。部分键盘需配合 Fn 使用 F8。
- “自动”会探测 Metal，只有确认模型层实际卸载到所选 GPU 后才显示加速状态。探测失败、内存不足或加载异常会回退 CPU。停止监听后可改成“仅 CPU”。
- 双语字幕位于 `~/ru-zh-live-subtitles/subtitles`，俄文原稿在其 `russian` 子目录。设置和日志位于 `~/Library/Application Support/ru-zh-live-subtitles`。日志导出到下载目录，ZIP 包含字幕正文。

## Для пользователей macOS

Нужен Mac с Apple Silicon и macOS 14 или новее. Распакуйте загруженный архив, проверьте `shasum -a 256 -c SHA256SUMS.txt`, откройте DMG и перетащите приложение в «Программы». В комплект входят все модели. Тестовая сборка имеет локальную подпись без Developer ID и нотариального заверения Apple.

При первом запуске разрешите доступ к микрофону. F8 или ⌘Return запускает и останавливает сеанс. ⌘⇧H показывает или скрывает субтитры, ⌘L очищает текст. Окно можно перемещать и менять его размер за края. При сворачивании главного окна перевод продолжается. Нажмите значок в Dock, чтобы вернуться к настройкам. Закрытие главного окна завершает приложение.

## 从源码构建

在 Apple Silicon Mac 上安装 Xcode 命令行工具、Rust stable 和 Python 3.11 及以上。Python 仅用于构建。首次构建会联网下载锁定的运行库和模型。已有的三个模型 ZIP 可直接放入缓存目录，无需解压。所有输入都会校验 SHA-256。

```sh
export MACOSX_DEPLOYMENT_TARGET=14.0
cargo test --locked
cargo build --locked --release
out="$(mktemp -d)"
python3 -B packaging/macos/build_app.py --exe target/release/ru-zh-subtitles \
  --stage "$out/package" --cache "$HOME/Library/Caches/RuZhSubtitles/build" --work "$out/work"
"$out/package/RuZhSubtitles.app/Contents/MacOS/ru-zh-subtitles" verify-install
python3 -B packaging/macos/disk_image.py "$out/package" "$out/download"
```

用 `overlay-demo --language zh --show-russian --text-outline --duration 0` 启动内置演示，无需麦克风。用 `live-overlay --replay 文件.wav --translation-device cpu` 回放 16 kHz 单声道录音。两者都不会改写常规设置。

测试流程见 [macOS 工作流](../.github/workflows/macos.yml)。临时构建产物会到期。CI 的语音测试使用合成俄语，无法代替教室麦克风、实际全屏投影和不同机型上的 Metal 测试。
