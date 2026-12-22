//! The tray thread owns Win32 dispatch. Wait without the GIL so the calendar
//! thread, BLE and model workers can all make progress while the UI is idle.
use pyo3::prelude::*;
use std::{
    cell::{Cell, RefCell},
    collections::BTreeMap,
    ptr::null_mut,
    time::{Duration, Instant},
};
use windows_sys::Win32::UI::{HiDpi::GetDpiForSystem, WindowsAndMessaging::*};

#[pyclass(unsendable)]
#[derive(Default)]
pub struct DesktopLoop {
    stopped: Cell<bool>,
    next: Cell<u64>,
    timers: RefCell<BTreeMap<(Instant, u64), Py<PyAny>>>,
}

fn dispatch(wait: u32) -> bool {
    unsafe {
        if wait > 0 {
            MsgWaitForMultipleObjectsEx(
                0,
                std::ptr::null(),
                wait,
                QS_ALLINPUT,
                MWMO_INPUTAVAILABLE,
            );
        }
        // Bound each batch so timers still run under continuous mouse input.
        let mut msg = MSG::default();
        for _ in 0..256 {
            if PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) == 0 {
                break;
            }
            if msg.message == WM_QUIT {
                return false;
            }
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        true
    }
}
#[pymethods]
impl DesktopLoop {
    #[new]
    fn new() -> Self {
        Self::default()
    }
    #[getter]
    fn scale(&self) -> f64 {
        unsafe { (GetDpiForSystem() as f64 / 96.).max(1.) }
    }
    fn after(&self, ms: u32, callback: Py<PyAny>) -> u64 {
        let id = self.next.get() + 1;
        self.next.set(id);
        if !self.stopped.get() {
            self.timers.borrow_mut().insert(
                (Instant::now() + Duration::from_millis(ms.into()), id),
                callback,
            );
        }
        id
    }
    fn after_cancel(&self, id: u64) {
        self.timers.borrow_mut().retain(|(_, seq), _| *seq != id);
    }
    fn destroy(&self) {
        self.stopped.set(true);
        let timers = std::mem::take(&mut *self.timers.borrow_mut());
        drop(timers);
    }
    fn update_idletasks(&self, py: Python<'_>) {
        if !py.detach(|| dispatch(0)) {
            self.destroy()
        }
    }
    fn update(&self, py: Python<'_>) {
        self.update_idletasks(py);
        self.run_timers(py);
    }
    fn mainloop(&self, py: Python<'_>) {
        while !self.stopped.get() {
            let ms = self
                .timers
                .borrow()
                .first_key_value()
                .map_or(500, |((due, _), _)| {
                    due.saturating_duration_since(Instant::now())
                        .as_micros()
                        .div_ceil(1000)
                        .min(500) as u32
                });
            if !py.detach(|| dispatch(ms)) {
                self.destroy();
                break;
            }
            self.run_timers(py);
        }
    }
}
impl DesktopLoop {
    fn run_timers(&self, py: Python<'_>) {
        let now = Instant::now();
        loop {
            let job = {
                let mut timers = self.timers.borrow_mut();
                if !timers
                    .first_key_value()
                    .is_some_and(|((t, _), _)| *t <= now)
                {
                    break;
                }
                timers.pop_first()
            };
            // Timer callbacks can reschedule themselves or shut down this loop.
            if let Some((_, callback)) = job {
                if let Err(e) = callback.call0(py) {
                    e.print(py);
                }
            }
        }
    }
}
