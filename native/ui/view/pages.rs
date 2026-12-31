//! Microphone, translation, archive and keyboard controls.
use super::*;

impl View<'_> {
    pub(super) fn mic(&mut self) {
        let m = self.m;
        let l = self.l;
        let s = self.s;
        let b = self.card(52.);
        self.setting(
            b,
            0.,
            A::AutoStart,
            l.t(
                "打开程序时自动开始监听",
                "Start listening on launch",
                "Запускать запись при открытии",
            ),
            true,
        );
        self.section(if m.active() {
            l.t(
                "输入设备 · 停止监听后可切换",
                "Inputs · stop listening to change",
                "Входы · для смены остановите запись",
            )
        } else {
            l.t("输入设备", "Input device", "Устройство ввода")
        });
        let enabled = !m.active() && !m.querying;
        // Fit whole choices above the command bar when the list first opens.
        // The height is independent of scrolling, so dragging cannot shift a target.
        let bottom = self.content().bottom();
        let room = bottom - self.y - self.scroll;
        let count = (room / 64.).round().max(1.);
        let height = (room / count).clamp(58., 72.);
        let b = self.card((m.inputs.len() + 1) as f32 * height);
        for i in 0..=m.inputs.len() {
            let d = i.checked_sub(1).and_then(|k| m.inputs.get(k));
            let a = A::Mic(i.checked_sub(1));
            let checked = if let Some(d) = d {
                m.selected() == Some(d)
            } else {
                m.p.microphone_name.is_empty()
            };
            let row = r(b.x, b.y + height * i as f32, b.w, height);
            if row.y > bottom || row.bottom() < HEAD {
                if enabled {
                    self.hit(a, row, row);
                }
                continue;
            }
            if self.hot == Some(a) && enabled {
                let fill = if self.down == Some(a) {
                    self.p.wash
                } else {
                    self.p.subtle
                };
                s.round(row.inset(vinyl::INNER), vinyl::CONTROL, fill);
            }
            if i > 0 {
                s.rect(r(b.x + 20., row.y, b.w - 40., 1.), self.p.line);
            }
            let name = d.map(|d| d.name.as_str()).unwrap_or_else(|| {
                l.t(
                    "使用系统默认麦克风",
                    "Use system default",
                    "Микрофон по умолчанию",
                )
            });
            let detail = if let Some(d) = d {
                format!(
                    "#{}    {}    ·    {} Hz    ·    {} ch",
                    d.index, d.host, d.rate, d.channels
                )
            } else if m.querying {
                l.t("正在刷新…", "Refreshing…", "Обновление…").to_owned()
            } else {
                m.inputs
                    .iter()
                    .find(|d| d.default)
                    .map(|d| d.name.clone())
                    .unwrap_or_else(|| {
                        l.t(
                            "没有默认输入设备",
                            "No default input",
                            "Нет устройства по умолчанию",
                        )
                        .to_owned()
                    })
            };
            let cx = b.x + 29.;
            s.dot(
                cx,
                row.cy(),
                9.,
                if checked { self.p.accent } else { self.p.dim },
            );
            s.dot(cx, row.cy(), 7.5, self.p.card);
            if checked {
                s.dot(cx, row.cy(), 4.7, self.p.accent);
            }
            self.txt(
                r(b.x + 54., row.cy() - 24., b.w - 75., 25.),
                name,
                16,
                checked,
                if checked { self.p.accent } else { self.p.text },
                0,
            );
            self.txt(
                r(b.x + 54., row.cy() + 1., b.w - 75., 22.),
                &detail,
                14,
                false,
                self.p.muted,
                0,
            );
            if enabled {
                self.hit(a, row, row);
            }
        }
        self.note(l.t(
            "仅在本机处理音频，不保存麦克风录音。",
            "Audio stays on this PC. Microphone audio is not saved.",
            "Звук обрабатывается на компьютере без записи на диск.",
        ));
    }

    pub(super) fn engine(&mut self) {
        let l = self.l;
        let m = self.m;
        let p = &m.p;
        let s = self.s;
        self.section(l.t("翻译设备", "Translation device", "Устройство перевода"));
        let b = self.card(96.);
        let device_y = 72.;
        let mode = match p.translation_mode.as_str() {
            "cpu" => "cpu",
            #[cfg(windows)]
            "shared" => "shared",
            _ => "auto",
        };
        let inner = b.inset(vinyl::INNER);
        self.tabs(
            r(inner.x, inner.y, inner.w, vinyl::HEADER_HEIGHT),
            #[cfg(windows)]
            &[
                (
                    A::Mode("auto"),
                    l.t(
                        "自动 · 优先独显",
                        "Auto · discrete GPU",
                        "Авто · дискретный",
                    ),
                ),
                (
                    A::Mode("shared"),
                    l.t("共享显存 GPU", "Shared GPU", "Общая память"),
                ),
                (A::Mode("cpu"), l.t("仅 CPU", "CPU only", "Только ЦП")),
            ],
            #[cfg(target_os = "macos")]
            &[
                (
                    A::Mode("auto"),
                    l.t("自动 · 优先 Metal", "Auto · prefer Metal", "Авто · Metal"),
                ),
                (A::Mode("cpu"), l.t("仅 CPU", "CPU only", "Только ЦП")),
            ],
            A::Mode(mode),
            !m.active(),
        );
        s.dot(
            b.x + 25.,
            b.y + device_y,
            4.,
            if m.device.gpu() {
                self.p.live
            } else {
                self.p.dim
            },
        );
        self.txt(
            r(b.x + 40., b.y + device_y - 17., b.w - 60., 34.),
            &m.device_status(),
            14,
            false,
            self.p.muted,
            0,
        );
        if m.active() {
            self.note(l.t(
                "停止监听后可以更换翻译设备。",
                "Stop listening to change the device.",
                "Для смены устройства остановите запись.",
            ));
        } else {
            #[cfg(target_os = "macos")]
            self.note(l.t(
                "自动模式优先使用 Metal，无法加速时切换至 CPU。",
                "Auto uses Metal when available and falls back to CPU.",
                "Автоматически используется Metal, при недоступности — ЦП.",
            ));
            #[cfg(windows)]
            self.note(l.t(
                "自动模式优先选择可用显存 ≥ 3 GiB 的独显，不可用时切换至 CPU。",
                "Auto uses a discrete GPU with 3 GiB free, falling back to CPU.",
                "Авто выбирает GPU с 3 ГиБ свободной памяти или ЦП.",
            ));
        }
        self.section(l.t("课堂字幕", "Caption engine", "Субтитры на занятии"));
        let b = self.card(104.);
        self.setting(
            b,
            0.,
            A::Smart,
            l.t("智能断句", "Smart segmentation", "Умное деление на фразы"),
            true,
        );
        self.setting(
            b,
            52.,
            A::Pretranslate,
            l.t(
                "提前准备翻译",
                "Prepare translation early",
                "Готовить перевод заранее",
            ),
            true,
        );
        self.note(l.t(
            "以上两项在下次开始监听时生效。",
            "These two changes apply on the next start.",
            "Оба изменения действуют со следующего запуска.",
        ));
        let b = self.card(132.);
        for (i, (name, model)) in [
            (
                l.t("语音检测", "Voice activity", "Детектор речи"),
                "Silero VAD 6.2.1",
            ),
            (
                l.t("俄语识别", "Recognition", "Распознавание"),
                "GigaAM-v4 RNNT  ·  FP32",
            ),
            (
                l.t("中文翻译", "Translation", "Перевод"),
                "Hy-MT3-1.8B  ·  Q8_0",
            ),
        ]
        .iter()
        .enumerate()
        {
            let row = self.row(b, i as f32 * 44., 44., name, 232., true);
            s.text(
                r(row.right() - 256., row.y, 236., 44.),
                model,
                Font::ui(15, false),
                self.p.muted,
                2,
            );
        }
    }
    pub(super) fn files(&mut self) {
        let l = self.l;
        let m = self.m;
        let s = self.s;
        self.section(l.t("字幕存档", "Subtitle archive", "Архив субтитров"));
        let b = self.card(96.);
        let pad = vinyl::PAD;
        let inset = vinyl::INNER;
        let gap = vinyl::INNER;
        let button_h = vinyl::HEADER_HEIGHT;
        let label = l.t("打开字幕目录", "Open folder", "Открыть папку");
        self.button(
            r(b.right() - inset - 155., b.y + inset, 155., button_h),
            A::OpenSrt,
            label,
            Icon::Folder,
            true,
        );
        self.txt(
            r(b.x + pad, b.y + inset, b.w - 205., button_h),
            l.t(
                "双语 SRT 及俄文原稿",
                "Bilingual and Russian SRT",
                "Перевод и оригинал SRT",
            ),
            15,
            true,
            self.p.text,
            0,
        );
        self.txt(
            r(b.x + pad, b.y + 55., b.w - 2. * pad, 30.),
            &m.folder,
            14,
            false,
            self.p.muted,
            0,
        );
        self.section(l.t("运行诊断", "Diagnostics", "Диагностика"));
        let b = self.card(162.);
        let values = [
            (m.stats.confirmed, l.t("俄文确认", "Confirmed", "Фразы")),
            (
                m.stats.translated,
                l.t("完成翻译", "Translated", "Переводы"),
            ),
            (m.stats.hits, l.t("预译复用", "Draft hits", "Готовые")),
            (
                m.stats.failed + m.stats.skipped + m.skip,
                l.t("异常与跳过", "Errors / skips", "Ошибки"),
            ),
        ];
        for (i, (n, title)) in values.into_iter().enumerate() {
            let w = b.w / 4.;
            let x = b.x + w * i as f32;
            if i != 0 {
                s.rect(r(x, b.y + 18., 1., 46.), self.p.line);
            }
            s.text(
                r(x, b.y + 11., w, 32.),
                &n.to_string(),
                Font::ui(22, true),
                if i == 3 && n > 0 {
                    self.p.warn
                } else {
                    self.p.text
                },
                1,
            );
            self.txt(r(x, b.y + 42., w, 22.), title, 14, false, self.p.muted, 1);
        }
        let x = b.x + inset;
        let w = (b.w - 2. * inset - gap) * 0.5;
        let caption = if m.export {
            l.t("正在导出…", "Exporting…", "Экспорт…")
        } else {
            l.t(
                "导出今日日志 (ZIP)",
                "Export today’s logs (ZIP)",
                "Архив за сегодня (ZIP)",
            )
        };
        self.button(
            r(x, b.y + 78., w, button_h),
            A::Export,
            caption,
            Icon::Download,
            !m.export,
        );
        self.button(
            r(x + w + gap, b.y + 78., w, button_h),
            A::OpenLog,
            l.t("打开日志目录", "Open logs", "Открыть журналы"),
            Icon::Folder,
            true,
        );
        self.txt(
            r(b.x + pad, b.y + 124., b.w - 2. * pad, 31.),
            l.t(
                "ZIP 含今天的日志与字幕，按录音分组，保存在下载目录。",
                "ZIP includes today’s logs and subtitles, grouped by recording.",
                "Архив журналов и субтитров по записям появится в «Загрузки».",
            ),
            14,
            false,
            self.p.muted,
            0,
        );
        self.section(l.t("离线组件", "Offline components", "Локальные компоненты"));
        let b = self.card(2. * (inset + button_h) + gap);
        let label = if m.verify {
            l.t("正在校验…", "Verifying…", "Проверка…")
        } else {
            l.t("重新校验", "Verify", "Проверить")
        };
        self.button(
            r(x, b.y + inset, w, button_h),
            A::Verify,
            label,
            Icon::Check,
            !m.verify,
        );
        self.button(
            r(x + w + gap, b.y + inset, w, button_h),
            A::OpenModels,
            l.t("打开模型目录", "Model folder", "Папка моделей"),
            Icon::Folder,
            true,
        );
        self.button(
            r(x, b.y + inset + button_h + gap, 2. * w + gap, button_h),
            A::Help,
            l.t(
                "离线安装说明",
                "Offline setup guide",
                "Установка без интернета",
            ),
            Icon::Help,
            true,
        );
    }
    pub(super) fn keys(&mut self) {
        let l = self.l;
        self.note(l.t(
            "快捷键仅在主窗口处于前台时生效，放映时不会占用翻页键。",
            "Shortcuts apply only while the main window has focus.",
            "Сочетания действуют, только когда главное окно активно.",
        ));
        let rows = [
            (
                l.t(
                    "开始、取消或停止监听",
                    "Start, cancel or stop",
                    "Начать или остановить",
                ),
                "F8 / Ctrl + Space",
            ),
            (action_label(A::Clear, l), "Ctrl + L"),
            (
                l.t(
                    "隐藏或恢复字幕",
                    "Show / hide captions",
                    "Показать / скрыть субтитры",
                ),
                "Ctrl + H",
            ),
            (Page::Style.title(l), "Ctrl + ,"),
            (Page::Keys.title(l), "Ctrl + /"),
            (
                l.t("切换页面", "Switch pages", "Сменить страницу"),
                "Ctrl + Tab",
            ),
            (
                l.t("最小化主窗口", "Minimize controls", "Свернуть окно"),
                "Esc",
            ),
            (l.t("退出程序", "Quit", "Выйти"), "Ctrl + Q"),
        ];
        let step = 48.;
        let b = self.card(step * rows.len() as f32);
        for (i, (title, k)) in rows.iter().enumerate() {
            let row = self.row(b, i as f32 * step, step, title, 174., true);
            let key_font = Font::ui(14, true);
            #[cfg(target_os = "macos")]
            let mac_key = match *k {
                "F8 / Ctrl + Space" => "F8 / ⌘ ↩".to_owned(),
                "Ctrl + H" => "⌘ ⇧ H".to_owned(),
                "Ctrl + Tab" => "⌃ Tab".to_owned(),
                _ => k.replace("Ctrl + ", "⌘ "),
            };
            #[cfg(target_os = "macos")]
            let k = mac_key.as_str();
            let key_width = self.s.measure(key_font, k).ceil() + 20.;
            let (pad, height, radius) = (vinyl::INNER, step - 2. * vinyl::INNER, vinyl::CONTROL);
            let key = r(
                row.right() - pad - key_width,
                row.cy() - height / 2.,
                key_width,
                height,
            );
            self.s.round(key, radius, self.p.raised);
            self.s
                .border(key.inset(0.5), radius - 0.5, 1., self.p.border);
            self.s.text(key, k, key_font, self.p.text, 1);
        }
        self.button(
            r(self.x + self.cw - 146., self.y, 146., vinyl::HEADER_HEIGHT),
            A::Quit,
            l.t("退出程序", "Quit", "Выйти"),
            Icon::Exit,
            true,
        );
        self.y += 48.;
    }
}
