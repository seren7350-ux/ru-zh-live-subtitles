# 俄中实时字幕 1.5.2 · Apple Silicon 本地构建

面向 M 系列 Mac，最低系统版本为 macOS 14。这个分支沿用 Windows v1.5.2 的识别、翻译、双语归档和字幕阅读逻辑。窗口使用 AppKit，界面和字幕由 Core Graphics 与 Core Text 绘制。

## 在自己的 Mac 上构建

当前分支使用临时签名，供本机构建和测试。早期下载的 DMG 在实机上未通过 Gatekeeper 评估。镜像哈希或代码完整性通过不能证明应用获得了分发许可。请从此分支的源码构建，保留系统安全设置。[Apple 关于签名和公证的说明](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)

需要 Apple Silicon Mac、Xcode 命令行工具、稳定版 Rust 和 Python 3.11 及以上。Python 仅供构建使用。在项目根目录运行以下命令。

```sh
export MACOSX_DEPLOYMENT_TARGET=14.0
cargo test --locked
cargo build --locked --release
out="$(mktemp -d)"
python3 -B packaging/macos/build_app.py --exe target/release/ru-zh-subtitles \
  --stage "$out/package" --cache "$HOME/Library/Caches/RuZhSubtitles/build" --work "$out/work"
app="$out/package/RuZhSubtitles.app"
"$app/Contents/MacOS/ru-zh-subtitles" verify-install
open -R "$app"
```

程序会下载并校验锁定的运行库和模型。已有三个模型 ZIP 时可以把它们保留原名放入上面的缓存目录。已有旧 DMG 时，可以只读挂载镜像，在上面的 `build_app.py` 命令末尾追加 `--models-from "/Volumes/RuZhSubtitles/RuZhSubtitles.app"`。此选项只读取锁定的模型和许可文件，核对大小及 SHA-256，不启动旧应用，也不复用旧可执行文件或库。

自检返回 `"ready": true` 后，可把 Finder 中选中的本机应用拖到“应用程序”。首次监听时允许麦克风访问。若先前拒绝，在[系统设置的麦克风权限](https://support.apple.com/zh-cn/guide/mac-help/mchla1b1e1fe/mac)中授权，退出后重新打开。

## 课堂使用

- 主窗口包含字幕样式、麦克风、识别与翻译、文件与诊断、快捷键。左下角可切换深浅色、主题色和中英俄界面。字幕颜色独立设置。
- 直接拖动字幕，拉动四边或四角缩放。主窗最小化后字幕继续更新，点 Dock 图标恢复。关闭主窗口或按 ⌘Q 退出。演示时请使用最小化，⌘H 是 macOS 隐藏整个应用的快捷键。
- F8 或 ⌘Return 开始和停止。⌘⇧H 切换字幕，⌘L 清屏，⌘, 打开字幕样式，⌘/ 显示快捷键，⌃Tab 切换页面。部分键盘需配合 Fn 使用 F8。
- “自动”会探测 Metal，只有确认模型层实际卸载到所选 GPU 后才显示加速状态。探测失败、内存不足或加载异常会回退 CPU。停止监听后可改成“仅 CPU”。
- 开始监听前会显示组件校验的实际字节进度、翻译和识别模型加载阶段。等到“正在监听”再开始讲话。没有有效语音时不创建空字幕文件。
- 双语字幕位于 `~/ru-zh-live-subtitles/subtitles`，俄文原稿在其 `russian` 子目录。设置和日志位于 `~/Library/Application Support/ru-zh-live-subtitles`。日志导出到下载目录，ZIP 包含字幕正文。

## Для пользователей macOS

Нужен Mac с Apple Silicon и macOS 14 или новее. Соберите приложение на своём Mac по командам выше. Сборка имеет локальную подпись без Developer ID и нотариального заверения Apple. Gatekeeper может отклонить загруженную копию. Если у вас сохранился предыдущий образ, добавьте к команде `build_app.py` параметр `--models-from "/Volumes/RuZhSubtitles/RuZhSubtitles.app"`. Скрипт сверит модели и лицензии с эталонными хешами, не запуская старое приложение.

При первом запуске разрешите доступ к микрофону. F8 или ⌘Return запускает и останавливает сеанс. ⌘⇧H показывает или скрывает субтитры, ⌘L очищает текст. Окно можно перемещать и менять его размер за края. При сворачивании главного окна перевод продолжается. Нажмите значок в Dock, чтобы вернуться к настройкам. Закрытие главного окна завершает приложение.

## 开发检查

在上面的构建终端中可以执行这些检查。

```sh
REFERENCE_PYTHON="$(command -v python3)" cargo test --locked reference::parity -- --ignored --nocapture
python3 -B packaging/macos/signing.py "$app"
python3 -B packaging/macos/signing.py --require-distribution "$app"
```

普通检查先验证代码完整性，再分别显示签名类型、Gatekeeper 返回码和公证结果。`--require-distribution` 对临时签名返回 3。检查失败或无法读取签名时返回 2。只有检查到 Developer ID Application、团队标识、强化运行时、时间戳和 Gatekeeper 的已公证结果时，分发检查才返回 0。该检查不上传任何内容。对外分发前仍需在另一台干净的 Mac 上验证浏览器下载、首次打开和麦克风授权。

若需要本机测试镜像，运行 `python3 -B packaging/macos/disk_image.py "$out/package" "$out/download"`。生成的文件名带 `-local`，仅用于本机验证。

用 `overlay-demo --language zh --show-russian --text-outline --duration 0` 启动内置演示，无需麦克风。用 `live-overlay --replay 文件.wav --translation-device cpu` 回放 16 kHz 单声道录音。两者都不会改写常规设置。

测试流程见 [macOS 工作流](../.github/workflows/macos.yml)。工作流只上传窗口测试截图，不上传临时签名的应用。CI 的语音测试使用合成俄语，无法代替教室麦克风、实际全屏投影和不同机型上的 Metal 测试。
