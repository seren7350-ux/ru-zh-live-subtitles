//! Page boundaries use scalar offsets. Protected ranges and ICU word
//! boundaries are mapped once from their native UTF-8 and UTF-16 offsets.
use std::{collections::HashSet, ffi::c_void, sync::LazyLock};
use unicode_width::UnicodeWidthChar;

const OPEN: &str = "（【《「『“‘([{«";
const CLOSE: &str = "。，、：；？！…）】》」』”’.,!?;:%)]}»";
const BRACKETS: &str = "）】》」』”’)]}»";
const BREAKS: &[&str] = &[
    "然后",
    "接着",
    "最后",
    "所以",
    "因此",
    "但是",
    "而且",
    "以及",
    "或者",
    "于是",
    "如果",
    "那么",
    "例如",
    "也就是",
    "并且",
    "我们",
    "其中",
    "同时",
];
static PROTECTED: LazyLock<fancy_regex::Regex> =
    LazyLock::new(|| fancy_regex::Regex::new(include_str!("nonbreak.regex").trim()).unwrap());
static QUALIFIED: LazyLock<regex::Regex> = LazyLock::new(|| {
    regex::Regex::new(
        r"除非|前提是|仅当|否则|而非|并非|而不|而是|只有|[，,]\s*(?:但|然而|如果|若|只要|并不)",
    )
    .unwrap()
});

type Open = unsafe extern "C" fn(i32, *const i8, *const u16, i32, *mut i32) -> *mut c_void;
type Next = unsafe extern "C" fn(*mut c_void) -> i32;
type Close = unsafe extern "C" fn(*mut c_void);
fn boundaries(text: &str) -> Option<HashSet<usize>> {
    #[cfg(windows)]
    use libloading::os::windows::Library;
    #[cfg(target_os = "macos")]
    static ICU: LazyLock<Option<libloading::Library>> = LazyLock::new(|| {
        // SAFETY: a system library in the macOS shared cache. No working-directory search.
        unsafe { libloading::Library::new("/usr/lib/libicucore.A.dylib").ok() }
    });
    #[cfg(windows)]
    // SAFETY: ICU comes exclusively from System32. The character buffer and
    // the DLL live longer than the local, unshared break iterator.
    static ICU: LazyLock<Option<Library>> =
        LazyLock::new(|| unsafe { Library::load_with_flags("icu.dll", 0x800).ok() });
    let icu = ICU.as_ref()?;
    let data = text.encode_utf16().collect::<Vec<_>>();
    unsafe {
        let open = icu.get::<Open>(b"ubrk_open").ok()?;
        let next = icu.get::<Next>(b"ubrk_next").ok()?;
        let close = icu.get::<Close>(b"ubrk_close").ok()?;
        let mut err = 0;
        let it = open(
            1,
            c"zh".as_ptr(),
            data.as_ptr(),
            data.len() as i32,
            &mut err,
        );
        if it.is_null() {
            return None;
        }
        let mut words = HashSet::new();
        if err <= 0 {
            let mut at = next(it);
            let mut n = 0;
            for (i, c) in text.chars().enumerate() {
                n += c.len_utf16() as i32;
                if n == at {
                    words.insert(i + 1);
                    at = next(it);
                }
            }
        }
        close(it);
        words.contains(&text.chars().count()).then_some(words)
    }
}
pub fn units(text: &str) -> f64 {
    text.chars().map(unit).sum()
}
fn unit(c: char) -> f64 {
    if c.is_whitespace() {
        0.
    } else if c.width() == Some(2) {
        1.
    } else {
        0.5
    }
}

