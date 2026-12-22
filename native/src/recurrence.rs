use chrono::{Datelike, Months, NaiveDate};
use pyo3::prelude::*;

// Python date.toordinal() and Chrono both count 0001-01-01 as day 1.
#[pyfunction]
pub fn occurrence_days(origin: i32, first: i32, last: i32, rule: &str) -> Vec<i32> {
    let start = first.max(origin);
    if start > last || origin < 1 || last > 3652059 {
        return vec![];
    }
    match rule {
        "daily" => (start..=last).collect(),
        "weekly" => {
            let aligned = start + (origin - start).rem_euclid(7);
            (aligned..=last).step_by(7).collect()
        }
        "monthly" => {
            let day = NaiveDate::from_num_days_from_ce_opt(origin).unwrap().day();
            let mut month = NaiveDate::from_num_days_from_ce_opt(start)
                .unwrap()
                .with_day(1)
                .unwrap();
            let mut days = Vec::new();
            while month.num_days_from_ce() <= last {
                // Advance from the 1st so February cannot clamp a 31st to the 28th.
                if let Some(d) = month.with_day(day) {
                    let n = d.num_days_from_ce();
                    if (start..=last).contains(&n) {
                        days.push(n)
                    }
                }
                month = month.checked_add_months(Months::new(1)).unwrap();
            }
            days
        }
        _ => vec![],
    }
}

#[test]
fn inclusive_weekly_bounds() {
    assert_eq!(occurrence_days(1, 2, 15, "weekly"), vec![8, 15]);
    assert_eq!(
        occurrence_days(3652059, 3652059, 3652059, "monthly"),
        vec![3652059]
    );
}
