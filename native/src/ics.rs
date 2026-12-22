//! Calendar export directly from stored event rows. Preserve the UID namespace
//! so that importing an updated file doesn't duplicate existing appointments.
use chrono::{DateTime, NaiveDate, Timelike, Utc};
use chrono_tz::Asia::Shanghai;
use pyo3::{exceptions::PyValueError, prelude::*};
use serde_json::Value;

fn escape(text: &str) -> String {
    text.replace('\\', "\\\\")
        .replace('\n', "\\n")
        .replace(',', "\\,")
        .replace(';', "\\;")
}
fn line(out: &mut String, s: &str) {
    let mut bytes = 0;
    for c in s.chars() {
        if bytes + c.len_utf8() > 75 {
            out.push_str("\r\n ");
            bytes = 1
        }
        out.push(c);
        bytes += c.len_utf8()
    }
    out.push_str("\r\n");
}
const UTC: &str = "%Y%m%dT%H%M%SZ";
const DAY: &str = "%Y%m%d";
fn event(out: &mut String, raw: &str, stamp: &str) -> Option<()> {
    let row: Value = serde_json::from_str(raw).ok()?;
    let start = DateTime::parse_from_rfc3339(row["start"].as_str()?)
        .ok()?
        .with_timezone(&Shanghai);
    let end = match row["end"].as_str() {
        None | Some("") => None,
        Some(s) => Some(DateTime::parse_from_rfc3339(s).ok()?),
    };
    let has_time = !row["all_day"].as_bool().unwrap_or(false)
        && row["time_specified"]
            .as_bool()
            .unwrap_or(start.num_seconds_from_midnight() != 0);
    line(out, "BEGIN:VEVENT");
    line(out, &format!("UID:{}@calendar-pet", row["id"].as_str()?));
    line(out, &format!("DTSTAMP:{stamp}"));
    line(out, &format!("SUMMARY:{}", escape(row["title"].as_str()?)));
    if has_time {
        line(
            out,
            &format!("DTSTART:{}", start.with_timezone(&Utc).format(UTC)),
        );
        if let Some(dt) = end {
            line(
                out,
                &format!("DTEND:{}", dt.with_timezone(&Utc).format(UTC)),
            )
        }
    } else {
        let finish = match end {
            Some(d) => d.date_naive(),
            None => start.date_naive().succ_opt()?,
        };
        line(out, &format!("DTSTART;VALUE=DATE:{}", start.format(DAY)));
        line(out, &format!("DTEND;VALUE=DATE:{}", finish.format(DAY)));
    }
    for (tag, key) in [("LOCATION", "location"), ("DESCRIPTION", "notes")] {
        line(
            out,
            &format!("{tag}:{}", escape(row[key].as_str().unwrap_or_default())),
        );
    }
    match row["recurrence"].as_str() {
        Some(freq @ ("daily" | "weekly" | "monthly")) => {
            let mut rule = format!("RRULE:FREQ={}", freq.to_ascii_uppercase());
            if let Some(s) = row["repeat_until"].as_str().filter(|s| !s.is_empty()) {
                let d = NaiveDate::parse_from_str(s, "%Y-%m-%d").ok()?;
                let last = d
                    .and_hms_opt(23, 59, 59)?
                    .and_local_timezone(Shanghai)
                    .earliest()?;
                rule.push_str(&format!(";UNTIL={}", last.with_timezone(&Utc).format(UTC)));
            }
            line(out, &rule)
        }
        Some("none") | None => {}
        _ => return None,
    }
    line(out, "END:VEVENT");
    Some(())
}
#[pyfunction]
pub fn export_ics(rows: Vec<String>, timestamp: i64) -> PyResult<String> {
    let stamp = DateTime::from_timestamp(timestamp, 0)
        .ok_or_else(|| PyValueError::new_err("Invalid timestamp"))?
        .format(UTC)
        .to_string();
    let mut out = String::from(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//DeskBuddy//ZH\r\nCALSCALE:GREGORIAN\r\n",
    );
    for row in rows {
        event(&mut out, &row, &stamp)
            .ok_or_else(|| PyValueError::new_err("Unsupported legacy calendar row"))?;
    }
    line(&mut out, "END:VCALENDAR");
    Ok(out)
}
#[test]
fn calendar_folding() {
    let mut out = String::new();
    let raw = serde_json::json!({"id":"test","title":"测试🌳".repeat(30),"start":"2024-02-29T00:00:00+08:00"});
    event(&mut out, &raw.to_string(), "20240220T000000Z").unwrap();
    assert!(out.contains("DTEND;VALUE=DATE:20240301"));
    assert!(out.lines().all(|s| s.len() <= 75));
}
