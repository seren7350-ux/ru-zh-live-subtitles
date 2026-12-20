"""Interface translations only. Subtitle content and diagnostic logs are untouched."""
import ctypes
import sys


LANGUAGES = ("en", "zh", "ru")
LANGUAGE_NAMES = ("English", "中文", "Русский")


def preferred_language() -> str:
    """Use the Windows display language on first run, never the keyboard layout."""
    if sys.platform == "win32":
        try:
            primary = ctypes.WinDLL("kernel32").GetUserDefaultUILanguage() & 0x3ff
            return {4: "zh", 25: "ru"}.get(primary, "en")
        except (OSError, AttributeError):
            pass
    return "en"


# English is the stable source string; values are Chinese and Russian.
MESSAGES = {
    "Caption behaviour": ("字幕行为", "Режим показа"),
    "Caption mode": ("字幕模式", "Режим субтитров"),
    "Mode": ("模式", "Режим"),
    "Live": ("实时", "Эфир"),
    "Reading": ("阅读", "Чтение"),
    "Study": ("学习", "Учёба"),
    "Keep up with speech. Older captions can be skipped on screen. All translations are saved.": (
        "优先跟上讲话。积压时可跳过旧字幕，所有译文照常保存。",
        "При отставании часть реплик можно пропустить на экране. Все переводы сохраняются."),
    "Read every translation in order, even after listening stops.": (
        "每条译文按顺序显示，停止监听后也能读完。", "Все переводы идут по порядку даже после остановки записи."),
    "Keep each Russian sentence with its translation. Press F9 to pause the display.": (
        "俄中原文和译文逐条对应。按 F9 暂停显示。", "Оригинал и перевод появляются вместе. F9 приостанавливает показ."),
    "Chinese layout": ("中文字幕布局", "Строки перевода"),
    "One line": ("单行", "Одна строка"),
    "Two lines": ("双行", "Две строки"),
    "Long captions": ("长句处理", "Длинные фразы"),
    "Scroll": ("横向滚动", "Прокрутка"),
    "Page": ("自动分页", "Страницы"),
    "Align Russian and Chinese": ("俄中严格对齐", "Показывать оригинал и перевод вместе"),
    "Separate live preview when aligned": ("对齐时另显一行实时俄文", "Предпросмотр в отдельной строке"),
    "Label the Russian preview": ("显示俄文预览状态", "Помечать предварительный текст"),
    "Recognizing": ("正在识别", "Распознавание"),
    "Translating": ("正在翻译", "Переводим"),
    "Reading pace": ("阅读节奏", "Темп чтения"),
    "Adaptive reading speed": ("自适应阅读速度", "Адаптивная скорость чтения"),
    "Minimum hold": ("最短字幕停留", "Минимальное время показа"),
    "Live catch-up threshold": ("实时追赶阈值", "Порог отставания в эфире"),
    "{number} s": ("{number} 秒", "{number} с"),
    "Show display backlog": ("显示积压提示", "Показывать очередь реплик"),
    "Show latency": ("显示延迟信息", "Показывать задержку"),
    "Latency {seconds:.1f}s": ("延迟 {seconds:.1f} 秒", "Задержка {seconds:.1f} с"),
    "{seconds:.1f}s behind · {count} pending · Go live": (
        "落后 {seconds:.1f} 秒 · {count} 条待显示 · 回到实时", "Задержка {seconds:.1f} с · В очереди {count} · В эфир"),
    "{seconds:.1f}s · {count} · Go live": (
        "{seconds:.1f}秒 · {count}条 · 回到实时", "{seconds:.1f} с · {count} · В эфир"),
    "Recognition and translation": ("识别与翻译", "Распознавание и перевод"),
    "Smart segmentation": ("智能断句", "Смысловое деление фраз"),
    "GPU pretranslation": ("GPU 预翻译", "Предварительный перевод на GPU"),
    "These two options apply the next time you start listening.": (
        "这两项在下次开始监听时生效。", "Обе настройки применятся при следующем запуске записи."),
    "Pause or resume display": ("暂停或恢复字幕显示", "Приостановить или продолжить показ"),
    "Pause display": ("暂停字幕", "Приостановить показ"),
    "Resume display": ("继续阅读", "Продолжить показ"),
    "Display paused": ("字幕已暂停", "Показ приостановлен"),
    "Go live": ("回到实时", "В эфир"),
    "Translation device": ("翻译设备", "Устройство перевода"),
    "GPU translation": ("GPU 翻译", "Перевод на GPU"),
    "CPU translation": ("CPU 翻译", "Перевод на CPU"),
    "Checking translation device…": ("正在确认翻译设备…", "Проверка устройства перевода…"),
    "Translation interrupted": ("翻译服务中断", "Перевод прерван"),
    "Reconnecting on the next request.": ("将在下次翻译时重新连接。", "Повторное подключение при следующем запросе."),
    "Checked when you start subtitles.": ("开始字幕后显示实际使用的设备。", "Устройство определяется при запуске субтитров."),
    "Voice detection and recognition use the CPU.": (
        "语音检测和俄语识别使用 CPU。", "Обнаружение и распознавание речи выполняются на CPU."),
    "Auto · Dedicated GPU or CPU": ("自动 · 独立显卡优先", "Авто · дискретная GPU или CPU"),
    "Shared-memory GPU": ("共享显存 GPU（核显）", "GPU с общей памятью"),
    "CPU only": ("仅使用 CPU", "Только CPU"),
    "Shared graphics use system memory and may be slower than the CPU.": (
        "核显占用系统内存，翻译速度可能低于 CPU。", "Общая память расходует ОЗУ. Перевод может быть медленнее, чем на CPU."),
    "Set by environment variable": ("由环境变量指定", "Задано переменной окружения"),
    "GPU layers": ("GPU 层数", "Слои на GPU"),
    "CPU selected.": ("已指定使用 CPU。", "Выбран CPU."),
    "The Vulkan component is missing.": ("未安装 Vulkan 加速组件。", "Компонент Vulkan не установлен."),
    "The Vulkan component failed verification.": ("Vulkan 组件校验失败。", "Компонент Vulkan не прошёл проверку."),
    "Could not check Vulkan devices.": ("无法检测 Vulkan 设备。", "Не удалось проверить устройства Vulkan."),
    "No matching Vulkan device was found.": ("未找到符合条件的 Vulkan 设备。", "Подходящее устройство Vulkan не найдено."),
    "Only shared graphics found. Select them below to try GPU translation.": (
        "仅检测到共享显存 GPU。停止后可在下方选择核显。", "Найдена только GPU с общей памятью. Её можно выбрать после остановки."),
    "Less than 3 GiB of GPU memory is available.": (
        "可用显存不足 3 GiB。", "Доступно менее 3 ГиБ видеопамяти."),
    "GPU startup failed. Switched to CPU.": ("GPU 启动失败，已改用 CPU。", "Не удалось запустить GPU. Перевод выполняется на CPU."),
    "GPU layer placement was not confirmed. Switched to CPU.": (
        "未确认模型加载到显卡，已改用 CPU。", "Размещение слоёв на GPU не подтверждено. Выбран CPU."),
    "GPU translation stopped responding. Switched to CPU.": (
        "GPU 翻译中断，已改用 CPU。", "GPU не отвечает. Перевод продолжен на CPU."),
    "Live Subtitles": ("实时字幕", "Субтитры"),
    "Press F8 to start live captions.": ("按 F8 开始实时翻译", "Нажмите F8, чтобы начать перевод."),
    "Press F8 to start a new session.": ("按 F8 开始新会话", "Нажмите F8 для нового сеанса."),
    "Waiting for Russian speech": ("等待俄语语音", "Ожидание русской речи"),
    "Demo": ("演示", "Демо"),
    "Unpin": ("取消置顶", "Не закреплять поверх окон"),
    "Needs attention": ("需要处理", "Нужна проверка"),
    "Check model files": ("检查模型文件", "Проверить файлы моделей"),
    "Check microphone": ("检查麦克风", "Проверить микрофон"),
    "No audio input": ("无法使用麦克风", "Нет аудиовхода"),
    "Select an available microphone and try again.": (
        "请选择可用的麦克风，再重新开始。", "Выберите доступный микрофон и повторите попытку."),
    "Offline models unavailable": ("离线模型不可用", "Модели недоступны"),
    "Reinstall the missing files and check again.": (
        "请重新运行离线安装程序，然后再检查一次。", "Запустите установщик и повторите проверку."),
    "Starting voice detection": ("准备语音检测", "Обнаружение речи"),
    "Starting recognition": ("准备俄语识别", "Распознавание речи"),
    "Starting translation": ("准备中文翻译", "Перевод на китайский"),
    "Starting the microphone": ("正在连接麦克风", "Подключение микрофона"),
    "Save error": ("保存出错", "Ошибка записи"),
    "Check the output folder before restarting.": (
        "请检查字幕文件夹，然后重新开始。", "Проверьте папку субтитров и начните заново."),
    "Clear search": ("清除搜索", "Сбросить поиск"),
    "Saved subtitles": ("已存字幕", "Файлы SRT"),
    "Full session": ("完整记录", "Весь сеанс"),
    "Default microphone": ("默认麦克风", "По умолчанию в системе"),
    "Language": ("语言", "Язык"),
    "Audio stays on this device.": ("音频仅在本机处理。", "Звук обрабатывается на этом устройстве."),
    "The previous subtitle session is still shutting down.": (
        "上次会话还在结束中，请稍后再试。", "Предыдущий сеанс ещё завершается. Повторите попытку позже."),
    "Unable to change the microphone while a subtitle session is running.": (
        "请先停止当前会话，再切换麦克风。", "Перед сменой микрофона завершите текущий сеанс."),
    "demo input (microphone is not opened)": ("演示音频（未使用麦克风）", "Демонстрация без микрофона"),
    "Translation is catching up": ("翻译正在追赶进度", "Перевод отстаёт"),
    "View error details": ("查看错误详情", "Сведения об ошибке"),
    "Captions could not be saved": ("字幕保存失败", "Субтитры не сохранены"),
    "Skipped an invalid caption": ("已跳过无效字幕", "Пропущен неверный фрагмент"),
    "An invalid SRT cue was skipped. Recording continues.": (
        "已跳过一条无效字幕，后续字幕将继续保存。", "Некорректный фрагмент SRT пропущен. Запись продолжается."),
    "Open details below to resolve this issue.": (
        "点按下方提示查看详情", "Нажмите на сообщение ниже, чтобы узнать подробности."),
    "Russian → Chinese": ("俄语 → 中文", "Русский → китайский"),
    "Recent captions": ("字幕回顾", "Недавние"),
    "{count} captions · {limit} per page": (
        "共 {count} 条 · 每页 {limit} 条", "Всего фраз {count} · По {limit} на странице"),
    "Microphone": ("麦克风", "Микрофон"),
    "Shortcuts": ("快捷键", "Клавиши"),
    "Switch pages": ("切换设置页", "Переход по разделам"),
    "Close settings": ("关闭设置", "Закрыть настройки"),
    "Chinese size": ("中文字号", "Размер китайского"),
    "Russian size": ("俄文字号", "Размер русского"),
    "Background opacity": ("背景不透明度", "Непрозрачность фона"),
    "Text opacity": ("文字不透明度", "Непрозрачность текста"),
    "Custom color": ("自选颜色", "Свой цвет"),
    "White": ("白色", "Белый"),
    "Yellow": ("黄色", "Жёлтый"),
    "Mint": ("薄荷绿", "Мятный"),
    "Sky blue": ("天蓝色", "Голубой"),
    "Pink": ("粉色", "Розовый"),
    "Background and text are hidden. Settings stay available.": (
        "背景和文字已隐藏。仍可在此调整不透明度。", "Фон и текст скрыты. Настройки по-прежнему доступны."),
    "Text is hidden. Increase text opacity to see captions.": (
        "文字已隐藏。调高文字不透明度即可看到字幕。", "Текст скрыт. Увеличьте его непрозрачность, чтобы увидеть субтитры."),
    "Background and controls are hidden. Right-click the captions for settings.": (
        "背景和工具栏已隐藏。右键点按字幕可打开设置。", "Фон и панель скрыты. Щёлкните по субтитрам правой кнопкой для настройки."),
    "Russian originals are saved in the russian subfolder.": (
        "完整俄文原稿另存于 russian 子文件夹。", "Оригинал на русском сохраняется отдельно в подпапке russian."),
    "Troubleshooting": ("故障排查", "Устранение неполадок"),
    "Diagnostics saved to the logs folder.": ("诊断已保存到日志文件夹。", "Диагностика сохранена в папке журналов."),
    "Could not save diagnostics. Check free space and folder permissions.": (
        "无法保存诊断。请检查磁盘剩余空间和文件夹权限。",
        "Не удалось сохранить диагностику. Проверьте место на диске и права доступа к папке."),
    "Verifying model files…": ("正在校验模型文件…", "Проверка файлов моделей…"),
    "Start or stop": ("开始或停止", "Начать или остановить"),
    "Find in recent captions": ("查找近期字幕", "Поиск по субтитрам"),
    "Find Russian or Chinese": ("搜索俄文或中文", "Поиск на двух языках"),
    "Matches": ("匹配结果", "Совпадения"),
    "Earlier": ("上一页", "Раньше"),
    "Later": ("下一页", "Позже"),
    "Copy": ("复制", "Копировать"),
    "Copied": ("已复制", "Скопировано"),
    "Copy failed": ("复制失败", "Сбой копирования"),
    "No matches": ("没有找到匹配的字幕", "Совпадений нет"),
    "New captions available": ("有新字幕", "Есть новые субтитры"),
    "Jump to latest": ("回到最新", "К последним"),
    "Completed translations will appear here.": (
        "翻译完成后，双语字幕会显示在这里。", "Здесь появятся субтитры с готовым переводом."),
    "Toggle toolbar": ("显示或隐藏工具栏", "Показать или скрыть панель"),
    "Shortcuts work while either window is active.": (
        "字幕窗或设置窗处于前台时可用。", "Сочетания действуют в обоих окнах приложения."),
    "Drag to move. Double-click to toggle controls. Right-click for settings.": (
        "拖动字幕可移动窗口，双击可显示或隐藏工具栏，右键点按可打开设置。", "Перетащите окно за субтитры. Двойной щелчок меняет видимость панели, правый открывает настройки."),
    "Translation is catching up. Russian captions continue.": ("翻译正在追赶进度，俄文字幕继续更新。", "Перевод отстаёт. Русские субтитры продолжают обновляться."),
    "SRT saving failed for Russian captions.": ("俄文字幕写入失败。请检查字幕文件夹后重新开始。", "Не удалось сохранить русские субтитры. Проверьте папку и начните сеанс заново."),
    "SRT saving failed for both Russian and bilingual captions.": (
        "俄文和双语字幕均无法保存。请检查字幕文件夹后重新开始。",
        "Не удалось сохранить ни русские, ни двуязычные субтитры. Проверьте папку и начните сеанс заново."),
    "SRT saving failed for bilingual captions.": ("双语字幕写入失败。请检查字幕文件夹后重新开始。", "Не удалось сохранить двуязычные субтитры. Проверьте папку и начните сеанс заново."),
    "Subtitle settings": ("字幕设置", "Настройки субтитров"),
    "Subtitles": ("字幕", "Оформление"),
    "Input": ("输入", "Ввод"),
    "Window & files": ("窗口与保存", "Окно и файлы"),
    "Diagnostics": ("诊断与关于", "Диагностика"),
    "Interface language": ("界面语言", "Язык интерфейса"),
    "Language & size": ("语言与字号", "Язык и размер"),
    "Background & text": ("背景与文字", "Фон и текст"),
    "Show Russian": ("显示俄文", "Показывать русский"),
    "Chinese size (pt)": ("中文字号（磅）", "Китайский шрифт (пт)"),
    "Russian size (pt)": ("俄文字号（磅）", "Русский шрифт (пт)"),
    "Background opacity (%)": ("背景不透明度（%）", "Непрозрачность фона (%)"),
    "Text opacity (%)": ("文字不透明度（%）", "Непрозрачность текста (%)"),
    "Text outline": ("文字描边", "Обводка текста"),
    "Text color": ("文字颜色", "Цвет текста"),
    "Manual outline color": ("手动描边颜色", "Ручной цвет обводки"),
    "Automatically choose outline color": ("自动匹配描边颜色", "Автоподбор цвета обводки"),
    "Default color": ("默认颜色", "Цвет по умолчанию"),
    "Microphone input": ("输入设备", "Устройство ввода"),
    "No microphone audio received. Check the input device or try a longer session.": (
        "未收到麦克风数据。请检查输入设备或延长会话时间。",
        "Нет данных от микрофона. Проверьте устройство ввода или увеличьте длительность сеанса."),
    "No microphone audio blocks for 10 seconds. Check the input device and start the session again.": (
        "已连续 10 秒没有收到麦克风数据。请检查输入设备，然后重新开始会话。",
        "От микрофона 10 секунд не поступали данные. Проверьте устройство ввода и запустите сеанс снова."),
    "Refresh": ("刷新", "Обновить"),
    "Session": ("当前会话", "Сеанс"),
    "Ready": ("就绪", "Готово"),
    "Fatal error": ("运行出错", "Ошибка приложения"),
    "Model setup required": ("需要安装模型", "Требуется установка моделей"),
    "Models ready": ("模型已就绪", "Модели готовы"),
    "Preparing models": ("正在准备模型", "Подготовка моделей"),
    "Preparing models...": ("正在准备模型…", "Подготовка моделей…"),
    "Preparing cached models...": ("正在准备本地模型…", "Подготовка локальных моделей…"),
    "Preparing speech recognition (ASR)": ("正在加载语音识别模型", "Загрузка модели распознавания речи"),
    "Preparing Chinese translation": ("正在加载中文翻译模型", "Загрузка модели перевода на китайский"),
    "Preparing voice detection (VAD)": ("正在加载语音检测模型", "Загрузка модели обнаружения речи"),
    "Demo: preparing without models": ("演示：无需加载模型", "Демонстрация: без загрузки моделей"),
    "System default": ("系统默认", "По умолчанию"),
    "Default": ("默认", "Основной"),
    "Offline model files found.": ("已找到离线模型文件。", "Файлы моделей найдены."),
    "No default microphone. Choose an input above.": (
        "未设置默认麦克风。请在上方选择一个输入设备。", "Нет микрофона по умолчанию. Выберите устройство выше."),
    "Unavailable": ("不可用", "Недоступно"),
    "Could not start": ("未能启动", "Не удалось запустить"),
    "Mono": ("单声道", "Моно"),
    "Stereo": ("立体声", "Стерео"),
    "{count} channels": ("{count} 声道", "Каналов · {count}"),
    "No microphone input devices are available.": ("没有可用的麦克风输入设备。", "Нет доступных микрофонов."),
    "Selected microphone is no longer available. Refresh and choose another device.": (
        "所选麦克风已不可用，请刷新并选择其他设备。",
        "Выбранный микрофон недоступен. Обновите список и выберите другой."),
    "Start": ("开始", "Начать"),
    "Start automatically": ("启动时自动开始识别", "Автозапуск распознавания"),
    "Stop": ("停止", "Остановить"),
    "Stopping": ("正在停止", "Остановка"),
    "Cancel": ("取消", "Отмена"),
    "Listening": ("正在聆听", "Прослушивание"),
    "Preparing...": ("正在准备…", "Подготовка…"),
    "Stopping...": ("正在停止…", "Остановка…"),
    "Stopped": ("已停止", "Остановлено"),
    "Shutdown timed out after 35 seconds; terminating the engine.": (
        "引擎在 35 秒内没有停止，正在强制结束进程。",
        "Движок не остановился за 35 секунд. Принудительное завершение процесса."),
    "Settings": ("设置", "Настройки"),
    "More": ("更多", "Ещё"),
    "Pinned": ("已置顶", "Поверх окон"),
    "Unpinned": ("未置顶", "Обычный режим"),
    "Clear display": ("清除显示", "Очистить экран"),
    "Exit application": ("退出应用", "Выйти"),
    "Window behavior": ("窗口行为", "Поведение окна"),
    "Always on top": ("字幕置顶", "Поверх других окон"),
    "Borderless window": ("无边框", "Без рамки"),
    "Show toolbar": ("显示工具栏", "Показывать панель"),
    "Subtitle files": ("字幕文件", "Файлы субтитров"),
    "Open subtitles folder": ("打开字幕目录", "Открыть папку субтитров"),
    "Position": ("快速移动", "Положение"),
    "Move to top": ("移到顶部", "К верхнему краю"),
    "Move to bottom": ("移到底部", "К нижнему краю"),
    "Reset this page": ("重置当前页", "Сбросить эту страницу"),
    "Reset only this page? Interface language and other pages are kept.": (
        "仅重置当前页？界面语言和其他页面的设置将保留。",
        "Сбросить только эту страницу? Язык интерфейса и другие страницы сохранятся."),
    "Model assets": ("模型资源", "Файлы моделей"),
    "Recheck model assets": ("重新检查模型", "Проверить модели"),
    "Open model folder": ("打开模型目录", "Открыть папку моделей"),
    "Open model setup instructions": ("模型安装说明", "Инструкция по установке моделей"),
    "Model setup help": ("模型安装帮助", "Помощь с моделями"),
    "Open logs folder": ("打开日志目录", "Открыть папку журналов"),
    "Save thread diagnostics": ("保存线程诊断", "Сохранить диагностику потоков"),
    "Models ready for offline use.": ("离线模型已就绪。", "Модели готовы к автономной работе."),
    "Model files need attention before starting.": ("开始前需要检查模型文件。", "Перед запуском проверьте файлы моделей."),
    "Demo mode · no microphone or models required.": ("演示模式 · 不使用麦克风或模型。", "Демонстрация · микрофон и модели не используются."),
    "Stop subtitles before changing the microphone.": ("请先停止字幕，再更换麦克风。", "Остановите субтитры перед сменой микрофона."),
    "F8 to start or stop. Audio is processed on this computer.": ("F8 开始或停止。音频仅在本机处理。", "F8 — запуск или остановка. Аудио обрабатывается локально."),
    "Subtitles are saved automatically (SRT).": ("字幕自动保存为 SRT。", "Субтитры сохраняются автоматически в SRT."),
    "SRT recording starts with the next session.": ("下次会话开始时自动记录 SRT。", "Запись SRT начнётся со следующего сеанса."),
    "Hidden at 0%. Settings remain available.": ("不透明度为 0 时不可见，设置仍可操作。", "При 0% слой невидим. Настройки доступны."),
    "Show shortcuts": ("显示快捷键", "Показать сочетания клавиш"),
    "Hide shortcuts": ("隐藏快捷键", "Скрыть сочетания клавиш"),
    "Double-click subtitles: show / hide toolbar\nRight-click subtitles: settings\nF8: start / stop   Ctrl+Q: exit": (
        "双击字幕：显示／隐藏工具栏\n右键字幕：设置\nF8：开始／停止   Ctrl+Q：退出",
        "Двойной щелчок: показать / скрыть панель\nПравая кнопка: настройки\nF8: запуск / остановка   Ctrl+Q: выход"),
}
_SOURCE = {translated: source for source, variants in MESSAGES.items() for translated in variants}

