"""Direct2D control panel. Painting and input share the same logical rectangles."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .. import __version__
from ..preferences import NUM_FIELDS
from .direct2d import Font, Rect as R, Surface
from .runtime_view import runtime_detail, runtime_label

BASE, SIDE, CARD, HOVER, BORDER = 0x14171e, 0x10131a, 0x1e222c, 0x2b3240, 0x303542
TEXT, MUTE, DIM, BLUE, ACTIVE = 0xf0f4fa, 0xb0bbce, 0x98a6bf, 0x729dff, 0x497bf7
MINT, AMBER = 0x63d9b0, 0xffc36b
COLORS = (None, "#ffffff", "#ffdf75", "#99f2ca", "#96d7ff", "#ffb5c7")
HEAD, FOOT = 76, 80
PAGES = {
    "style": ("字幕样式", "Appearance", "Вид субтитров"),
    "mic": ("麦克风", "Microphone", "Микрофон"),
    "engine": ("识别与翻译", "Speech & translation", "Речь и перевод"),
    "files": ("文件与诊断", "Files & diagnostics", "Файлы и проверка"),
    "keys": ("快捷键", "Shortcuts", "Сочетания клавиш"),
}


@dataclass(frozen=True)
class Hit:
    action: str
    area: R
    track: R
    body: bool
    tip: str = ""


class View:
    def __init__(self, app: Any, target: Surface) -> None:
        self.app, self.state, self.s = app, app.state, target
        self.t = app.t
        self.w, self.h = target.width / target.scale, target.height / target.scale
        self.rail = 224 if self.w >= 880 else 212 if self.w >= 770 else 62
        pad = 20 if self.w < 780 else 28
        self.x, self.cw = self.rail + pad, self.w - self.rail - 2 * pad
        self.y = HEAD - app.scroll
        self.row_height = max(46, min(52, (self.h - HEAD - FOOT - 42) // 11)) if app.page == "style" else 52
        self.hits: list[Hit] = []
        self.body = False
        self.limit = 0.

    def font(self, size=15, strong=False) -> Font:
        return Font(size, 600 if strong else 400, self.state.ui_language == "zh")

    def text(self, b: R, label: str, size=15, bold=False, color=TEXT, align=0) -> None:
        self.s.label(b, label, self.font(size, bold), color, align)

    def dot(self, x: float, y: float, radius: float, rgb: int, alpha: float = 1) -> None:
        self.s.box(R(x - radius, y - radius, 2 * radius, 2 * radius), rgb, radius, alpha=alpha)

    def hit(self, action: str, b: R, track: R | None = None, tip: str = "") -> None:
        self.hits.append(Hit(action, b, track or b, self.body, tip))

    def button(self, b: R, action: str, label: str, icon="", enabled=True, tip="") -> None:
        hot = enabled and action == self.app.hot
        fg = DIM if not enabled else TEXT if hot else 0xd9e1f0
        bg = 0x344161 if action == self.app.down else 0x323b4e if hot else 0x272d3a
        self.s.box(b, bg, 8)
        self.s.box(b.inset(.5), 0x465474 if hot else 0x383f50, 8, edge=1.)
        room = b.w - (35 if icon else 16)
        size = 14 if self.s.measure(label, self.font()) > room else 15
        if icon and label:
            width = min(room, self.s.measure(label, self.font(size)) + 1)
            left = b.x + (b.w - width - 25) / 2
            self.s.icon(icon, left + 9, b.cy, 18, fg)
            self.text(R(left + 25, b.y, width + 2, b.h), label, size, False, fg)
        elif icon:
            self.s.icon(icon, b.cx, b.cy, 20, fg)
        else:
            self.text(b, label, size, False, fg, 1)
        if enabled:
            self.hit(action, b, tip=tip)

    def tabs(self, b: R, choices: tuple, selected: str, enabled=True) -> None:
        self.s.box(b, 0x121620, 9)
        width = (b.w - 6) / len(choices)
        for i, (action, name) in enumerate(choices):
            item = R(b.x + 3 + i * width, b.y + 3, width, b.h - 6)
            if selected == action:
                self.s.box(item, 0x364769 if enabled else 0x303643, 6)
            elif enabled and self.app.hot == action:
                self.s.box(item, HOVER, 6)
            self.text(item, name, 14, selected == action,
                      DIM if not enabled else TEXT if action == selected else MUTE, 1)
            if enabled:
                self.hit(action, item)

    def card(self, height: float) -> R:
        b = R(self.x, self.y, self.cw, height)
        self.s.box(b, CARD, 13)
        self.s.box(b.inset(.5), 0x2d3340, 13, edge=1.)
        self.y += height + 14
        return b

    def section(self, text: str, *, note=False) -> None:
        self.text(R(self.x + 1, self.y - 5 * note, self.cw, 25), text, 14, not note, MUTE)
        self.y += 32

    def row(self, b: R, index: int, label: str, reserve: float, height=0.) -> R:
        height = height or self.row_height
        row = R(b.x, b.y + index * height, b.w, height)
        if index:
            self.s.box(R(row.x + 19, row.y, b.w - 38, 1), BORDER)
        self.text(R(row.x + 19, row.y, row.w - 40 - reserve, row.h), label, 16)
        return row

    def setting(self, b: R, index: int, action: str, label: str, checked: bool) -> None:
        row = self.row(b, index, label, 55)
        toggle = R(b.right - 59, row.cy - 11, 40, 22)
        hot = self.app.hot == action
        bg = (0x6895ff if hot else ACTIVE) if checked else (0x525e77 if hot else 0x40485a)
        self.s.box(toggle, bg, 11)
        self.dot(toggle.x + (29 if checked else 11), toggle.cy, 8, 0xffffff)
        self.hit(action, row, toggle)

    def slider(self, b: R, index: int, action: str, label: str) -> None:
        value = getattr(self.state, action)
        low, high = NUM_FIELDS[action]
        number = f"{value:.0%}" if high == 1 else str(value)
        width = min(350., b.w * .49, b.w - 126 - self.s.measure(label, self.font(16)))
        row = self.row(b, index, label, width + 76)
        track = R(b.right - width - 93, row.cy - 2, width, 4)
        x = track.x + width * (value - low) / (high - low)
        self.s.box(track, 0x454f64, 2)
        self.s.box(track._replace(w=x - track.x), BLUE, 2)
        if self.app.hot == action:
            self.dot(x, row.cy, 13, BLUE, .27)
        self.dot(x, row.cy + 1, 8, 0x202732, .25)
        self.dot(x, row.cy, 7.5, 0xf8faff)
        field = R(b.right - 75, row.cy - 14, 56, 28)
        self.s.box(field, 0x161a22, 6)
        self.s.label(field, number, Font(15, 600), 0xc9d9ff, 1)
        self.hit(action, R(track.x - 10, row.cy - 20, width + 20, 40), track)

    def render(self) -> None:
        app, t, s = self.app, self.t, self.s
        with s.frame(BASE):
            self.navigation()
            self.text(R(self.x, 0, self.cw - 180, HEAD), t(*PAGES[app.page]), 24, True)
            if app.page in ("style", "mic", "engine"):
                ok = app.page == "style" or not app.running
                button = R(self.x + self.cw - 112 - 131 * (app.page == "mic"), 20, 112, 35)
                self.button(button, "reset", t("恢复默认", "Reset", "Сбросить"), "reset", ok)
                if app.page == "mic":
                    self.button(R(button.right + 10, 20, 121, 35), "refresh",
                                t("刷新设备", "Refresh", "Обновить"), "refresh", ok and app.inputs is not None)
            elif app.page == "files":
                self.text(R(self.x + self.cw - 158, 0, 158, HEAD), f"Python  {__version__}", 14, False, MUTE, 2)
            body = R(self.rail, HEAD, self.w - self.rail, self.h - HEAD - FOOT)
            self.body = True
            with s.clip(body):
                {"style": self.appearance, "mic": self.microphones, "engine": self.engine,
                 "files": self.files, "keys": self.keys}[app.page]()
            self.body = False
            self.limit = max(0., self.y + app.scroll - 5 - body.bottom)
            if self.limit:
                track = R(self.w - 12, HEAD, 10, body.h - 8)
                height = max(32., body.h / (body.h + self.limit) * track.h)
                y = track.y + (track.h - height) * min(1., app.scroll / self.limit)
                s.box(R(track.x + 1, y, 5, height), DIM if app.hot == "scroll" else 0x424a5d, 2.5)
                self.hit("scroll", track, R(track.x, track.y + height / 2, track.w, track.h - height))
            self.footer()
            for item in self.hits:
                if item.action == app.focus:
                    if item.body:
                        with s.clip(body):
                            s.box(item.area.inset(1), BLUE, 7, edge=1.5)
                    else:
                        s.box(item.area.inset(1), BLUE, 7, edge=1.5)
                if item.tip and item.action == (app.hot or app.focus):
                    width = s.measure(item.tip, self.font(14)) + 25
                    if item.action in PAGES:
                        tooltip = R(item.area.right + 7, item.area.cy - 16, width, 32)
                    else:
                        tooltip = R(min(self.w - width - 6, item.area.cx - width / 2),
                                    item.area.y - 38, width, 32)
                    s.box(tooltip, 0x384256, 7)
                    self.text(tooltip, item.tip, 14, False, TEXT, 1)

    def navigation(self) -> None:
        app, t, s = self.app, self.t, self.s
        body = self.h - FOOT
        wide, compact = self.rail > 80, body < 450
        s.box(R(0, 0, self.rail, body), SIDE)
        s.box(R(self.rail - 1, 0, 1, body), BORDER)
        tile = R(19 if wide else 12, 13 if compact else 24, 38, 38)
        cy = tile.cy
        s.gradient(tile, 11, 0x60baff, 0x5346e8)
        s.box(tile.inset(6.5), 0xf5faff, 7)
        for i, height in enumerate((5, 10, 15, 9, 5)):
            s.box(R(tile.cx + (i - 2) * 3.9 - 1, cy - height / 2 - 1, 2, height + 2), 0x486fe7, 1)
        if wide:
            self.text(R(68, cy - 22, self.rail - 75, 24), app.title, 15 if self.rail < 220 else 16, True)
            s.label(R(68, cy, 126, 21), "RU  →  ZH", Font(13, 600), DIM)
        start = 64 if compact else 92
        step = min(48, max(34, (body - start - 66) / len(PAGES)))
        for i, (page, labels) in enumerate(PAGES.items()):
            b = R(12 if wide else 8, start + i * step, self.rail - (24 if wide else 16), step - 4)
            active = app.page == page
            if active or app.hot == page:
                s.box(b, 0x223356 if active else 0x1b202c, 9)
            color = 0x97b9ff if active else TEXT if app.hot == page else MUTE
            s.icon(page, b.x + 22 if wide else b.cx, b.cy, 21, color)
            if wide:
                self.text(R(b.x + 42, b.y, b.w - 47, b.h), t(*labels),
                          14 if self.rail < 220 and self.state.ui_language != "zh" else 15,
                          active, 0xc7d9ff if active else color)
            self.hit(page, b, tip="" if wide else t(*labels))
        strip = R(12, body - 53, self.rail - 24, 35)
        if wide:
            self.tabs(strip, (("lang:zh", "中文"), ("lang:en", "EN"), ("lang:ru", "RU")),
                      "lang:" + self.state.ui_language)
        else:
            self.button(strip, "lang:" + t("en", "ru", "zh"), t("中", "EN", "RU"),
                        tip=t("界面语言", "Language", "Язык интерфейса"))

    def footer(self) -> None:
        app, t, s, p = self.app, self.t, self.s, self.state
        y, tight = self.h - FOOT, self.w < 835
        s.box(R(0, y, self.w, FOOT), 0x191d26)
        s.box(R(0, y, self.w, 1), BORDER)
        dot = MINT if p.listening else AMBER if app.running or p.latest_error else DIM
        self.dot(28, y + 30, 10, dot, .13)
        self.dot(28, y + 30, 5, dot)
        run = R(self.w - 191, y + 18, 168, 45)
        hide = R(run.x - (56 if tight else 135), y + 20, 44 if tight else 123, 41)
        clear = R(hide.x - (54 if tight else 109), y + 20, 44 if tight else 97, 41)
        room = clear.x - 59
        status, detail, warning = app.status()
        size = min(room, s.measure(status, self.font(15, True)) + 7)
        self.text(R(45, y + 15, size, 28), status, 15, True)
        if app.running and room > size + 70:
            s.label(R(50 + size, y + 15, 80, 28), app.elapsed, Font(15), MUTE)
        if p.listening and not app.demo and room > size + 175:
            for i in range(18):
                s.box(R(130 + size + i * 5, y + 24, 3, 11), MINT if i < app.level else 0x354153, 1.5)
        self.text(R(45, y + 40, room, 25), detail, 14, False, AMBER if warning else MINT if app.notice else MUTE)
        hidden = app.subtitle_view.hidden
        toggle = t("显示字幕", "Show captions", "Показать") if hidden else t("隐藏字幕", "Hide captions", "Скрыть")
        erase = t("清屏", "Clear", "Очистить")
        self.button(clear, "clear", "" if tight else erase, "clear", tip=erase if tight else "")
        self.button(hide, "hide", "" if tight else toggle, "show" if hidden else "hide",
                    tip=toggle if tight else "")
        if p.stopping:
            title, icon = t("停止中", "Stopping", "Остановка"), "stop"
        elif p.preparing:
            title, icon = t("取消准备", "Cancel", "Отмена"), "cancel"
        elif app.running:
            title, icon = t("停止监听", "Stop", "Стоп"), "stop"
        else:
            title = t("启动演示", "Run demo", "Демо") if app.demo else t("开始监听", "Start", "Начать")
            icon = "mic"
        hot = app.hot == "start"
        if app.running:
            s.box(run, 0x743746 if hot else 0x4a2a36, 10)
            s.box(run.inset(.5), 0x764053, 10, edge=1.)
        else:
            s.gradient(run, 10, 0x639dff if hot else 0x4889ff, 0x5059e7)
        fg = 0xffacb9 if app.running else TEXT
        s.icon(icon, run.x + 23, run.cy, 20, fg)
        self.text(R(run.x + 37, run.y, 82, run.h), title, 16, True, fg, 1)
        key = R(run.right - 40, run.cy - 11, 29, 22)
        s.box(key, 0xffffff, 5, alpha=.15)
        s.label(key, "F8", Font(13, 600), fg, 1)
        if not p.stopping:
            self.hit("start", run)

    def appearance(self) -> None:
        p, t, s = self.state, self.t, self.s
        h = self.row_height
        b = self.card(h * (3 + p.show_russian))
        self.setting(b, 0, "show_russian", t("同时显示俄文原文", "Show Russian source", "Показывать оригинал"), p.show_russian)
        self.slider(b, 1, "chinese_font_size", t("中文字号", "Chinese size", "Китайский шрифт"))
        if p.show_russian:
            self.slider(b, 2, "russian_font_size", t("俄文字号", "Russian size", "Русский шрифт"))
        self.setting(b, 2 + p.show_russian, "height", t("随字号自动调整高度", "Automatic height", "Высота по шрифту"),
                     self.app.subtitle_view.auto_height)
        b = self.card(3 * h)
        row = self.row(b, 0, t("文字颜色", "Text color", "Цвет текста"), 275)
        for i, color in enumerate(COLORS):
            cx, cy = b.right - 282 + i * 38, row.cy
            selected, action = p.text_color == color, f"color:{i}"
            if selected or self.app.hot == action:
                self.dot(cx, cy, 15, BLUE if selected else DIM)
                self.dot(cx, cy, 13, CARD)
            self.dot(cx, cy, 10.5, int((color or "#ffffff")[1:], 16))
            if not i:
                s.label(R(cx - 10, cy - 11, 20, 22), "A", Font(13, 600), BASE, 1)
            elif selected:
                s.icon("check", cx, cy, 13, BASE)
            self.hit(action, R(cx - 17, cy - 17, 34, 34))
        custom = R(b.right - 65, row.cy - 16, 46, 32)
        self.button(custom, "text_color", "", "palette", tip=t("自定义颜色", "Custom color", "Другой цвет"))
        if p.text_color and p.text_color not in COLORS:
            s.box(custom, int(p.text_color[1:], 16), 7, edge=2)
        self.slider(b, 1, "text_opacity", t("文字不透明度", "Text opacity", "Видимость текста"))
        self.slider(b, 2, "opacity", t("背景不透明度", "Background opacity", "Видимость фона"))
        b = self.card(h * (2 + p.text_outline * (2 - p.auto_outline_color)))
        self.setting(b, 0, "layout", t("允许中文显示两行", "Allow two Chinese lines", "Две строки перевода"),
                     p.captions.layout == "double")
        self.setting(b, 1, "text_outline", t("文字描边", "Text outline", "Обводка текста"), p.text_outline)
        if p.text_outline:
            self.setting(b, 2, "auto_outline_color", t("自动选择描边颜色", "Automatic outline color", "Автоцвет обводки"),
                         p.auto_outline_color)
            if not p.auto_outline_color:
                row = self.row(b, 3, t("描边颜色", "Outline color", "Цвет обводки"), 140)
                swatch = R(row.right - 132, row.cy - 17, 113, 34)
                self.button(swatch, "outline_color", p.outline_color.upper())
                self.dot(swatch.x + 11, swatch.cy, 6, int(p.outline_color[1:], 16))

    def microphones(self) -> None:
        app, t, s = self.app, self.t, self.s
        self.setting(self.card(52), 0, "auto_start",
                     t("打开程序时自动开始监听", "Start listening on launch", "Запускать запись при открытии"),
                     self.state.auto_start)
        if app.demo or not app.inputs:
            self.section(t("录音回放不使用麦克风", "WAV replay uses no microphone", "Воспроизведение WAV без микрофона")
                         if app.replay else t("演示模式不使用麦克风", "Demo mode uses no microphone", "Демо без микрофона"),
                         note=True)
            return
        self.section(t("输入设备 · 停止监听后可切换", "Inputs · stop listening to change", "Входы · для смены остановите запись")
                     if app.running else t("输入设备", "Input device", "Устройство ввода"))
        snap = app.inputs
        default = next((v.device.name for v in snap.choices if v.device and v.device.is_default),
                       t("没有默认输入设备", "No default input", "Нет устройства по умолчанию"))
        b = self.card(64 * len(snap.choices))
        for i, choice in enumerate(snap.choices):
            action = f"mic:{i}"
            row = R(b.x + 1, b.y + i * 64, b.w - 2, 64)
            enabled = not app.running and choice.available
            if enabled:
                self.hit(action, row)
            if row.y > self.h - FOOT or row.bottom < HEAD:
                continue
            if enabled and app.hot == action:
                s.box(row.inset(3), HOVER, 9)
            if i:
                s.box(R(b.x + 20, row.y, b.w - 40, 1), BORDER)
            selected = snap.selected_position == i
            name = choice.name(self.state.ui_language)
            if choice.device:
                d = choice.device
                detail = f"#{d.index} {d.host_api} · {d.default_sample_rate:.0f} Hz · {d.max_input_channels} ch"
            elif choice.available:
                name, detail = t("使用系统默认麦克风", "Use system default", "Микрофон по умолчанию"), default
            else:
                detail = snap.detail(self.state.ui_language)
            self.dot(b.x + 29, row.cy, 9, BLUE if selected else DIM)
            self.dot(b.x + 29, row.cy, 7.5, CARD)
            if selected:
                self.dot(b.x + 29, row.cy, 4.7, BLUE)
            self.text(R(b.x + 54, row.y + 7, b.w - 75, 25), name, 16, selected, 0xabcbff if selected else TEXT)
            self.text(R(b.x + 54, row.y + 32, b.w - 75, 22), detail, 14, False, MUTE)
        self.section(t("仅在本机处理音频，不保存麦克风录音。", "Microphone audio stays on this PC and is not saved.",
                       "Звук обрабатывается на компьютере без записи на диск."), note=True)

    def engine(self) -> None:
        app, t, s, p = self.app, self.t, self.s, self.state
        self.section(t("翻译设备", "Translation device", "Устройство перевода"))
        b = self.card(110)
        choices = (("mode:auto", t("自动 · 优先独显", "Auto · discrete GPU", "Авто · дискретный")),
                   ("mode:shared", t("共享显存 GPU", "Shared GPU", "Общая память")),
                   ("mode:cpu", t("仅 CPU", "CPU only", "Только ЦП")))
        self.tabs(R(b.x + 16, b.y + 15, b.w - 32, 40), choices, "mode:" + p.translation_mode, not app.running)
        rt = p.translation_runtime
        self.dot(b.x + 25, b.y + 82, 4, MINT if rt and rt.accelerated else DIM)
        detail = (runtime_label(rt, p.ui_language) + " · " + runtime_detail(rt, p.ui_language)
                  if rt else t("开始监听后显示实际设备", "Device shown once listening starts", "Устройство определится при запуске"))
        self.text(R(b.x + 40, b.y + 65, b.w - 56, 34), detail, 14, False, MUTE)
        self.section(t("停止监听后可以更换翻译设备。", "Stop listening to change the device.", "Для смены устройства остановите запись.")
                     if app.running else t("自动模式优先选择可用显存 ≥ 3 GiB 的独显，不可用时切换至 CPU。",
                                           "Auto uses a discrete GPU with 3 GiB free, falling back to CPU.",
                                           "Авто выбирает GPU с 3 ГиБ свободной памяти или ЦП."), note=True)
        self.section(t("课堂字幕", "Caption engine", "Субтитры на занятии"))
        b = self.card(104)
        self.setting(b, 0, "smart_segments", t("智能断句", "Smart segmentation", "Умное деление на фразы"),
                     p.captions.smart_segments)
        self.setting(b, 1, "pretranslate", t("提前准备翻译", "Prepare translation early", "Готовить перевод заранее"),
                     p.captions.pretranslate)
        self.section(t("以上两项在下次开始监听时生效。", "These two changes apply on the next start.",
                       "Оба изменения действуют со следующего запуска."), note=True)
        b = self.card(132)
        for i, (name, model) in enumerate((
                (t("语音检测", "Voice activity", "Детектор речи"), "Silero VAD 6.2.1"),
                (t("俄语识别", "Recognition", "Распознавание"), "GigaAM-v4 RNNT · FP32"),
                (t("中文翻译", "Translation", "Перевод"), "Hy-MT3-1.8B · Q8_0"))):
            row = self.row(b, i, name, 232, 44)
            s.label(R(row.right - 255, row.y, 236, 44), model, Font(15), MUTE, 2)

    def files(self) -> None:
        app, t, s = self.app, self.t, self.s
        self.section(t("字幕存档", "Subtitle archive", "Архив субтитров"))
        b = self.card(103)
        self.button(R(b.right - 173, b.y + 14, 155, 35), "open_srt",
                    t("打开字幕目录", "Open folder", "Открыть папку"), "files")
        self.text(R(b.x + 19, b.y + 12, b.w - 205, 35),
                  t("双语 SRT 及俄文原稿", "Bilingual and Russian SRT", "Перевод и оригинал SRT"), 15, True)
        self.text(R(b.x + 19, b.y + 55, b.w - 36, 30), str(app.runtime.srt_directory), 14, False, MUTE)
        self.section(t("运行诊断", "Diagnostics", "Диагностика"))
        b = self.card(162)
        titles = (t("俄文确认", "Confirmed", "Фразы"), t("完成翻译", "Translated", "Переводы"),
                  t("预译复用", "Draft hits", "Готовые"), t("异常与跳过", "Errors / skips", "Ошибки"))
        for i, title in enumerate(titles):
            n = app.stats[i]
            width = b.w / 4
            x = b.x + i * width
            if i:
                s.box(R(x, b.y + 18, 1, 46), BORDER)
            s.label(R(x, b.y + 11, width, 32), str(n), Font(22, 600), AMBER if i == 3 and n else TEXT, 1)
            self.text(R(x, b.y + 42, width, 22), title, 14, False, MUTE, 1)
        x, width = b.x + 18, (b.w - 46) / 2
        caption = (t("正在导出…", "Exporting…", "Экспорт…") if app.exporting else
                   t("导出今日日志 (ZIP)", "Export today’s logs (ZIP)", "Архив за сегодня (ZIP)"))
        self.button(R(x, b.y + 78, width, 37), "export", caption, "download", not app.exporting)
        self.button(R(x + width + 10, b.y + 78, width, 37), "open_logs",
                    t("打开日志目录", "Open logs", "Открыть журналы"), "files")
        self.text(R(x, b.y + 120, b.w - 36, 31),
                  t("ZIP 含今天的日志与字幕，按录音分组，保存在下载目录。",
                    "ZIP includes today’s logs and subtitles, grouped by recording.",
                    "Архив журналов и субтитров по записям появится в «Загрузки»."), 14, False, MUTE)
        if app.runtime.model_assets is not None:
            self.section(t("离线组件", "Offline components", "Локальные компоненты"))
            b = self.card(112)
            checking = self.state.checking_assets
            label = t("正在校验…", "Verifying…", "Проверка…") if checking else t("重新校验", "Verify", "Проверить")
            self.button(R(x, b.y + 15, width, 36), "verify", label, "check", not checking)
            self.button(R(x + width + 10, b.y + 15, width, 36), "open_models",
                        t("打开模型目录", "Model folder", "Папка моделей"), "files")
            self.button(R(x, b.y + 61, 2 * width + 10, 36), "help",
                        t("离线安装说明", "Offline setup guide", "Установка без интернета"), "help")

    def keys(self) -> None:
        t = self.t
        self.section(t("快捷键仅在主窗口处于前台时生效，放映时不会占用翻页键。",
                       "Shortcuts apply only while the main window has focus.",
                       "Сочетания действуют, только когда главное окно активно."), note=True)
        quit_text = t("退出程序", "Quit", "Выйти")
        rows = ((t("开始、取消或停止监听", "Start, cancel or stop", "Начать или остановить"), "F8 / Ctrl + Space"),
                (t("清屏", "Clear", "Очистить"), "Ctrl + L"),
                (t("隐藏或恢复字幕", "Show / hide captions", "Показать / скрыть субтитры"), "Ctrl + H"),
                (t(*PAGES["style"]), "Ctrl + ,"), (t(*PAGES["keys"]), "Ctrl + /"),
                (t("切换页面", "Switch pages", "Сменить страницу"), "Ctrl + Tab"),
                (t("最小化主窗口", "Minimize controls", "Свернуть окно"), "Esc"), (quit_text, "Ctrl + Q"))
        b = self.card(46 * len(rows))
        for i, (label, key) in enumerate(rows):
            row = self.row(b, i, label, 174, 46)
            self.s.label(R(row.right - 197, row.y, 176, row.h), key, Font(15, 600), 0xadc6fe, 2)
        self.button(R(self.x + self.cw - 146, self.y, 146, 36), "quit", quit_text, "exit")
        self.y += 48
