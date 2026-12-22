//! Date picker state, series rules and conversion to DeskBuddy's event schema.
use super::*;
use chrono::{Datelike, Duration, NaiveDate, NaiveDateTime, Timelike};
use serde_json::json;

#[derive(serde::Deserialize)]
pub(super) struct Record {
    title: String,
    start: NaiveDateTime,
    end: Option<NaiveDateTime>,
    all_day: bool,
    reminder_minutes: i32,
    location: String,
    notes: String,
    recurrence: String,
    repeat_until: Option<NaiveDate>,
}
pub(super) const REPEATS: [&str; 4] = ["none", "daily", "weekly", "monthly"];

fn midnight(day: NaiveDate) -> NaiveDateTime {
    day.and_hms_opt(0, 0, 0).unwrap()
}
fn visible_end(start: NaiveDateTime, end: Option<NaiveDateTime>, day: bool) -> NaiveDateTime {
    match (end, day) {
        (Some(value), true) => value - Duration::days(1),
        (Some(value), false) => value,
        (None, true) => midnight(start.date()),
        (None, false) => start + Duration::hours(1),
    }
}
fn bounds(
    start: NaiveDateTime,
    end: Option<NaiveDateTime>,
    day: bool,
) -> Result<(NaiveDateTime, Option<NaiveDateTime>), &'static str> {
    let (start, end) = if day {
        let next = match end {
            Some(e) => Some(midnight(
                e.date()
                    .succ_opt()
                    .filter(|d| d.year() <= 9999)
                    .ok_or("结束日期超出范围")?,
            )),
            None => None,
        };
        (midnight(start.date()), next)
    } else {
        (start, end)
    };
    if end.is_some_and(|value| value <= start) {
        return Err(if day {
            "结束日期不能早于开始日期"
        } else {
            "结束时间必须晚于开始时间"
        });
    }
    Ok((start, end))
}
fn moved_end(
    old: NaiveDateTime,
    new: NaiveDateTime,
    end: NaiveDateTime,
    day: bool,
) -> Option<NaiveDateTime> {
    let delta = if day {
        new.date() - old.date()
    } else {
        new - old
    };
    end.checked_add_signed(delta)
        .filter(|v| (1601..=9999).contains(&v.year()))
}
impl Form {
    pub(super) unsafe fn checked(&self, id: i32) -> bool {
        SendMessageW(self.get(id), BM_GETCHECK, 0, 0) == BST_CHECKED as isize
    }
    unsafe fn check(&self, id: i32, on: bool) {
        SendMessageW(self.get(id), BM_SETCHECK, on as usize, 0);
    }
    unsafe fn put_date(&self, id: i32, dt: NaiveDateTime) {
        let st = SYSTEMTIME {
            wYear: dt.year() as u16,
            wMonth: dt.month() as u16,
            wDay: dt.day() as u16,
            wHour: dt.hour() as u16,
            wMinute: dt.minute() as u16,
            ..Default::default()
        };
        SendMessageW(
            self.get(id),
            DTM_SETSYSTEMTIME,
            GDT_VALID as usize,
            &st as *const _ as isize,
        );
    }
    unsafe fn dt(&self, day: i32, time: i32) -> Option<NaiveDateTime> {
        let mut d = SYSTEMTIME::default();
        let mut t = SYSTEMTIME::default();
        for (id, st) in [(day, &mut d), (time, &mut t)] {
            if id != 0
                && SendMessageW(self.get(id), DTM_GETSYSTEMTIME, 0, st as *mut _ as isize)
                    != GDT_VALID as isize
            {
                return None;
            }
        }
        NaiveDate::from_ymd_opt(d.wYear.into(), d.wMonth.into(), d.wDay.into())?.and_hms_opt(
            t.wHour.into(),
            t.wMinute.into(),
            0,
        )
    }
    pub(super) unsafe fn load_record(&self, r: Record, occurrence: &str) -> PyResult<()> {
        let index = REPEATS
            .iter()
            .position(|s| *s == r.recurrence)
            .ok_or_else(|| value_error("无法识别重复方式"))?;
        let end = visible_end(r.start, r.end, r.all_day);
        let until = midnight(r.repeat_until.unwrap_or(r.start.date()));
        if [r.start, end, until]
            .iter()
            .any(|dt| !(1601..=9999).contains(&dt.year()))
        {
            return Err(value_error("日期超出选择器范围"));
        }
        set(self.get(TITLE), &r.title);
        set(self.get(LOCATION), &r.location);
        set(self.get(NOTES), &lines(&r.notes));
        self.check(ALL_DAY, r.all_day);
        self.check(HAS_END, r.end.is_some());
        self.check(REMIND, r.reminder_minutes >= 0);
        set(self.get(MINUTES), &r.reminder_minutes.max(0).to_string());
        self.check(HAS_UNTIL, r.repeat_until.is_some());
        SendMessageW(self.get(REPEAT), CB_SETCURSEL, index, 0);
        for (id, value) in [
            (START, r.start),
            (TIME, r.start),
            (END, end),
            (END_TIME, end),
            (UNTIL, until),
        ] {
            self.put_date(id, value);
        }
        self.previous.set(self.dt(START, TIME));
        self.series.set(index > 0);
        if index > 0 {
            set(self.get(DELETE), "删除整个系列");
            set(
                self.get(HINT),
                &format!("当前查看 {occurrence}，修改或删除将作用于整个重复系列。"),
            );
        }
        self.controls();
        Ok(())
    }
    pub(super) unsafe fn controls(&self) {
        let day = self.checked(ALL_DAY);
        let end = self.checked(HAS_END);
        let repeat = SendMessageW(self.get(REPEAT), CB_GETCURSEL, 0, 0) > 0;
        for (id, enabled) in [
            (TIME, !day),
            (END, end),
            (END_TIME, end && !day),
            (MINUTES, !day && self.checked(REMIND)),
            (HAS_UNTIL, repeat),
            (UNTIL, repeat && self.checked(HAS_UNTIL)),
        ] {
            EnableWindow(self.get(id), enabled as i32);
        }
        for id in [TIME, END_TIME, MINUTES] {
            ShowWindow(self.get(id), if day { SW_HIDE } else { SW_SHOWNA });
        }
        set(self.get(HAS_END), if day { "结束日期" } else { "结束时间" });
        self.invalidate();
    }
    pub(super) unsafe fn moved(&self) {
        let Some(current) = self.dt(START, TIME) else {
            return;
        };
        let Some(old) = self.previous.replace(Some(current)) else {
            return;
        };
        if let Some(end) = self
            .dt(END, END_TIME)
            .and_then(|v| moved_end(old, current, v, self.checked(ALL_DAY)))
        {
            self.put_date(END, end);
            self.put_date(END_TIME, end);
        }
        if !self.checked(HAS_UNTIL) {
            self.put_date(UNTIL, current)
        }
    }
    pub(super) unsafe fn values(&self) -> PyResult<String> {
        let title = read(self.get(TITLE));
        let notes = read(self.get(NOTES));
        let location = read(self.get(LOCATION));
        if title.trim().is_empty() || title.trim().chars().count() > 160 {
            return Err(value_error("请填写 1 到 160 字的日程名称"));
        }
        if notes.chars().count() > 2000 {
            return Err(value_error("备注最多 2000 字，请缩短后保存"));
        }
        if location.trim().chars().count() > 300 {
            return Err(value_error("地点最多 300 字"));
        }
        let day = self.checked(ALL_DAY);
        let get = |d, t| {
            self.dt(d, t)
                .ok_or_else(|| value_error("请选择有效日期和时间"))
        };
        let end = if self.checked(HAS_END) {
            Some(get(END, END_TIME)?)
        } else {
            None
        };
        let (start, end) = bounds(get(START, TIME)?, end, day).map_err(value_error)?;
        let minutes = if !self.checked(REMIND) {
            -1
        } else {
            let parsed = read(self.get(MINUTES))
                .trim()
                .parse::<i32>()
                .ok()
                .filter(|v| (0..=10080).contains(v));
            if day {
                parsed.unwrap_or(0)
            } else {
                parsed.ok_or_else(|| value_error("提醒时间应在 0 到 10080 分钟之间"))?
            }
        };
        let index = SendMessageW(self.get(REPEAT), CB_GETCURSEL, 0, 0) as usize;
        let recurrence = REPEATS
            .get(index)
            .ok_or_else(|| value_error("请选择重复方式"))?;
        let until = if index > 0 && self.checked(HAS_UNTIL) {
            let d = get(UNTIL, 0)?.date();
            if d < start.date() {
                return Err(value_error("重复截止日不能早于开始日期"));
            }
            Some(d)
        } else {
            None
        };
        Ok(json!({"title":title.trim(),"start":start,"end":end,"all_day":day,"time_specified":!day,
            "reminder_minutes":minutes,"location":location.trim(),"notes":notes,"recurrence":recurrence,"repeat_until":until}).to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn dt(s: &str) -> NaiveDateTime {
        s.parse().unwrap()
    }
    #[test]
    fn inclusive_all_day_and_leap_day() {
        let a = dt("2024-02-28T22:00:00");
        let b = dt("2024-02-29T12:30:00");
        let (start, end) = bounds(a, Some(b), true).unwrap();
        assert_eq!(start, dt("2024-02-28T00:00:00"));
        assert_eq!(end, Some(dt("2024-03-01T00:00:00")));
        assert_eq!(visible_end(start, end, true).date(), b.date());
        assert!(bounds(a, Some(a), false).is_err());
        assert!(bounds(b, Some(a), true).is_err());
        assert!(bounds(a, Some(dt("9999-12-31T00:00:00")), true).is_err());
    }
    #[test]
    fn shift_across_midnight() {
        let start = dt("2026-12-31T23:00:00");
        let end = visible_end(start, None, false);
        let next = dt("2027-01-01T13:30:00");
        assert_eq!(
            moved_end(start, next, end, false),
            Some(dt("2027-01-01T14:30:00"))
        );
        assert_eq!(
            moved_end(start, next, start, true).unwrap().date(),
            next.date()
        );
    }
}
