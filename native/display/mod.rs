//! Static target pages and a separately moving Russian row. The application
//! advances this clock even while the control window is iconic.
pub(crate) mod pages;
use crate::speech::Speech;
pub use pages::paginate;
use pages::{Page, opening, units};
use std::collections::{BTreeMap, VecDeque};
#[derive(Default, Clone, Debug, PartialEq)]
pub struct Frame {
    pub index: usize,
    pub ru: String,
    pub lines: Vec<String>,
    pub full: Vec<String>,
    pub anchor: bool,
}
#[derive(Clone)]
struct Entry {
    index: usize,
    ru: String,
    zh: String,
    received: f64,
    latency: f64,
}
#[derive(Default)]
struct Showing {
    entry: Option<Entry>,
    pages: Vec<Page>,
    page: usize,
    // The original first character of the last real page turn. Reflow must
    // not step backwards on each intermediate width during a drag.
    page_anchor: usize,
    opening: usize,
    anchor: bool,
    retained: f64,
    started: f64,
    load: f64,
}
impl Showing {
    fn text(&self) -> String {
        self.pages
            .get(self.page)
            .map(|p| {
                p.lines
                    .join("")
                    .chars()
                    .take(if self.opening > 0 {
                        self.opening
                    } else {
                        usize::MAX
                    })
                    .collect()
            })
            .unwrap_or_default()
    }
    fn more(&self) -> bool {
        self.page + 1 < self.pages.len()
    }
    fn budget(&mut self, now: f64, retained: &str, since: f64) {
        let s = self.text();
        self.started = now;
        self.load = units(&s);
        if !retained.is_empty() && s == retained {
            self.started = since;
            self.retained = 0.;
        } else if s.starts_with(retained) {
            self.retained = units(retained).min(15. * (now - since).max(0.));
        } else {
            self.retained = 0.;
        }
    }
}
#[derive(Clone, Copy)]
pub struct Layout<'a> {
    pub width: i32,
    pub rows: usize,
    pub measure: &'a dyn Fn(&str) -> i32,
}
pub struct Reading {
    current: Showing,
    lead: Option<Entry>,
    clause: Option<(usize, String)>,
    pending: VecDeque<Entry>,
    waiting: BTreeMap<usize, String>,
    rate: f64,
    last_source: usize,
    last_final: usize,
    pub skipped: usize,
    cleared: usize,
    preview: String,
    source: String,
}
impl Default for Reading {
    fn default() -> Self {
        Self {
            current: Showing::default(),
            lead: None,
            clause: None,
            pending: VecDeque::new(),
            waiting: BTreeMap::new(),
            rate: 4.,
            last_source: 0,
            last_final: 0,
            skipped: 0,
            cleared: 0,
            preview: String::new(),
            source: String::new(),
        }
    }
}
impl Reading {
    pub fn clear(&mut self) {
        *self = Self {
            last_source: self.last_source,
            last_final: self.last_final,
            cleared: self.last_source,
            ..Self::default()
        };
    }
    pub fn preview(&mut self, s: String) {
        self.preview = s;
    }
    pub fn confirm(&mut self, i: usize, cue: &Speech) {
        if i <= self.last_source {
            return;
        }
        self.last_source = i;
        self.source = cue.ru.clone();
        self.preview = cue.preview.clone();
        if self.waiting.len() >= 24 {
            self.waiting.pop_first();
        }
        self.waiting.insert(i, cue.ru.clone());
    }
    pub fn clause(&mut self, i: usize, s: String) {
        if !s.is_empty()
            && i > self.cleared.max(self.last_final)
            && self.waiting.keys().next() == Some(&i)
        {
            self.clause = Some((i, s));
        }
    }
    pub fn miss(&mut self, i: usize) {
        self.waiting.remove(&i);
        if self.lead.as_ref().is_some_and(|e| e.index == i) {
            self.lead = None;
        }
        if self.clause.as_ref().is_some_and(|(k, _)| *k == i) {
            self.clause = None;
        }
    }
    pub fn finish(&mut self) {
        self.waiting.clear();
        self.clause = None;
        if self.pending.is_empty() {
            self.lead = None;
        }
    }
    pub fn add(&mut self, i: usize, cue: &Speech, zh: &str, latency: f64, now: f64) {
        if i <= self.last_final {
            return;
        }
        self.last_final = i;
        if i <= self.cleared {
            return;
        }
        self.confirm(i, cue);
        self.waiting.retain(|k, _| *k > i);
        let zh = zh.split_whitespace().collect::<Vec<_>>().join(" ");
        let duration = cue.end.saturating_sub(cue.start) as f64 / 16000.;
        if duration > 0. {
            let words = cue.ru.split_whitespace().count() as f64;
            let load = if words > 0. {
                0.65 * units(&zh) + 0.35 * 2.5 * words
            } else {
                units(&zh)
            };
            self.rate += (1. - (-duration.min(6.) / 19.).exp())
                * ((load / duration).clamp(2., 8.) - self.rate);
        }
        let active = usize::from(
            self.lead
                .as_ref()
                .is_some_and(|e| self.pending.front().is_some_and(|p| p.index == e.index)),
        );
        while self.pending.len() - active >= 24
            || self.pending.len() - active >= 12 && now - self.pending[active].received >= 25.
        {
            self.pending.remove(active);
            self.skipped += 1;
        }
        self.pending.push_back(Entry {
            index: i,
            ru: cue.ru.clone(),
            zh,
            received: now,
            latency,
        });
    }
    fn pace(&self) -> f64 {
        (4. / self.rate).powf(0.4)
    }
    fn hold(&self, now: f64) -> f64 {
        let s = &self.current;
        let more = s.more();
        let wait = self
            .pending
            .front()
            .map_or(0., |p| (now - p.received).max(0.));
        let extra = self.pending.len().saturating_sub(1) as f64;
        let mut pressure = (wait / if more { 0.6 } else { 1.15 } + 0.5 * extra).min(1.);
        let remaining = s.load - s.retained;
        let mut floor = (remaining / 15.).max(1.5);
        let mut preferred =
            (0.2 + remaining / 10.).max((0.2 + remaining / 6.).min(2.2)) * self.pace();
        if s.retained > 0. {
            let settle = (0.5 + s.load / 10.)
                .min(1.65 + self.pace())
                .min(0.8 + remaining / 7.);
            floor = floor.max(settle - 0.35 * (wait - 1.).max(0.) - 0.2 * extra);
        }
        if more && let Some(e) = &s.entry {
            pressure = (pressure + (s.started - e.received).max(0.) / 2.).min(1.);
            preferred = (0.15 + s.load / 10. * self.pace())
                .max((2.25 * self.pace()).min(0.6 + s.load / 8.5));
        }
        floor + (preferred - floor).max(0.) * (1. - pressure)
    }
    fn due(&self, now: f64) -> bool {
        self.current.entry.is_none() || now - self.current.started >= self.hold(now)
    }
    fn expansion_due(&self, now: f64, lead: Option<&Entry>) -> bool {
        let early = lead.is_some();
        let busy = self.pending.len() > usize::from(early) || !self.waiting.is_empty();
        let (since, delay, budget, received) = if let Some(e) = lead {
            (
                e.received,
                (0.45 + units(&e.zh) / 18.).min(1.25) * self.pace(),
                0.55,
                self.pending[0].received,
            )
        } else {
            let s = &self.current;
            let e = s.entry.as_ref().unwrap();
            (
                s.started,
                ((0.4 + s.load / 9.) * self.pace()).min(2.25),
                (2.35 - e.latency).max(0.85),
                e.received,
            )
        };
        now - since >= 0.55 && (busy || now - since >= delay || now - received >= budget)
    }
    pub fn reflow(&mut self, layout: Layout, now: f64) {
        let s = &mut self.current;
        if let Some(e) = &s.entry {
            let before = s.text();
            let anchor = s.page_anchor;
            s.pages = paginate(&e.zh, layout.width, layout.rows, layout.measure);
            s.page = s
                .pages
                .iter()
                .position(|p| p.end > anchor)
                .unwrap_or_default();
            if s.pages.len() != 1 {
                s.opening = 0;
            }
            if s.text() != before {
                s.budget(now, "", now);
            }
        }
        if self
            .lead
            .as_ref()
            .is_some_and(|e| (layout.measure)(&e.zh) > layout.width)
        {
            self.lead = None;
        }
    }
    pub fn tick(&mut self, now: f64, layout: Layout) {
        if let Some((i, text)) = self.clause.take()
            && self.lead.is_none()
            && self.pending.is_empty()
            && !self.current.more()
            && self.current.opening == 0
            && self.due(now)
            && let Some(ru) = self.waiting.get(&i)
            && (layout.measure)(&text) * 2 <= layout.width
        {
            let estimate =
                (2.5 * ru.split_whitespace().count() as f64).round_ties_even() as usize + 2;
            let n = estimate.max(units(&text).round_ties_even() as usize + 5);
            if layout.rows == 2
                || n <= 100 && (layout.measure)(&"字".repeat(n)) * 5 <= layout.width * 4
            {
                self.lead = Some(Entry {
                    index: i,
                    ru: ru.clone(),
                    zh: text,
                    received: now,
                    latency: 0.,
                });
            }
        }
        if self.current.opening > 0 {
            if self.expansion_due(now, None) {
                let s = &mut self.current;
                let retained = s.text();
                s.opening = 0;
                s.budget(now, &retained, s.started);
            }
            return;
        }
        if self.current.more() {
            if self.due(now) {
                self.current.page += 1;
                self.current.page_anchor = self.current.pages[self.current.page].start;
                self.current.budget(now, "", now);
            }
            return;
        }
        if self.pending.is_empty() || self.lead.is_none() && !self.due(now) {
            return;
        }
        let expand = self
            .lead
            .as_ref()
            .filter(|e| e.index == self.pending[0].index && self.pending[0].zh.starts_with(&e.zh));
        if expand.is_some() && !self.expansion_due(now, expand) {
            return;
        }
        let early = expand.cloned();
        let lead = self.lead.take();
        let e = self.pending.pop_front().unwrap();
        let pages = paginate(&e.zh, layout.width, layout.rows, layout.measure);
        let opening = if lead.is_none()
            && self.pending.is_empty()
            && self.waiting.is_empty()
            && now - e.received < 0.5
            && e.latency < 4.
            && pages.len() == 1
        {
            opening(&e.zh, 14. + self.rate - 4.)
        } else {
            0
        };
        let mut s = Showing {
            entry: Some(e),
            pages,
            opening,
            anchor: early.is_some(),
            ..Showing::default()
        };
        s.budget(
            now,
            early.as_ref().map_or("", |e| e.zh.as_str()),
            early.as_ref().map_or(now, |e| e.received),
        );
        self.current = s;
    }
    pub fn frame(&self) -> Frame {
        if let Some(e) = &self.lead {
            return Frame {
                index: e.index,
                ru: e.ru.clone(),
                lines: vec![e.zh.clone()],
                full: vec![e.zh.clone()],
                anchor: true,
            };
        }
        let s = &self.current;
        if let (Some(e), Some(page)) = (&s.entry, s.pages.get(s.page)) {
            let mut lines = page.lines.clone();
            if s.opening > 0 {
                let mut left = s.opening;
                for line in &mut lines {
                    *line = line.chars().take(left).collect();
                    left -= line.chars().count();
                }
            }
            return Frame {
                index: e.index,
                ru: e.ru.clone(),
                lines,
                full: page.lines.clone(),
                anchor: s.anchor && s.page == 0,
            };
        }
        Frame {
            ru: if self.preview.is_empty() {
                self.source.clone()
            } else {
                self.preview.clone()
            },
            ..Frame::default()
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    fn layout() -> Layout<'static> {
        Layout {
            width: 20,
            rows: 1,
            measure: &|s| s.chars().count() as i32,
        }
    }
    fn cue(s: &str) -> Speech {
        Speech {
            ru: s.into(),
            start: 0,
            end: 16000,
            forced: false,
            joins_next: false,
            preview: String::new(),
        }
    }
    #[test]
    fn pause_stop_and_clear() {
        let mut q = Reading::default();
        let c = cue("один");
        q.add(1, &c, "第一句", 0., 0.);
        q.tick(0., layout());
        q.confirm(2, &cue("два"));
        q.preview("три".into());
        assert_eq!(q.frame().ru, "один");
        q.finish();
        q.tick(300., layout());
        assert_eq!(q.frame().lines, ["第一句"]);
        q.clear();
        q.add(2, &c, "迟到", 0., 301.);
        q.tick(305., layout());
        assert!(q.frame().lines.is_empty());
    }
    #[test]
    fn clause_holds_and_pins() {
        let mut q = Reading::default();
        let c = cue("первый пример");
        q.confirm(1, &c);
        q.clause(1, "第一步，".into());
        q.tick(0., layout());
        q.add(1, &c, "第一步，完成。", 0., 0.05);
        q.tick(0.3, layout());
        assert_eq!(q.frame().lines, ["第一步，"]);
        q.tick(1., layout());
        assert!(q.frame().anchor);
        assert_eq!(q.frame().lines, ["第一步，完成。"]);
    }
    #[test]
    fn same_poll_no_double_paint() {
        let mut q = Reading::default();
        let c = cue("один");
        q.confirm(1, &c);
        q.clause(1, "内容，".into());
        q.add(1, &c, "内容，完成。", 0., 0.);
        q.tick(0., layout());
        assert_eq!(q.frame().lines, ["内容，完成。"]);
        assert!(!q.frame().anchor);
    }
    #[test]
    fn minimum_and_overload() {
        let mut q = Reading::default();
        let c = cue("пример");
        q.add(1, &c, "第一条", 0., 0.);
        q.tick(0., layout());
        for i in 2..=30 {
            q.add(i, &c, "更多", 0., 0.);
        }
        assert_eq!(q.skipped, 5);
        q.tick(1.499, layout());
        assert_eq!(q.frame().index, 1);
        q.tick(1.51, layout());
        assert_eq!(q.frame().index, 7);
    }
    #[test]
    fn continuous_resizing_does_not_walk_back_to_the_first_page() {
        let mut q = Reading::default();
        let initial = Layout {
            width: 8,
            ..layout()
        };
        let source = "ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890";
        q.add(1, &cue("пример"), source, 0., 0.);
        q.tick(0., initial);
        q.tick(8., initial);
        q.tick(16., initial);
        assert_eq!(q.current.page, 2);
        let before = q.frame();
        for w in [9, 10, 13, 14, 16, 38, 18, 14, 9, 8] {
            q.reflow(
                Layout {
                    width: w,
                    ..initial
                },
                16.1,
            );
        }
        assert_eq!(q.frame(), before);
        assert_eq!(q.current.page, 2);
        q.tick(20., initial);
        assert_eq!(q.current.page, 3);
    }
}