PREFIXES = {
    "Unable to start with the selected microphone: ": ("无法使用所选麦克风启动：", "Не удалось запустить выбранный микрофон: "),
    "Selected for next session: ": ("下次会话使用：", "Для следующего сеанса: "),
    "Unable to query microphone devices: ": ("无法查询麦克风设备：", "Не удалось получить список микрофонов: "),
    "Unable to open ": ("无法打开 ", "Не удалось открыть "),
    "Listening... ": ("正在聆听… ", "Прослушивание… "),
    "Model setup required: ": ("需要安装模型：", "Требуется установка моделей: "),
    "Stopping... waiting for engine": ("正在停止…等待引擎退出", "Остановка… ожидание завершения движка"),
}


def translate(text, language):
    source = _SOURCE.get(text, text)
    if language == "en":
        return source
    if source not in MESSAGES:
        if " · " in source:
            stage, elapsed = source.rsplit(" · ", 1)
            if elapsed.endswith("s") and elapsed[:-1].isdigit():
                return translate(stage, language) + " · " + elapsed[:-1] + ("秒" if language == "zh" else " с")
        for prefix, variants in PREFIXES.items():
            if source.startswith(prefix):
                return variants[0 if language == "zh" else 1] + translate(source[len(prefix):], language)
        return source
    return MESSAGES[source][0 if language == "zh" else 1]


def translate_widgets(widget, language):
    """Translate known interface labels; never traverse the caption surface."""
    try:
        text = widget.cget("text")
    except Exception as error:
        # Tk containers don't expose -text. Do not swallow unrelated failures.
        if type(error).__name__ != "TclError":
            raise
    else:
        if isinstance(text, str):
            previous = getattr(widget, "_translation_output", None)
            # Retain the original dynamic message, including diagnostic suffixes.
            # Reverse lookup alone only works for exact catalog entries.
            if text != previous:
                widget._translation_source = _SOURCE.get(text, text)
            source = getattr(widget, "_translation_source", text)
            translated = translate(source, language)
            widget._translation_output = translated
            if translated != text:
                widget.configure(text=translated)
    for child in widget.winfo_children():
        translate_widgets(child, language)
