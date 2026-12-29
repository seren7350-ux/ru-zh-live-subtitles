use super::patterns::*;
use anyhow::{Context, Result, bail, ensure};
use serde_json::Value;
use std::io::BufRead;

fn han(c: char) -> bool {
    ('\u{3400}'..='\u{9fff}').contains(&c)
}
pub fn first_clause(text: &str) -> Option<&str> {
    let text = text.trim_start();
    if text.contains(|c| "\0\r\n�“”‘’「」《》〈〉【】（）()[]{}\"<>".contains(c))
    {
        return None;
    }
    for (i, c) in text
        .char_indices()
        .filter(|(_, c)| "，。；！？".contains(*c))
    {
        let end = i + c.len_utf8();
        let start = &text[..i];
        if text[end..].chars().filter(|&c| han(c)).count() < 3 {
            break;
        }
        if start.chars().filter(|&c| han(c)).count() < 6 {
            continue;
        }
        if UNFINISHED.is_match(start)
            || start.contains('、')
            || c == '，' && QUALIFIER.is_match(&text[end..])
        {
            return None;
        }
        return Some(&text[..end]);
    }
    None
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Link {
    pub ru: String,
    pub zh: String,
}
impl Link {
    pub fn accepts(&self, text: &str) -> bool {
        self.ru.split_whitespace().count() >= 4
            && self.ru.chars().count() + text.chars().count() < 240
            && self.zh.chars().count() <= 64
            && self.zh.chars().filter(|&c| han(c)).count() >= 2
            && !self.ru.ends_with(['.', '!', '?', '…'])
            && !self.zh.ends_with(['。', '！', '？', '…'])
            && !INDEPENDENT.is_match(text)
            && !(QUANTITY.is_match(&self.ru) && QUANTITY.is_match(text))
    }
    pub fn suffix<'a>(&self, text: &'a str) -> Option<&'a str> {
        let mut s = text.strip_prefix(&self.zh)?.trim();
        if let Some(t) = s.strip_prefix(['，', ',']) {
            s = t.trim_start();
            if self.zh.ends_with(char::is_numeric) && s.starts_with(char::is_numeric)
                || s.starts_with(['，', ',', '。', '；', '！', '？'])
            {
                return None;
            }
        }
        if !s.chars().any(han)
            || self.zh.chars().count() >= 5
                && s.contains(self.zh.trim_end_matches(['，', '；', '。', '！', '？']))
        {
            return None;
        }
        Some(s)
    }
}

pub fn loops(text: &str, ru: &str) -> bool {
    let c: Vec<_> = text.chars().collect();
    let mut start = 0;
    while start + 6 <= c.len() {
        let mut next = start + 1;
        for n in 1..=12.min((c.len() - start) / 6) {
            let unit = &c[start..start + n];
            let times = c[start..]
                .chunks_exact(n)
                .take_while(|s| *s == unit)
                .count();
            if times < 6 {
                continue;
            }
            let size = n * times;
            if size >= 12
                && (size * 2 >= c.len() || size >= 40)
                && unit
                    .iter()
                    .any(|&x| han(x) || "，。！？、；：…,.!?".contains(x))
                && !unit.iter().any(|x| x.is_numeric())
                && !ru.contains(&c[start..start + size].iter().collect::<String>())
            {
                return true;
            }
            next = start + size;
            break;
        }
        start = next;
    }
    false
}

pub fn complete(text: &str, reason: &str) -> Result<(String, bool)> {
    ensure!(
        matches!(reason, "stop" | "length") && !text.trim().is_empty() && !text.contains('\0'),
        "incomplete translation"
    );
    Ok((text.trim().to_owned(), reason == "stop"))
}
pub fn decode(lines: impl BufRead, mut observe: impl FnMut(&str)) -> Result<(String, bool)> {
    let mut text = String::new();
    let mut reason = None;
    let mut first = true;
    for line in lines.lines() {
        let line = line?;
        let s = line.trim();
        if s.is_empty() || s.starts_with(':') {
            continue;
        }
        let data = s
            .strip_prefix("data:")
            .context("unexpected translation stream")?
            .trim();
        if data == "[DONE]" {
            return complete(&text, reason.as_deref().context("no completion")?);
        }
        let row: Value = serde_json::from_str(data)?;
        let choices = row["choices"].as_array().context("invalid choices")?;
        if choices.is_empty() && row.get("usage").is_some() {
            continue;
        }
        ensure!(
            choices.len() == 1 && reason.is_none(),
            "invalid stream sequence"
        );
        let ch = &choices[0];
        let delta = &ch["delta"];
        ensure!(
            delta.is_object() && ch.get("index").is_none_or(|v| v == 0),
            "invalid stream delta"
        );
        let role = delta.get("role");
        if let Some(role) = role {
            ensure!(first && role == "assistant", "invalid stream role");
        }
        let part = match delta.get("content") {
            None => "",
            Some(Value::Null) if role.is_some() && ch["finish_reason"].is_null() => "",
            Some(Value::String(v)) => v.as_str(),
            _ => bail!("invalid stream content"),
        };
        first = false;
        text.push_str(part);
        ensure!(text.chars().count() <= 32768, "stream overflow");
        if !ch["finish_reason"].is_null() {
            reason = Some(
                ch["finish_reason"]
                    .as_str()
                    .context("invalid stop reason")?
                    .to_string(),
            );
        }
        if !part.is_empty() && reason.is_none() {
            observe(&text);
        }
    }
    bail!("truncated translation stream")
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn clause_safety() {
        assert_eq!(
            first_clause("这是第一个例子，下面再讲一个。"),
            Some("这是第一个例子，")
        );
        for s in [
            "如果这是第一个例子，下面再讲一个。",
            "这是第一个例子，但是要注意。",
            "先看这个例子，后面。",
        ] {
            assert!(first_clause(s).is_none());
        }
    }
    #[test]
    fn loop_guard() {
        assert!(loops(&"集合".repeat(7), ""));
        assert!(!loops(&"21".repeat(9), ""));
    }
    #[test]
    fn must_finish() {
        let line =
            "data: {\"choices\":[{\"delta\":{\"content\":\"内容\"},\"finish_reason\":\"stop\"}]}\n";
        assert!(decode(line.as_bytes(), |_| {}).is_err());
        assert_eq!(
            decode(format!("{line}data: [DONE]\n").as_bytes(), |_| {})
                .unwrap()
                .0,
            "内容"
        );
    }
}
