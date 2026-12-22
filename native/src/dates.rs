//! Date grounding for both the calendar composer and forwarded WeChat messages.
use chrono::{Datelike, NaiveDate};
use pyo3::{
    exceptions::{PyOverflowError, PyValueError},
    prelude::*,
};
use regex::Regex;
use std::sync::LazyLock;

static RELATIVE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?:上上|下下|上|下|本|这)个?(?:周|星期|礼拜)[一二三四五六日天1-7]|大后天|后天|明天|明日|今天|今日|昨天|昨日|前天").unwrap()
});
static ABSOLUTE: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?:([0-9]{4})[年/.-])?([0-9]{1,2})[月/.-]([0-9]{1,2})(?:日|号)?").unwrap()
});
static SENT: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?:星期|周)([一二三四五六日天])").unwrap());

fn weekday(c: char) -> Option<i32> {
    "一二三四五六日"
        .chars()
        .position(|v| v == c)
        .map(|n| n as i32)
        .or_else(|| match c {
            '天' => Some(6),
            '1'..='7' => Some(c as i32 - '1' as i32),
            _ => None,
        })
}
fn checked(day: i32) -> PyResult<i32> {
    if (1..=3652059).contains(&day) {
        Ok(day)
    } else {
        Err(PyOverflowError::new_err("date value out of range"))
    }
}
fn date(n: i32) -> PyResult<NaiveDate> {
    NaiveDate::from_num_days_from_ce_opt(checked(n)?)
        .ok_or_else(|| PyOverflowError::new_err("date value out of range"))
}
fn resolve(s: &str, anchor: i32) -> Option<i32> {
    let shift = match s {
        "今天" | "今日" => 0,
        "明天" | "明日" => 1,
        "后天" => 2,
        "大后天" => 3,
        "昨天" | "昨日" => -1,
        "前天" => -2,
        _ => {
            let (rest, weeks) = [
                ("上上", -2),
                ("下下", 2),
                ("上", -1),
                ("下", 1),
                ("本", 0),
                ("这", 0),
                ("", 0),
            ]
            .into_iter()
            .find_map(|(word, n)| s.strip_prefix(word).map(|tail| (tail, n)))?;
            let rest = rest.strip_prefix('个').unwrap_or(rest);
            let mut letters = ["周", "星期", "礼拜"]
                .iter()
                .find_map(|prefix| rest.strip_prefix(prefix))?
                .chars();
            let index = weekday(letters.next()?)?;
            if letters.next().is_some() {
                return None;
            }
            weeks * 7 + index - (anchor - 1) % 7
        }
    };
    Some(anchor + shift)
}
#[pyfunction]
pub fn relative_day(s: &str, anchor: i32) -> PyResult<Option<i32>> {
    checked(anchor)?;
    resolve(&s.split_whitespace().collect::<String>(), anchor)
        .map(checked)
        .transpose()
}
#[pyfunction]
pub fn week_context(anchor: i32) -> PyResult<String> {
    checked(anchor)?;
    let monday = anchor - (anchor - 1) % 7;
    let mut rows = vec![];
    for (name, shift) in [("上周", -7), ("本周", 0), ("下周", 7), ("下下周", 14)] {
        let mut days = vec![];
        for (i, d) in "一二三四五六日".chars().enumerate() {
            days.push(format!("{name}{d}={}", date(monday + shift + i as i32)?));
        }
        rows.push(format!("{name}：{}", days.join("；")));
    }
    Ok(rows.join("\n"))
}
#[pyfunction]
pub fn sent_day(label: &str, today: i32) -> PyResult<Option<i32>> {
    let current = date(today)?;
    if let Some(parts) = ABSOLUTE.captures(label) {
        let year = parts
            .get(1)
            .map_or(current.year(), |s| s.as_str().parse().unwrap_or(0));
        let result = NaiveDate::from_ymd_opt(
            year,
            parts[2].parse().unwrap_or(0),
            parts[3].parse().unwrap_or(0),
        )
        .and_then(|d| {
            if parts.get(1).is_none() && d > current {
                d.with_year(year - 1)
            } else {
                Some(d)
            }
        })
        .filter(|d| d.year() >= 1);
        return Ok(result.map(|d| d.num_days_from_ce()));
    }
    for word in ["今天", "昨天", "前天"] {
        if label.contains(word) {
            return relative_day(word, today);
        }
    }
    if let Some(day) = SENT
        .captures(label)
        .and_then(|p| p[1].chars().next())
        .and_then(weekday)
    {
        return checked(today - (today - 1 - day).rem_euclid(7)).map(Some);
    }
    Ok(None)
}
#[pyfunction]
pub fn normalize_dates(text: &str, anchor: Option<i32>) -> PyResult<String> {
    let mut out = String::with_capacity(text.len());
    let mut pos = 0;
    let absolute = std::cell::OnceCell::new();
    for m in RELATIVE.find_iter(text) {
        let start = anchor.ok_or_else(|| {
            PyValueError::new_err("这条消息是哪天发送的？请补充日期，或说明以今天为准。")
        })?;
        checked(start)?;
        let target = date(
            resolve(m.as_str(), start).ok_or_else(|| PyValueError::new_err("无法识别相对日期"))?,
        )?;
        if ["周", "星期", "礼拜"]
            .iter()
            .any(|x| m.as_str().contains(x))
        {
            for p in absolute.get_or_init(|| ABSOLUTE.captures_iter(text).collect::<Vec<_>>()) {
                let a = p.get(0).unwrap();
                let gap = &text[a.end().min(m.end())..a.start().max(m.start())];
                if gap.chars().take(9).count() > 8 || gap.contains(['。', '；', ';', '\n']) {
                    continue;
                }
                if p[2].parse::<u32>().ok() != Some(target.month())
                    || p[3].parse::<u32>().ok() != Some(target.day())
                    || p.get(1)
                        .is_some_and(|v| v.as_str().parse::<i32>().ok() != Some(target.year()))
                {
                    return Err(PyValueError::new_err(format!(
                        "消息里的“{}”与“{}”不一致。请说明应采用哪一天。",
                        a.as_str(),
                        m.as_str()
                    )));
                }
            }
        }
        out.push_str(&text[pos..m.start()]);
        out.push_str(&target.format("%Y年%m月%d日").to_string());
        pos = m.end();
    }
    out.push_str(&text[pos..]);
    Ok(out)
}
#[test]
fn week_rollover() {
    let anchor = NaiveDate::from_ymd_opt(2026, 12, 31)
        .unwrap()
        .num_days_from_ce();
    assert_eq!(resolve("下周一", anchor), Some(anchor + 4));
    assert_eq!(resolve("上上个星期天", anchor), Some(anchor - 11));
    assert_eq!(resolve("下个礼拜80", anchor), None);
}
