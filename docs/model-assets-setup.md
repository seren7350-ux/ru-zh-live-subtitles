# 安装与修复俄中实时字幕

把 `RuZhSubtitles-0.9.0-Setup-x64.exe` 和五个 `deps-*.zip` 放在同一文件夹，运行安装程序。保留压缩包原名，无需手动解压。安装后，从开始菜单打开 Russian–Chinese Live Subtitles。安装和使用均可离线进行。

更新时，先将新版 Setup 安装到原目录。安装程序会核对本机已有组件。如果它列出了文件名，将对应的 ZIP 放在安装程序旁边再试。标有 SHA-256 校验失败的文件需要替换。0.9.0 沿用 0.6.0 的五个依赖包。

模型保存在程序目录的 `assets` 子目录。修复后打开“诊断与关于”，点“重新检查模型”。设置、字幕和诊断日志单独保存。支持 Vulkan 的兼容 NVIDIA 显卡可加速翻译，程序也支持 CPU。

# Установка и восстановление

Положите `RuZhSubtitles-0.9.0-Setup-x64.exe` и пять архивов `deps-*.zip` в одну папку. Сохраните имена архивов. Запустите установщик, он сам распакует файлы. Откройте Russian–Chinese Live Subtitles в меню «Пуск». Для установки и работы доступ к сети не требуется.

Для обновления запустите новый установщик и выберите прежнюю папку. Если после проверки появится список файлов, положите указанные ZIP рядом с установщиком. Замените архивы с ошибкой SHA-256. Версия 0.9.0 использует те же пять архивов, что и 0.6.0.

Модели находятся в подпапке `assets` установленного приложения. После восстановления откройте «Диагностика» и нажмите «Проверить модели». Настройки, субтитры и журналы хранятся отдельно. Для ускорения перевода программа использует совместимую видеокарту NVIDIA с Vulkan или работает на процессоре.

# Installation and repair

Place `RuZhSubtitles-0.9.0-Setup-x64.exe` and all five `deps-*.zip` files in the same folder. Keep the original filenames and run Setup. It extracts the archives automatically. Open Russian–Chinese Live Subtitles from the Start menu. Installation and translation both work offline.

To update, run the new Setup in the existing installation directory. If Setup lists missing archives, place them beside Setup. Replace any archive that fails the SHA-256 check and retry. Version 0.9.0 reuses the five archives from 0.6.0.

Models live in the application's `assets` folder. After a repair, open **Diagnostics** and choose **Recheck model assets**. The application stores settings, captions and logs separately. Translation uses a compatible NVIDIA GPU with Vulkan when available and otherwise runs on CPU.
