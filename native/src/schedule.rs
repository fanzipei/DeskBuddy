use pyo3::{exceptions::PyKeyError, prelude::*};
use std::collections::HashMap;

fn advance(deadline: f64, now: f64, interval: f64) -> f64 {
    deadline + interval * (((now - deadline) / interval).floor() + 1.).max(1.)
}

#[pyclass]
pub struct CollectionSchedule {
    #[pyo3(get)]
    interval: f64,
    #[pyo3(get, set)]
    next_due: f64,
}
#[pymethods]
impl CollectionSchedule {
    #[new]
    #[pyo3(signature=(now,interval=900.0))]
    fn new(now: f64, interval: f64) -> Self {
        Self {
            interval,
            next_due: now,
        }
    }
    fn started(&mut self, now: f64) {
        self.next_due = advance(self.next_due, now, self.interval)
    }
    fn delay(&self, now: f64) -> f64 {
        (self.next_due - now).max(0.)
    }
}

#[pyclass]
pub struct NewsSchedule {
    #[pyo3(get)]
    interval: f64,
    hn: f64,
    gdelt: f64,
}
impl NewsSchedule {
    fn deadline(&mut self, source: &str) -> PyResult<&mut f64> {
        match source {
            "hn" => Ok(&mut self.hn),
            "gdelt" => Ok(&mut self.gdelt),
            _ => Err(PyKeyError::new_err(source.to_owned())),
        }
    }
}
#[pymethods]
impl NewsSchedule {
    #[new]
    #[pyo3(signature=(now,interval=600.0))]
    fn new(now: f64, interval: f64) -> Self {
        let interval = interval.max(60.);
        Self {
            interval,
            hn: now,
            gdelt: now + interval / 2.,
        }
    }
    #[getter]
    fn next_due(&self) -> HashMap<&'static str, f64> {
        HashMap::from([("hn", self.hn), ("gdelt", self.gdelt)])
    }
    fn reset(&mut self, now: f64) {
        *self = Self::new(now, self.interval)
    }
    fn due(&self, now: f64) -> Option<&'static str> {
        if self.hn.min(self.gdelt) > now {
            None
        } else if self.hn <= self.gdelt {
            Some("hn")
        } else {
            Some("gdelt")
        }
    }
    fn started(&mut self, source: &str, now: f64) -> PyResult<()> {
        let interval = self.interval;
        let d = self.deadline(source)?;
        *d = advance(*d, now, interval);
        Ok(())
    }
    fn delay(&self, now: f64) -> f64 {
        (self.hn.min(self.gdelt) - now).max(0.)
    }
    fn defer(&mut self, source: &str, now: f64, seconds: f64) -> PyResult<()> {
        let interval = self.interval;
        let d = self.deadline(source)?;
        *d += ((now + seconds - *d) / interval).ceil().max(0.) * interval;
        Ok(())
    }
}

#[test]
fn missed_slots_preserve_phase() {
    assert_eq!(advance(300., 1500., 600.), 2100.);
}
