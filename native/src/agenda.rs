//! Filter persisted agenda rows before constructing any Python Event objects.
use crate::recurrence::occurrence_days;
use chrono::{DateTime, Datelike, Duration, NaiveDate};
use chrono_tz::Asia::Shanghai;
use pyo3::{exceptions::PyValueError, prelude::*, types::PyBytes};
use serde::{Deserialize, Serialize};

#[derive(Deserialize)]
struct Row<'a> {
    start: &'a str,
    end: Option<&'a str>,
    #[serde(default)]
    all_day: bool,
    recurrence: Option<&'a str>,
    repeat_until: Option<&'a str>,
}

fn matching(rows: &[String], first: i32, last: i32) -> Option<Vec<(usize, Vec<i32>)>> {
    let mut result = vec![];
    for (i, raw) in rows.iter().enumerate() {
        let event: Row = serde_json::from_str(raw).ok()?;
        let start = DateTime::parse_from_rfc3339(event.start)
            .ok()?
            .with_timezone(&Shanghai)
            .num_days_from_ce();
        let until = match event.repeat_until.filter(|s| !s.is_empty()) {
            Some(d) => last.min(
                NaiveDate::parse_from_str(d, "%Y-%m-%d")
                    .ok()?
                    .num_days_from_ce(),
            ),
            None => last,
        };
        if first > until || start > last {
            continue;
        }
        let rule = event.recurrence.unwrap_or("none");
        if rule == "none" {
            let end = match event.end.filter(|s| !s.is_empty()) {
                Some(s) => {
                    let dt = DateTime::parse_from_rfc3339(s).ok()?;
                    if event.all_day {
                        (dt - Duration::microseconds(1)).num_days_from_ce()
                    } else {
                        dt.with_timezone(&Shanghai).num_days_from_ce()
                    }
                }
                None => start,
            };
            // Empty days denotes a single unmodified, possibly multi-day event.
            if end >= first {
                result.push((i, vec![]))
            }
        } else {
            let days = occurrence_days(start, first, until, rule);
            if !days.is_empty() {
                result.push((i, days))
            }
        }
    }
    Some(result)
}

#[pyfunction]
pub fn agenda_rows(
    py: Python<'_>,
    rows: Vec<String>,
    first: i32,
    last: i32,
) -> Option<Vec<(usize, Vec<i32>)>> {
    py.detach(move || matching(&rows, first, last))
}

#[derive(Serialize)]
struct Snapshot<'a> {
    v: u8,
    rotation: i32,
    theme: &'a str,
    events: Vec<DeviceEvent>,
}
#[derive(Serialize)]
struct DeviceEvent {
    id: String,
    title: String,
    s: i64,
    e: i64,
    a: bool,
    t: bool,
    loc: String,
    r: u8,
    u: i64,
}
type Item = (
    String,
    String,
    String,
    Option<String>,
    bool,
    String,
    String,
    Option<String>,
);

#[pyfunction]
pub fn device_snapshot<'py>(
    py: Python<'py>,
    mut items: Vec<Item>,
    rotation: i32,
    theme: &str,
) -> PyResult<Option<Bound<'py, PyBytes>>> {
    items.sort_by(|a, b| a.2.cmp(&b.2));
    let mut events = Vec::with_capacity(items.len());
    for (id, title, start, end, t, loc, rule, until) in items {
        if id.len() != 32
            || !id
                .bytes()
                .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
        {
            return Err(PyValueError::new_err(
                "日程 ID 无效，无法同步设备提醒列表。",
            ));
        }
        let Ok(start) = DateTime::parse_from_rfc3339(&start) else {
            return Ok(None);
        };
        let e = match end.filter(|s| !s.is_empty()) {
            Some(s) => match DateTime::parse_from_rfc3339(&s) {
                Ok(d) => d.timestamp_micros() / 1_000_000,
                Err(_) => return Ok(None),
            },
            None => 0,
        };
        let r = match rule.as_str() {
            "none" => 0,
            "daily" => 1,
            "weekly" => 2,
            "monthly" => 3,
            _ => return Ok(None),
        };
        let u = match until.filter(|s| !s.is_empty()) {
            Some(s) => {
                let Some(dt) = NaiveDate::parse_from_str(&s, "%Y-%m-%d")
                    .ok()
                    .and_then(|d| d.and_hms_opt(23, 59, 59))
                    .and_then(|dt| dt.and_local_timezone(Shanghai).earliest())
                else {
                    return Ok(None);
                };
                dt.timestamp()
            }
            None => 0,
        };
        events.push(DeviceEvent {
            id,
            title,
            s: start.timestamp_micros() / 1_000_000,
            e,
            a: !t,
            t,
            loc,
            r,
            u,
        });
    }
    let raw = serde_json::to_vec(&Snapshot {
        v: 1,
        rotation,
        theme,
        events,
    })
    .map_err(|_| PyValueError::new_err("日程编码失败。"))?;
    if raw.len() > 128 * 1024 {
        return Err(PyValueError::new_err(
            "提醒列表超过设备单次同步的 128KB 容量，现有列表已保留。",
        ));
    }
    Ok(Some(PyBytes::new(py, &raw)))
}
#[test]
fn exclusive_midnight() {
    let data = vec![
        r#"{"start":"2024-03-01T00:00:00+08:00","end":"2024-03-03T00:00:00+08:00","all_day":true}"#
            .to_string(),
    ];
    let last = NaiveDate::from_ymd_opt(2024, 3, 3)
        .unwrap()
        .num_days_from_ce();
    assert_eq!(matching(&data, last, last), Some(vec![]));
    assert_eq!(matching(&data, last - 1, last), Some(vec![(0, vec![])]));
}