struct Text<'a> {
    s: &'a str,
    c: Vec<char>,
    pos: Vec<usize>,
    blocked: Vec<bool>,
    words: Option<HashSet<usize>>,
    units: Vec<f64>,
}
impl<'a> Text<'a> {
    fn new(s: &'a str) -> Self {
        let c = s.chars().collect::<Vec<_>>();
        let pos = s
            .char_indices()
            .map(|(i, _)| i)
            .chain([s.len()])
            .collect::<Vec<_>>();
        let mut blocked = vec![false; c.len() + 1];
        for span in PROTECTED.find_iter(s).flatten() {
            let start = pos.binary_search(&span.start()).unwrap();
            let end = pos.binary_search(&span.end()).unwrap();
            if end > start {
                blocked[start + 1..end].fill(true);
            }
        }
        for k in 1..c.len() {
            if CLOSE.contains(c[k])
                || c[k].is_whitespace()
                || OPEN.contains(c[k - 1])
                || c[k].width() == Some(0)
            {
                blocked[k] = true;
            }
        }
        let mut units = vec![0.];
        for &ch in &c {
            units.push(*units.last().unwrap() + unit(ch));
        }
        let words = if c.iter().any(|x| ('\u{3400}'..='\u{9fff}').contains(x)) {
            boundaries(s)
        } else {
            None
        };
        Self {
            s,
            c,
            pos,
            blocked,
            words,
            units,
        }
    }
    fn piece(&self, i: usize, j: usize) -> &str {
        &self.s[self.pos[i]..self.pos[j]]
    }
    fn penalty(&self, k: usize) -> f64 {
        let prev = self.c[k - 1];
        if "。！？；!?;".contains(prev) {
            0.
        } else if "，：,:".contains(prev) {
            0.04
        } else if BRACKETS.contains(prev) {
            0.07
        } else if prev.is_whitespace()
            || BREAKS.iter().any(|s| self.s[self.pos[k]..].starts_with(s))
        {
            0.10
        } else if prev == '、' {
            0.12
        } else if self.words.as_ref().is_some_and(|words| !words.contains(&k)) {
            0.50
        } else if "最第每".contains(prev) || "的了".contains(self.c[k]) {
            0.36
        } else {
            0.24
        }
    }
    fn score(&self, k: usize, a: usize, b: usize) -> f64 {
        let u = &self.units;
        self.penalty(k) + 1.15 * (2. * u[k] - u[a] - u[b]).abs() / (u[b] - u[a]).max(1.)
    }
}
pub fn opening(text: &str, target: f64) -> usize {
    let total = units(text);
    if target <= 0. || total < 1.6 * target || QUALIFIED.is_match(text) {
        return 0;
    }
    let t = Text::new(text);
    let mut best = (total / target - 1.).powi(2);
    let (mut cut, mut depth, mut quote) = (0, 0usize, false);
    for k in 1..t.c.len() {
        let ch = t.c[k - 1];
        let left = t.units[k];
        let right = total - left;
        if ch == '"' {
            quote = !quote;
        } else if OPEN.contains(ch) {
            depth += 1;
        } else if BRACKETS.contains(ch) {
            depth = depth.saturating_sub(1);
        }
        if quote || depth > 0 || t.blocked[k] || left.min(right) < 7f64.max(0.28 * total) {
            continue;
        }
        let penalty = t.penalty(k);
        if penalty > 0.24
            || penalty == 0.24 && t.words.is_none()
            || "的和与或不没第最把是将被在从向每".contains(ch)
            || "的了着过".contains(t.c[k])
        {
            continue;
        }
        let cost =
            (left / target - 1.).powi(2) + (right / target - 1.).powi(2) + 0.48 + 3. * penalty;
        if cost < best {
            best = cost;
            cut = k;
        }
    }
    cut
}
#[derive(Clone, Debug, Default)]
pub struct Page {
    pub start: usize,
    pub end: usize,
    pub lines: Vec<String>,
}
pub fn paginate(text: &str, width: i32, rows: usize, measure: &dyn Fn(&str) -> i32) -> Vec<Page> {
    if text.is_empty() || width <= 0 {
        return vec![];
    }
    let n = text.chars().count();
    if measure(text) <= width {
        return vec![Page {
            start: 0,
            end: n,
            lines: vec![text.to_owned()],
        }];
    }
    let t = Text::new(text);
    let farthest = |a: usize| {
        let (mut l, mut r) = (a + 1, a + 2);
        while r <= n && measure(t.piece(a, r)) <= width {
            l = r;
            r = a + 2 * (r - a);
        }
        r = r.min(n + 1);
        while l + 1 < r {
            let k = (l + r) / 2;
            if measure(t.piece(a, k)) <= width {
                l = k;
            } else {
                r = k;
            }
        }
        l
    };
    let wrap = |origin: usize, stop: usize| {
        let mut a = origin;
        let mut lines = Vec::new();
        for row in 0..rows {
            let limit = stop.min(farthest(a));
            let mut end = limit;
            if limit < stop {
                let last = rows == 2 && row == 0 && farthest(limit) >= stop;
                let mut choices: Vec<_> = (a + 1..=limit)
                    .filter(|k| !t.blocked[*k])
                    .map(|k| {
                        let cost = t.penalty(k)
                            + if last {
                                0.70 * (2 * k).abs_diff(origin + stop) as f64
                                    / (stop - origin) as f64
                            } else {
                                (limit - k) as f64 / (limit - a) as f64
                            };
                        (cost, k)
                    })
                    .collect();
                choices.sort_by(|a, b| a.0.total_cmp(&b.0));
                if let Some(&(_, k)) = choices.first() {
                    end = if last {
                        choices
                            .iter()
                            .map(|x| x.1)
                            .find(|&pos| measure(t.piece(pos, stop)) <= width)
                            .unwrap_or(k)
                    } else {
                        k
                    };
                }
            }
            lines.push(t.piece(a, end).to_string());
            a = end;
            if a == stop {
                break;
            }
        }
        Page {
            start: origin,
            end: a,
            lines,
        }
    };
    let mut pages = vec![];
    let mut a = 0;
    while a < n {
        let p = wrap(a, n);
        a = p.end;
        pages.push(p);
    }
    if rows == 1 && pages.len() > 2 {
        let mut packed = Vec::new();
        let mut a = 0;
        while a < n && packed.len() + 1 < pages.len() {
            let Some(end) = (a + 1..=farthest(a))
                .rev()
                .find(|&k| k == n || !t.blocked[k] && t.penalty(k) <= 0.24)
            else {
                break;
            };
            packed.push(Page {
                start: a,
                end,
                lines: vec![t.piece(a, end).into()],
            });
            a = end;
        }
        if a == n {
            pages = packed;
        }
    }
    for i in (1..pages.len()).rev() {
        let (a, mid, b) = (pages[i - 1].start, pages[i - 1].end, pages[i].end);
        let old = t.score(mid, a, b);
        let p = t.penalty(mid);
        if p == 0. || p <= 0.07 && old <= 0.4 {
            continue;
        }
        let mut candidates = (a + 1..b)
            .filter(|&k| !t.blocked[k] && t.penalty(k) <= 0.24)
            .map(|k| (t.score(k, a, b), k))
            .collect::<Vec<_>>();
        candidates.sort_by(|a, b| a.0.total_cmp(&b.0));
        for (score, k) in candidates {
            if score >= old {
                break;
            }
            let right = wrap(k, b);
            if right.end != b {
                continue;
            }
            let left = wrap(a, k);
            if left.end == k {
                pages[i - 1] = left;
                pages[i] = right;
                break;
            }
        }
    }
    pages
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn intact() {
        for s in [
            "设 x ≥ 3.5 kg，先创建数据库管理系统。",
            "首先使用 LEFT JOIN 查询所有集合，再按主键排列。",
            "测试😀符号，P(A) = 0.32，再继续。",
            "abcde",
        ] {
            for width in 1..=24 {
                for n in 1..=2 {
                    let p = paginate(s, width, n, &|s| s.chars().count() as i32);
                    assert!(p.iter().all(|p| p.lines.len() <= n
                        && p.lines.iter().all(|v| v.chars().count() <= width as usize)));
                    assert_eq!(p.iter().map(|p| p.lines.join("")).collect::<String>(), s);
                }
            }
        }
    }
    #[test]
    fn protects_terms() {
        let t = Text::new("检查外键并应用 LEFT JOIN，最后将值设置为 2.35 kg。");
        for part in ["外键", "LEFT JOIN", "2.35 kg"] {
            let k = t.s[..t.s.find(part).unwrap()].chars().count();
            assert!(
                t.blocked[k + 1..k + part.chars().count()]
                    .iter()
                    .all(|b| *b)
            );
        }
        assert_eq!(
            opening(
                "仅当我们完成这两个步骤以后，才可以保证数据库的完整性。",
                12.
            ),
            0
        );
    }
}
