# Rust 桌面版 1.5.2

Windows 10/11 x64。首次安装将 RuZhSubtitles-1.5.2-Setup-x64.exe 与以下四个原版依赖包放在同一目录，无需解压。保留原文件名。

deps-gigaam-v4-fp32-36dff74da3dc02cd.zip
deps-hy-mt3-q8_0-d2140d6c54ff8aa9.zip
deps-llama-cpu-16459663fbcc88d1.zip
deps-silero-vad-0278f271d1644d40.zip

运行安装程序，然后打开 Russian–Chinese Live Subtitles。升级前先退出旧程序，安装时选择原目录。程序会校验已有组件，仅要求补齐缺失或损坏的包。可在「文件与诊断」重新校验。模型在 assets 中，用户设置、日志和字幕位于程序目录之外。停止监听后可在「识别与翻译」中切换设备。

Установка на Windows 10/11 x64. Поместите RuZhSubtitles-1.5.2-Setup-x64.exe и четыре архива из списка выше в одну папку. Не переименовывайте и не распаковывайте файлы. Для обновления закройте приложение и выберите прежний каталог. В разделе «Файлы и проверка» запустите проверку. Устройство перевода можно изменить в разделе «Речь и перевод» после остановки записи.

On Windows 10/11 x64, place RuZhSubtitles-1.5.2-Setup-x64.exe next to the four archives above. Keep the original names and leave the archives zipped. For upgrades, close the program and choose the original installation folder. Use Files & diagnostics to verify the components. Stop listening before switching the device in Speech & translation.

<!-- stable-143 -->

---

## Python 1.4.3 · 历史版本 / Предыдущая версия / Previous version

# 安装与修复俄中实时字幕（已发布的 1.4.3）


把 `RuZhSubtitles-1.4.3-Setup-x64.exe` 和五个 `deps-*.zip` 放在同一文件夹，运行安装程序。保留压缩包原名，无需手动解压。安装后，从开始菜单打开 Russian–Chinese Live Subtitles。安装和使用均可离线进行。

更新时，先退出程序，再将新版 Setup 安装到原目录。安装程序会核对本机已有组件。如果它列出了文件名，将对应的 ZIP 放在安装程序旁边再试。标有 SHA-256 校验失败的文件需要替换。1.4.3 沿用 0.6.0 的五个依赖包。

模型保存在程序目录的 `assets` 子目录。修复后打开“诊断与关于”，点“重新检查模型”。设置、字幕和诊断日志单独保存。

会话开始后，点工具栏的 GPU 或 CPU 查看实际翻译设备。自动模式优先选择可用显存至少为 3 GiB 的兼容 Vulkan 独显，无法启用时使用 CPU。停止会话后可在“诊断与关于”选择共享显存 GPU（核显）或仅使用 CPU。语音检测和识别使用 CPU。

# Установка и восстановление

Положите `RuZhSubtitles-1.4.3-Setup-x64.exe` и пять архивов `deps-*.zip` в одну папку. Сохраните имена архивов. Запустите установщик, он сам распакует файлы. Откройте Russian–Chinese Live Subtitles в меню «Пуск». Для установки и работы доступ к сети не требуется.

Для обновления закройте программу, запустите новый установщик и выберите прежнюю папку. Если после проверки появится список файлов, положите указанные ZIP рядом с установщиком. Замените архивы с ошибкой SHA-256. Версия 1.4.3 использует те же пять архивов, что и 0.6.0.

Модели находятся в подпапке `assets` установленного приложения. После восстановления откройте «Диагностика» и нажмите «Проверить модели». Настройки, субтитры и журналы хранятся отдельно. Нажмите GPU или CPU на панели, чтобы проверить устройство перевода. Автоматически выбирается совместимая дискретная видеокарта Vulkan с 3 ГиБ свободной памяти или более. Если ускорение недоступно, используется CPU. После остановки сеанса в разделе «Диагностика» можно выбрать GPU с общей памятью или только CPU. Распознавание речи выполняется на CPU.

# Installation and repair

Place `RuZhSubtitles-1.4.3-Setup-x64.exe` and all five `deps-*.zip` files in the same folder. Keep the original filenames and run Setup. It extracts the archives automatically. Open Russian–Chinese Live Subtitles from the Start menu. Installation and translation both work offline.

To update, close the application, then run the new Setup in the existing installation directory. If Setup lists missing archives, place them beside Setup. Replace any archive that fails the SHA-256 check and retry. Version 1.4.3 reuses the five archives from 0.6.0.

Models live in the application's `assets` folder. After a repair, open **Diagnostics** and choose **Recheck model assets**. The application stores settings, captions and logs separately. Click GPU or CPU on the toolbar to check the active translation device. Auto selects a compatible dedicated Vulkan GPU with at least 3 GiB free or falls back to the CPU. Stop the session to choose a shared-memory GPU or CPU only in Diagnostics. Voice detection and recognition use the CPU.
