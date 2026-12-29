//! Preserve clauses, incomplete conditions and glossary phrases at RNNT packet boundaries.
use super::{Word, lexicon::*};
use std::collections::{HashMap, HashSet};
type Tokens<'a> = &'a [&'a str];
fn key(s: &str) -> String {
    s.trim_matches(|c| "«»\"“”()[]—:;,!?….".contains(c))
        .to_lowercase()
        .replace('ё', "е")
}
fn trim(s: &str) -> &str {
    s.trim_end_matches(['»', '”', '"', ')'])
}
fn pred(s: &str) -> bool {
    PREDICATES.contains(&s) || FINITE.is_match(s)
}
fn verb(s: &str) -> bool {
    pred(s) || PAST.is_match(s)
}
fn len(s: &str) -> usize {
    s.chars().count()
}
fn letter(s: &str) -> bool {
    !s.is_empty() && s.chars().all(char::is_alphabetic)
}
fn upper(s: &str) -> bool {
    s.starts_with(char::is_uppercase)
}
fn title(s: &str) -> bool {
    upper(s) && !s.chars().skip(1).any(char::is_uppercase)
}
fn comma(w: &Word) -> bool {
    w.text.ends_with(',')
}
fn mark(w: &Word) -> bool {
    w.text.ends_with([',', ';', ':'])
}
fn keys(words: &[Word]) -> Vec<String> {
    words.iter().map(|w| key(&w.text)).collect()
}
fn refs(keys: &[String]) -> Vec<&str> {
    keys.iter().map(String::as_str).collect()
}

pub fn unfinished(text: &str) -> bool {
    let mut start = false;
    for w in text.split_whitespace() {
        if trim(w).ends_with(['.', '?', '!', ';']) || key(w) == "то" {
            start = false;
        } else if key(w) == "если" {
            start = true;
        }
    }
    start
}
pub fn examples(text: &str) -> bool {
    let v: Vec<_> = text.split_whitespace().map(key).collect();
    examples_end(&refs(&v))
}
fn examples_end(t: Tokens) -> bool {
    matches!(
        t,
        [
            ..,
            "того" | "этого" | "такого" | "подобного",
            "типа" | "вида" | "рода"
        ]
    )
}
fn repeats(w: &[Word], i: usize) -> bool {
    i >= 2
        && w.len() >= i + 2
        && (i - 2..i).all(|j| {
            let a = &w[j].text;
            let b = &w[j + 2].text;
            title(a) && title(b) && len(a) >= 4 && a.chars().take(4).eq(b.chars().take(4))
        })
}
fn clause(w: &[Word], t: Tokens, i: usize, d: f64, gap: f64, observed: f64) -> bool {
    if i < 4 || d < 2. {
        return false;
    }
    let (last, next) = (t[i - 1], t[i]);
    let colon = w[i - 1].text.ends_with(':');
    let rest = &t[i..];
    if i >= 6 && colon && next == "что" && rest.len() > 1 && observed >= 3. {
        return true;
    }
    if d >= 2.2
        && w[i].text.starts_with(['"', '«', '“'])
        && w[i].text.chars().nth(1).is_some_and(char::is_uppercase)
    {
        return observed >= 4.5 || colon;
    }
    if observed < 5. && !(observed >= 4.5 && comma(&w[i - 1])) {
        return false;
    }
    if i >= 6
        && d >= 3.5
        && RESTARTS.iter().any(|phrase| {
            let parts: Vec<_> = phrase.split_whitespace().collect();
            rest.starts_with(&parts) && rest.get(parts.len()).is_some_and(|v| SUBJECTS.contains(v))
        })
    {
        return true;
    }
    if comma(&w[i - 1]) {
        if next == "что" {
            return matches!(last, "ясно" | "понятно" | "известно" | "видно" | "очевидно")
                && rest.len() > 1
                && w[i + 1].start - w[i].end >= 0.55;
        }
        if d >= 2.2
            && (matches!(next, "поскольку" | "хотя" | "ибо") || rest.starts_with(&["то", "есть"]))
        {
            return true;
        }
        if d < 3. {
            return false;
        }
        if ASIDES.contains(&next) && comma(&w[i]) || repeats(w, i) {
            return true;
        }
        if d >= 4.
            && matches!(rest, ["как", "обычно" | "всегда" | "правило", ..])
            && comma(&w[i + 1])
        {
            return true;
        }
        if next == "чтобы" && d >= 3.5 && !matches!(last, "того" | "тем") {
            return true;
        }
        if i >= 8 && next == "как" && examples_end(&t[..i]) {
            return true;
        }
        if i >= 6 && next == "или" && t[..i].contains(&"или") {
            return true;
        }
        if i >= 6 && d >= 3.5 && next == "и" && rest.len() >= 3 {
            return last == "тоже" || t[..i].windows(2).any(|v| v == &rest[1..3]);
        }
    }
    d >= 3.5
        && i >= 5
        && gap >= 1.2
        && PAST.is_match(last)
        && matches!(next, "на" | "в")
        && rest.len() > 1
        && TIME_FRAME.is_match(rest[1])
}
fn paired(w: &[Word], t: Tokens, i: usize) -> bool {
    let (left, head) = (&t[..i], t[i]);
    if head == "так" && left.contains(&"как") || head == "тем" && left.contains(&"чем")
    {
        return true;
    }
    if matches!(head, "а" | "и" | "но")
        && comma(&w[i - 1])
        && NUMBER.is_match(left[i - 2])
        && letter(left[i - 1])
        && left[i - 2..].starts_with(&t[i + 1..t.len().min(i + 3)])
    {
        return true;
    }
    for phrase in TEMPORAL {
        let opener: Vec<_> = phrase.split_whitespace().collect();
        if left.starts_with(&opener) && !w[opener.len().min(i - 1)..i - 1].iter().any(comma) {
            return true;
        }
    }
    if head == "а"
        && left.contains(&"не")
        && !t
            .iter()
            .skip(i + 1)
            .take(3)
            .any(|s| SUBJECTS.contains(s) || verb(s))
    {
        return true;
    }
    for (j, token) in left.iter().enumerate() {
        if (matches!(*token, "хотя" | "хоть" | "несмотря") || *token == "поскольку" && j < 2)
            && !w[j..i - 1].iter().any(comma)
        {
            return true;
        }
        if left[j..].starts_with(&["не", "только"]) && !left[j + 2..].contains(&"но") {
            return true;
        }
    }
    false
}
fn restart(w: &[Word], t: Tokens, i: usize, d: f64, pause: bool, obs: f64) -> bool {
    if i < 4 || d < 2. || obs < d.max(2.7) {
        return false;
    }
    let (left, last, head) = (&t[..i], t[i - 1], t[i]);
    if head.is_empty()
        || head.starts_with(char::is_numeric)
        || len(last) < 2
        || UNFINISHED.contains(&last)
        || COPULAS.contains(&last)
        || ABBREVIATIONS.contains(&last)
        || SUBJECTS.contains(&last)
        || COPULAS.contains(&head)
        || PARTICIPLE.is_match(head)
        || left[i - 2..].iter().any(|s| matches!(*s, "не" | "ни"))
        || left.iter().map(|s| len(s)).sum::<usize>() < 16
    {
        return false;
    }
    let c = comma(&w[i - 1]);
    if !c && (!pause || d < 2.4) {
        return false;
    }
    let next = t.get(i + 1).copied().unwrap_or("");
    let has_verb = left.iter().any(|s| verb(s));
    let predicate = has_verb || left.contains(&"это");
    if matches!(
        (head, next),
        ("а", "также") | ("но" | "а" | "и", "не") | ("так", "как")
    ) {
        return false;
    }
    if !c {
        if !has_verb {
            return false;
        }
        let start = i + usize::from(matches!(head, "и" | "но" | "а"));
        return start < t.len()
            && (TRANSITIONS.contains(&t[start])
                || SUBJECTS.contains(&t[start]) && start + 1 < t.len() && verb(t[start + 1]));
    }
    if matches!(
        (head, next),
        ("то", "есть")
            | ("так" | "потому", "что")
            | ("другими", "словами")
            | ("таким", "образом")
            | ("как", "правило" | "видим" | "видите")
    ) {
        return predicate || i >= 5;
    }
    if DEPENDENT.contains(&head) {
        return false;
    }
    if head == "и" {
        if COPULAS.contains(&next)
            || left.iter().any(|s| RELATIVE.contains(s)) && !SUBJECTS.contains(&next)
        {
            return false;
        }
        return SUBJECTS.contains(&next)
            || DISCOURSE.contains(&next)
            || next == "это"
            || pred(next);
    }
    if SUBJECTS.contains(&head) {
        return (pause || obs >= 5.) && !next.is_empty() && !OPEN.contains(&next);
    }
    if DISCOURSE.contains(&head) || matches!(head, "а" | "но" | "кроме") {
        if matches!(head, "а" | "но") && obs < 5. && !pause {
            return false;
        }
        return !next.is_empty() || len(head) > 4;
    }
    if matches!(
        head,
        "ну" | "да" | "нет" | "вот" | "так" | "это" | "просто" | "именно" | "правильно"
    ) {
        return !next.is_empty() && has_verb;
    }
    if i < 5 || d < 2.6 || w[i - 3..i - 1].iter().any(comma) {
        return false;
    }
    (pred(head) && (predicate || pause))
        || (predicate
            && !OPEN.contains(&head)
            && !next.is_empty()
            && t.iter().skip(i + 1).take(3).any(|s| pred(s)))
}

#[derive(Copy, Clone)]
pub struct Context<'a> {
    pub elapsed: f64,
    pub observed: f64,
    pub safe_end: usize,
    pub prefix: &'a str,
    pub pauses: &'a [f64],
    pub minimum: f64,
    pub continued: bool,
}
pub struct Rules {
    prefixes: HashMap<String, HashSet<String>>,
    max: usize,
    operands: Vec<Vec<&'static str>>,
}
impl Rules {
    pub fn new(terms: &[String]) -> Self {
        let mut prefixes = HashMap::<String, HashSet<String>>::new();
        let mut max = 0;
        for s in TERMS
            .iter()
            .copied()
            .chain(terms.iter().map(String::as_str))
        {
            let t = s.split_whitespace().map(key).collect::<Vec<_>>();
            for i in 1..t.len() {
                prefixes
                    .entry(t[..i].join(" "))
                    .or_default()
                    .insert(t[i].clone());
                max = max.max(i);
            }
        }
        Self {
            prefixes,
            max,
            operands: OPERANDS
                .iter()
                .map(|s| s.split_whitespace().collect())
                .collect(),
        }
    }
    fn tail(&self, t: Tokens, next: &str) -> usize {
        let Some(&last) = t.last() else { return 0 };
        for n in (1..=self.max.min(t.len())).rev() {
            if self
                .prefixes
                .get(&t[t.len() - n..].join(" "))
                .is_some_and(|v| next.is_empty() || v.contains(next))
            {
                return n;
            }
        }
        if let Some(values) = self.operands.iter().find(|s| t.ends_with(s)) {
            return values.len();
        }
        usize::from(
            OPEN.contains(&last)
                || NUMBER.is_match(last)
                || ADJECTIVE.is_match(last)
                || last.is_empty(),
        )
    }
    pub fn carry(&self, w: &[Word]) -> usize {
        if w.last()
            .is_none_or(|s| trim(&s.text).ends_with(['.', '?', '!', ';']))
        {
            return 0;
        }
        let k = keys(&w[w.len().saturating_sub(6)..]);
        let t = refs(&k);
        let mut n = 0;
        for (i, &s) in t.iter().rev().take(4).enumerate() {
            if s == "то" {
                break;
            }
            if s == "если" {
                n = i + 1;
                break;
            }
        }
        if t.ends_with(&["потому", "что"]) {
            n = n.max(2);
        }
        if matches!(t.last(), Some(&"не" | &"ни")) {
            for i in 1..t.len() {
                if mark(&w[w.len() - i - 1]) {
                    n = n.max(i + usize::from(TRANSITIONS.contains(&t[t.len() - i - 1]) && i < 5));
                    break;
                }
            }
        }
        while n < t.len() {
            let m = self.tail(&t[..t.len() - n], "");
            if m == 0 {
                break;
            }
            n += m;
        }
        n
    }
    pub fn prediction(&self, w: &[Word], paused: bool) -> Option<u8> {
        let text = trim(&w.last()?.text);
        if text.ends_with(['.', '?', '!', '…']) {
            return w.iter().any(|s| !key(&s.text).is_empty()).then_some(1);
        }
        if w.len() < 4 || self.tail(&refs(&keys(w)), "") > 0 {
            return None;
        }
        if text.ends_with([',', ';', ':']) {
            Some(2)
        } else {
            paused.then_some(3)
        }
    }

