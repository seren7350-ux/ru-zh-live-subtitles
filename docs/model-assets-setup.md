# Rust 桌面版 1.5.0

Windows 10/11 x64。首次安装将 RuZhSubtitles-1.5.0-Setup-x64.exe 与以下四个原版依赖包放在同一目录，无需解压。保留原文件名。

deps-gigaam-v4-fp32-36dff74da3dc02cd.zip
deps-hy-mt3-q8_0-d2140d6c54ff8aa9.zip
deps-llama-cpu-16459663fbcc88d1.zip
deps-silero-vad-0278f271d1644d40.zip

运行安装程序，然后打开 Russian–Chinese Live Subtitles。升级前先退出旧程序，安装时选择原目录。程序会校验已有组件，仅要求补齐缺失或损坏的包。可在「文件与诊断」重新校验。模型在 assets 中，用户设置、日志和字幕位于程序目录之外。停止监听后可在「识别与翻译」中切换设备。

Установка на Windows 10/11 x64. Поместите RuZhSubtitles-1.5.0-Setup-x64.exe и четыре архива из списка выше в одну папку. Не переименовывайте и не распаковывайте файлы. Для обновления закройте приложение и выберите прежний каталог. В разделе «Файлы и проверка» запустите проверку. Устройство перевода можно изменить в разделе «Речь и перевод» после остановки записи.

On Windows 10/11 x64, place RuZhSubtitles-1.5.0-Setup-x64.exe next to the four archives above. Keep the original names and leave the archives zipped. For upgrades, close the program and choose the original installation folder. Use Files & diagnostics to verify the components. Stop listening before switching the device in Speech & translation.

<!-- python-desktop -->

# Python 版 1.5.0 · Windows 10/11 x64

首次安装将 RuZhSubtitles-1.5.0-Python-Setup-x64.exe 和以下五个 ZIP 放在同一目录，保留文件名，无需解压或另装 Python。

deps-python-cpu-4c9cdd3b8e4f1d65.zip
deps-gigaam-v4-fp32-36dff74da3dc02cd.zip
deps-hy-mt3-q8_0-d2140d6c54ff8aa9.zip
deps-llama-cpu-16459663fbcc88d1.zip
deps-silero-vad-0278f271d1644d40.zip

升级或切换版本前先退出程序，运行安装程序并选择原目录。Python 版与 Rust 版互相替换。安装程序自动校验并复用已有组件，只需补齐提示缺少或损坏的 ZIP。切换到 Python 版时可能需要第一个运行库包。设置、字幕和日志保存在安装目录外。

在「文件与诊断」重新校验离线组件。模型在安装目录的 assets 下。停止监听后可在「识别与翻译」切换翻译设备。自动模式优先选择可用显存至少 3 GiB 的独显，无法使用时回退 CPU。

## Версия Python

Для первой установки скачайте RuZhSubtitles-1.5.0-Python-Setup-x64.exe и пять архивов из списка выше. Сохраните их в одной папке, не меняя имён и не распаковывая ZIP. Отдельно устанавливать Python не нужно.

Для обновления закройте приложение и выберите прежнюю папку. Версии Python и Rust заменяют друг друга. Установщик проверяет имеющиеся компоненты. Скачайте только недостающие или повреждённые архивы. Для перехода на Python может потребоваться первый архив из списка. Настройки, субтитры и журналы сохраняются отдельно.

Проверьте компоненты в разделе «Файлы и проверка». Модели находятся в папке assets. После остановки записи можно сменить устройство в разделе «Речь и перевод». Автоматический режим выбирает дискретный GPU с 3 ГиБ свободной памяти или ЦП.

## Python edition

For a new installation place RuZhSubtitles-1.5.0-Python-Setup-x64.exe and all five original ZIP files together. Leave them zipped. The first archive includes the Python runtime.

Close the application and select its existing directory to upgrade or switch editions. Each edition replaces the other. Setup verifies the installed components. Supply only the missing or damaged archives it lists. Preferences, subtitles and logs are stored separately.

Use Files & diagnostics to verify the offline components in assets. Stop listening before switching devices in Speech & translation. Auto uses a dedicated GPU with 3 GiB free or falls back to the CPU.
