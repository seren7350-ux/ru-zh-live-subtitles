# Субтитры с русского на китайский | 俄中实时字幕

[中文](#中文) · [Русский](#русский) · [开发与验证](#开发与验证)

## 中文

Windows 10/11 x64 离线课堂字幕。将俄语语音实时翻译为中文，置顶显示在 PowerPoint 等窗口上方。1.5.0 提供独立的 Python 和 Rust 两种实现，均使用 DirectWrite 和 Direct2D，并共用同一套离线模型。

[Python 版 1.5.0](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v1.5.0/RuZhSubtitles-1.5.0-Python-Setup-x64.exe) · [Python 版 SHA-256](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v1.5.0/SHA256SUMS-Python.txt) · [Python 运行库 ZIP](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-python-cpu-4c9cdd3b8e4f1d65.zip)

[Rust 版 1.5.0](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v1.5.0/RuZhSubtitles-1.5.0-Setup-x64.exe) · [SHA-256 校验值](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v1.5.0/SHA256SUMS.txt) · [安装与修复](docs/model-assets-setup.md)

**升级或切换**　两个版本使用同一安装目录，安装一个会替换另一个。退出旧版，运行安装程序并选择原目录。安装程序会校验并复用已有组件。若提示缺少文件，将列出的 ZIP 放到安装程序旁即可。

**首次安装**　任选一个安装程序。Python 版需另取上方的 Python 运行库 ZIP，无需自行安装 Python。两个版本都要下载 [v0.6.0 中的四个依赖包](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/tag/v0.6.0)。请按下面的文件名选择 `deps-*.zip`，保留原名，与安装程序放在同一目录，无需解压。安装程序未签名，运行前请核对校验值。

- [`deps-gigaam-v4-fp32-36dff74da3dc02cd.zip`](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-gigaam-v4-fp32-36dff74da3dc02cd.zip)
- [`deps-hy-mt3-q8_0-d2140d6c54ff8aa9.zip`](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-hy-mt3-q8_0-d2140d6c54ff8aa9.zip)
- [`deps-silero-vad-0278f271d1644d40.zip`](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-silero-vad-0278f271d1644d40.zip)
- [`deps-llama-cpu-16459663fbcc88d1.zip`](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-llama-cpu-16459663fbcc88d1.zip)

### 课堂使用

1. 从开始菜单打开 **Russian–Chinese Live Subtitles**。默认自动监听。使用 **F8** 开始、取消准备或停止。主窗口最小化后，字幕和翻译继续工作。点击任务栏图标或再次启动程序可恢复主窗口。关闭主窗口会退出整个程序。
2. 按住字幕拖动，拉动四边或四角调整大小。主窗口「字幕样式」可调整双语、字号、颜色、描边、透明度、单双行与自动高度。「恢复默认」同时恢复窗口大小和位置。
3. **Ctrl+H** 显示或隐藏字幕窗口，**Ctrl+L** 清除文字并保留窗口，**Ctrl+/** 查看快捷键，**Ctrl+Q** 退出。快捷键只在主窗口获得焦点时生效。背景完全透明且没有文字时，显示「等待语音输入…」。停止监听后保留最后一条字幕。
4. 停止监听后，可在「麦克风」更换设备，在「识别与翻译」切换翻译设备。智能断句和预译设置在下次启动监听时生效。
5. 在「文件与诊断」打开字幕目录。确认的俄文保存在 `russian/` 子目录，双语 SRT 保存在上一级。清屏不删除文件。「导出今日日志」会将日志和字幕按录音分组保存到下载目录。ZIP 含字幕正文，请仅分享给可信任的收件人。

Silero VAD 和 GigaAM-v4 RNNT FP32 在 CPU 上运行。llama.cpp 使用 Hy-MT3-1.8B Q8_0，自动模式优先选择可用显存至少 3 GiB 的 Vulkan 独显，无法确认加速时回退 CPU。数字、专名和代码仍可能识别错误。极端积压或存储故障可能导致显示和归档不一致。

## Русский

Автономные субтитры для Windows 10/11 x64 переводят русскую речь на китайский язык поверх слайдов PowerPoint. Доступны две реализации версии 1.5.0 на Python и Rust. Обе используют DirectWrite, Direct2D и одни и те же локальные модели.

[Версия Python 1.5.0](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v1.5.0/RuZhSubtitles-1.5.0-Python-Setup-x64.exe) · [SHA-256 для Python](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v1.5.0/SHA256SUMS-Python.txt) · [Среда Python (ZIP)](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-python-cpu-4c9cdd3b8e4f1d65.zip)

[Версия Rust 1.5.0](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v1.5.0/RuZhSubtitles-1.5.0-Setup-x64.exe) · [Контрольные суммы SHA-256](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v1.5.0/SHA256SUMS.txt) · [Установка и восстановление](docs/model-assets-setup.md)

**Обновление или смена версии.** Обе версии используют одну папку и заменяют друг друга. Закройте предыдущую версию и выберите прежнюю папку при установке. Программа проверит имеющиеся компоненты. Если установщик запросит архивы, положите рядом с ним только указанные файлы.

**Первая установка.** Выберите один установщик. Для версии Python скачайте также среду Python по ссылке выше. Устанавливать Python отдельно не требуется. Для обеих версий нужны [четыре архива из выпуска v0.6.0](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/tag/v0.6.0). Поместите перечисленные ниже файлы `deps-*.zip` рядом с установщиком. Не меняйте имена и не распаковывайте архивы. Установщик не подписан. Перед запуском проверьте контрольные суммы.

- [`deps-gigaam-v4-fp32-36dff74da3dc02cd.zip`](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-gigaam-v4-fp32-36dff74da3dc02cd.zip)
- [`deps-hy-mt3-q8_0-d2140d6c54ff8aa9.zip`](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-hy-mt3-q8_0-d2140d6c54ff8aa9.zip)
- [`deps-silero-vad-0278f271d1644d40.zip`](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-silero-vad-0278f271d1644d40.zip)
- [`deps-llama-cpu-16459663fbcc88d1.zip`](https://github.com/seren7350-ux/ru-zh-live-subtitles/releases/download/v0.6.0/deps-llama-cpu-16459663fbcc88d1.zip)

### На занятии

1. Откройте **Russian–Chinese Live Subtitles** через меню «Пуск». По умолчанию микрофон включается автоматически. **F8** запускает сеанс, отменяет подготовку или останавливает распознавание. Главное окно можно свернуть без остановки перевода. Чтобы вернуть его, нажмите значок на панели задач или запустите программу повторно. Закрытие главного окна завершает работу приложения.
2. Перемещайте окно субтитров за текст или свободную область, меняйте размер за края и углы. В разделе «Вид субтитров» можно настроить шрифт, цвет, обводку, прозрачность, количество строк, высоту и показ оригинала. Кнопка «Сбросить» также восстанавливает размер и положение окна.
3. **Ctrl+H** скрывает и показывает субтитры, **Ctrl+L** очищает текст, **Ctrl+/** открывает список сочетаний клавиш, **Ctrl+Q** завершает работу. Сочетания действуют при активном главном окне. До начала речи на прозрачном фоне видно «Ожидание речи…». После остановки последняя фраза остаётся на экране.
4. Для смены входа или устройства перевода остановите сеанс. Выберите вход в разделе «Микрофон», устройство перевода в разделе «Речь и перевод». Настройки деления на фразы и предварительного перевода действуют со следующего запуска.
5. Открыть папку с субтитрами можно в разделе «Файлы и проверка». Оригинал сохраняется в подкаталоге `russian/`, двуязычный файл SRT — в родительском каталоге. При очистке экрана файлы сохраняются. Архив за сегодня содержит журналы и тексты субтитров по сеансам. Передавайте его только доверенным получателям.

Распознавание выполняется на ЦП. Для перевода автоматически выбирается дискретный GPU с Vulkan и не менее 3 ГиБ свободной видеопамяти. Если ускорение не подтверждено, используется ЦП. Возможны ошибки в именах, числах и коде. При перегрузке или ошибках записи содержимое файлов может отличаться от показанных субтитров.

## 开发与验证

- [Python 桌面入口](src/live_subtitles/gui/desktop.py) · [Rust 桌面入口](native/main.rs) · [运行架构](docs/architecture.md) · [开发、测试与离线构建](docs/development.md)
- [设置与诊断](docs/application-settings.md) · [第三方许可](THIRD_PARTY_NOTICES.md) · [版本文档与历史实验](docs/README.md)

本分支的 `start.cmd` 从项目虚拟环境启动 Python 版。用 `python -m live_subtitles overlay-demo` 可在无模型和麦克风的情况下体验界面。Rust 版使用 `cargo build --release --locked` 构建。
