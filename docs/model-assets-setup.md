# 安装与修复俄中实时字幕

把已发布的 1.4.0 安装程序或本地构建的 `RuZhSubtitles-1.4.1-Setup-x64.exe` 和五个 `deps-*.zip` 放在同一文件夹，运行安装程序。保留压缩包原名，无需手动解压。安装后，从开始菜单打开 Russian–Chinese Live Subtitles。安装和使用均可离线进行。

更新时，先将新版 Setup 安装到原目录。安装程序会核对本机已有组件。如果它列出了文件名，将对应的 ZIP 放在安装程序旁边再试。标有 SHA-256 校验失败的文件需要替换。两个版本都沿用 0.6.0 的五个依赖包。

模型保存在程序目录的 `assets` 子目录。修复后打开“诊断与关于”，点“重新检查模型”。设置、字幕和诊断日志单独保存。

会话开始后，点工具栏的 GPU 或 CPU 查看实际翻译设备。自动模式优先选择可用显存至少为 3 GiB 的兼容 Vulkan 独显，无法启用时使用 CPU。停止会话后可在“诊断与关于”选择共享显存 GPU（核显）或仅使用 CPU。语音检测和识别使用 CPU。

# Установка и восстановление

Поместите в одну папку пять архивов `deps-*.zip` и установщик версии 1.4.0 или локально собранный `RuZhSubtitles-1.4.1-Setup-x64.exe`. Сохраните имена архивов. Запустите установщик, он сам распакует файлы. Откройте Russian–Chinese Live Subtitles в меню «Пуск». Для установки и работы доступ к сети не требуется.

Для обновления запустите новый установщик и выберите прежнюю папку. Если после проверки появится список файлов, положите указанные ZIP рядом с установщиком. Замените архивы с ошибкой SHA-256. Обе версии используют те же пять архивов, что и 0.6.0.

Модели находятся в подпапке `assets` установленного приложения. После восстановления откройте «Диагностика» и нажмите «Проверить модели». Настройки, субтитры и журналы хранятся отдельно. Нажмите GPU или CPU на панели, чтобы проверить устройство перевода. Автоматически выбирается совместимая дискретная видеокарта Vulkan с 3 ГиБ свободной памяти или более. Если ускорение недоступно, используется CPU. После остановки сеанса в разделе «Диагностика» можно выбрать GPU с общей памятью или только CPU. Распознавание речи выполняется на CPU.

# Installation and repair

Place the released 1.4.0 installer or the locally built `RuZhSubtitles-1.4.1-Setup-x64.exe` in the same folder as all five `deps-*.zip` files. Keep the original filenames and run Setup. It extracts the archives automatically. Open Russian–Chinese Live Subtitles from the Start menu. Installation and translation both work offline.

To update, run the new Setup in the existing installation directory. If Setup lists missing archives, place them beside Setup. Replace any archive that fails the SHA-256 check and retry. Both versions reuse the five archives from 0.6.0.

Models live in the application's `assets` folder. After a repair, open **Diagnostics** and choose **Recheck model assets**. The application stores settings, captions and logs separately. Click GPU or CPU on the toolbar to check the active translation device. Auto selects a compatible dedicated Vulkan GPU with at least 3 GiB free or falls back to the CPU. Stop the session to choose a shared-memory GPU or CPU only in Diagnostics. Voice detection and recognition use the CPU.