    pub fn choose(&self, w: &[Word], ctx: Context) -> (usize, bool) {
        let Context {
            elapsed,
            observed: obs,
            safe_end,
            prefix,
            pauses,
            minimum,
            continued,
        } = ctx;
        let k = keys(w);
        let t = refs(&k);
        let lead: Vec<_> = prefix.split_whitespace().map(key).collect();
        let mut full = refs(&lead);
        full.extend_from_slice(&t);
        let mut conditional = full[..lead.len()].contains(&"если");
        let mut best = (f64::NEG_INFINITY, 0);
        let mut alt = 0;
        for i in 1..=w.len() {
            let word = &w[i - 1];
            if (word.end * 16000.).round() as usize > safe_end {
                break;
            }
            let text = trim(&word.text);
            let d = word.end - elapsed;
            let last = t[i - 1];
            if last == "если" {
                conditional = true;
            }
            if d <= 0. || d < minimum {
                continue;
            }
            if text.ends_with(['?', '!']) {
                if t[..i].iter().any(|v| !v.is_empty()) {
                    return (i, false);
                }
                continue;
            }
            let h = t.get(i).copied().unwrap_or("");
            let tail = self.tail(&full[..lead.len() + i], h);
            let c = text.ends_with(',');
            if tail > 0
                && !(tail == 1
                    && last == "так"
                    && c
                    && matches!(h, "а" | "но")
                    && !t[..i].ends_with(&["не", "так"]))
            {
                continue;
            }
            if text.ends_with('.') && text.matches('.').count() == 1 {
                if elapsed > 0.
                    && (2..=3).contains(&i)
                    && d < 3.
                    && matches!(
                        last,
                        "верно"
                            | "правильно"
                            | "хорошо"
                            | "точно"
                            | "отлично"
                            | "ясно"
                            | "понятно"
                    )
                {
                    continue;
                }
                let abbr = len(last) < 2
                    || ABBREVIATIONS.contains(&last)
                    || last.chars().all(char::is_numeric);
                let follows =
                    i < w.len() && !upper(w[i].text.trim_start_matches(['«', '“', '"', '(']));
                if !abbr
                    && h != "то"
                    && ((!conditional && !follows) || (conditional && t[..i].contains(&"то")))
                {
                    return (i, false);
                }
            }
            if i == w.len() || i < 3 {
                continue;
            }
            let next = t.get(i + 1).copied();
            let pair = &t[i..(i + 2).min(t.len())];
            if conditional || continued {
                if c && matches!(h, "то" | "тогда")
                    && next.is_some_and(|v| !matches!(v, "есть" | "что" | "как"))
                    && obs >= 5.
                    && d >= (if continued { 3. } else { 3.8 })
                    && (i + lead.len() >= 8 || i >= 6 && d >= 5.)
                {
                    return (i, false);
                }
                if conditional {
                    continue;
                }
            }
            if t[..i].ends_with(&["то", "есть"]) || paired(w, &t, i) {
                continue;
            }
            let gap = w[i].start - word.end;
            let pause = gap >= 0.4
                || pauses
                    .iter()
                    .any(|&p| p >= word.end - 0.16 && p <= w[i].start + 0.16);
            if alt == 0 && lead.is_empty() && !continued && restart(w, &t, i, d, pause, obs) {
                alt = i;
            }
            let mut candidate = |score: f64| {
                if score >= best.0 {
                    best = (score, i)
                }
            };
            if clause(w, &t, i, d, gap, obs)
                || (!c
                    && pair == ["то", "есть"]
                    && i + 2 < w.len()
                    && !matches!(last, "или" | "что" | "вот")
                    && i >= 6
                    && d >= 3.8
                    && obs >= 5.)
            {
                candidate(2.7);
                continue;
            }
            let colon = text.ends_with([';', ':']);
            if DEPENDENT.contains(&h) && !(h == "если" && colon) && pair != ["то", "есть"]
            {
                if RELATIVE.contains(&h) && next == Some(h) && c && obs >= 5. && i >= 5 && d >= 2. {
                    candidate(1.);
                }
                continue;
            }
            if d < 3.
                && !(d >= 2.5 && colon
                    || d >= 2.4 && i >= 4 && SUBJECTS.contains(&h) && (pause || c))
            {
                continue;
            }
            let transition = TRANSITIONS.contains(&h)
                || matches!(pair, ["потому", "что"] | ["то", "есть"] | ["так", "что"]);
            let starts = transition
                || matches!(h, "но" | "а" | "кроме")
                || h == "и"
                    && next.is_some_and(|v| {
                        TRANSITIONS.contains(&v) || matches!(v, "мы" | "можно" | "я" | "вы")
                    });
            let natural = colon || c && (starts || SUBJECTS.contains(&h) || h == "ну");
            if c && !natural
                && (COPULAS.contains(&h)
                    || PARTICIPLE.is_match(h)
                    || len(last) == 1
                    || w[i.saturating_sub(4)..i - 1].iter().any(comma))
            {
                continue;
            }
            let subject = c
                && SUBJECTS.contains(&h)
                && next.is_some_and(|s| !OPEN.contains(&s))
                && i >= 4
                && d >= 3.5;
            if obs < 5. && !(natural && transition || subject) {
                continue;
            }
            let p = if natural {
                3.
            } else if i >= 6 && d >= 5. && c && letter(h) && !OPEN.contains(&h) {
                2.
            } else if i >= 6 && gap >= 0.6 && SUBJECTS.contains(&h) {
                1.5
            } else if i >= 6 && gap >= 0.8 && d >= 5.5 && COPULAS.contains(&h) {
                1.
            } else if obs >= 8. && i >= 6 {
                if c && (h.is_empty() || !h.chars().all(char::is_numeric))
                    && (pause || matches!(h, "ну" | "да" | "во-первых"))
                {
                    2.
                } else if pause && transition || starts && d >= 6. {
                    1.
                } else {
                    continue;
                }
            } else {
                continue;
            };
            candidate(p - (4.8 - d).abs() * 0.12);
        }
        if best.1 > 0 {
            (best.1, false)
        } else {
            (alt, alt > 0)
        }
    }
    pub fn lookahead(&self, w: &[Word], hint: Word, ctx: Context) -> (usize, bool) {
        let ks = keys(w);
        let t = refs(&ks);
        if w.len() < 4
            || t.contains(&"если")
            || hint.start > ctx.elapsed + ctx.observed
            || !w.iter().any(mark)
        {
            return (0, false);
        }
        let mut more = w.to_vec();
        more.push(hint);
        let (n, joins) = self.choose(&more, ctx);
        if n == 0 || n > w.len() || !mark(&w[n - 1]) {
            return (0, false);
        }
        if n == w.len() {
            let k = key(&more[n].text);
            let s = k.as_str();
            if self.tail(&t, "") > 0
                || len(s) < 2
                || !(DISCOURSE.contains(&s)
                    || SUBJECTS.contains(&s)
                    || matches!(s, "это" | "кроме" | "но" | "если"))
            {
                return (0, false);
            }
        }
        (n, joins)
    }
}

pub fn simple(w: &[Word], elapsed: f64, safe: usize) -> usize {
    for i in (3..w.len()).rev() {
        let last = &w[i - 1];
        if (last.end * 16000.).round() as usize > safe {
            continue;
        }
        let d = last.end - elapsed;
        if d < 1.6 {
            break;
        }
        let text = trim(&last.text);
        let next = w[i].text.trim_start_matches(['«', '“', '"', '(']);
        if text.ends_with(['!', '?']) {
            return i;
        }
        if !(elapsed > 0. && i == 3 && d < 3.)
            && text.ends_with('.')
            && len(text) > 2
            && text.matches('.').count() == 1
            && upper(next)
            && next != "То"
        {
            return i;
        }
        if d < 5.
            || i < 6
            || !text.ends_with([':', ','])
            || w[..i].iter().any(|s| s.text.to_lowercase() == "если")
        {
            continue;
        }
        if text.strip_suffix(':').is_some_and(letter)
            || i + 1 < w.len()
                && (matches!(next, "но" | "поэтому") || next == "потому" && w[i + 1].text == "что")
        {
            return i;
        }
    }
    0
}
