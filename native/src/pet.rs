//! Layered, non-activating Win32 mascot. Coordinates here are physical pixels.
use crate::mascot;
use pyo3::{exceptions::PyOSError, prelude::*};
use std::{
    cell::{Cell, RefCell},
    mem::size_of,
    ptr::{null, null_mut},
    rc::Rc,
    time::Instant,
};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::LibraryLoader::GetModuleHandleW,
        UI::{
            Controls::WM_MOUSELEAVE, HiDpi::GetDpiForWindow, Input::KeyboardAndMouse::*, Shell::*,
            WindowsAndMessaging::*,
        },
    },
};

#[derive(Clone, Copy)]
struct Drag {
    offset: (i32, i32),
    origin: (i32, i32),
    moved: bool,
}
#[derive(Default)]
struct Mouse {
    over: Cell<bool>,
    drag: Cell<Option<Drag>>,
    events: RefCell<Vec<&'static str>>,
}
unsafe fn rect(hwnd: HWND) -> RECT {
    let mut r = RECT::default();
    GetWindowRect(hwnd, &mut r);
    r
}
unsafe fn place(hwnd: HWND, x: i32, y: i32) {
    SetWindowPos(hwnd, HWND_TOPMOST, x, y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE);
}
unsafe extern "system" fn on_mouse(
    hwnd: HWND,
    msg: u32,
    wparam: WPARAM,
    lparam: LPARAM,
    id: usize,
    data: usize,
) -> LRESULT {
    // The subclass holds one reference per window until its final message.
    let ptr = data as *const Mouse;
    Rc::increment_strong_count(ptr);
    let mouse = Rc::from_raw(ptr);
    match msg {
        WM_NCDESTROY => {
            RemoveWindowSubclass(hwnd, Some(on_mouse), id);
            drop(Rc::from_raw(ptr));
        }
        WM_LBUTTONDOWN => {
            let r = rect(hwnd);
            let mut p = POINT::default();
            GetCursorPos(&mut p);
            mouse.drag.set(Some(Drag {
                offset: (p.x - r.left, p.y - r.top),
                origin: (r.left, r.top),
                moved: false,
            }));
            SetCapture(hwnd);
            return 0;
        }
        WM_MOUSEMOVE => {
            if !mouse.over.replace(true) {
                let mut track = TRACKMOUSEEVENT {
                    cbSize: size_of::<TRACKMOUSEEVENT>() as u32,
                    dwFlags: TME_LEAVE,
                    hwndTrack: hwnd,
                    dwHoverTime: 0,
                };
                TrackMouseEvent(&mut track);
                mouse.events.borrow_mut().push("hover");
            }
            if let Some(mut drag) = mouse.drag.get() {
                let mut p = POINT::default();
                GetCursorPos(&mut p);
                let (x, y) = (p.x - drag.offset.0, p.y - drag.offset.1);
                if drag.moved
                    || (x - drag.origin.0).abs() + (y - drag.origin.1).abs()
                        > 5 * GetDpiForWindow(hwnd) as i32 / 96
                {
                    drag.moved = true;
                    mouse.drag.set(Some(drag));
                    place(hwnd, x, y);
                }
            }
            return 0;
        }
        WM_MOUSELEAVE => {
            mouse.over.set(false);
            return 0;
        }
        WM_CAPTURECHANGED => {
            mouse.drag.set(None);
            return 0;
        }
        WM_LBUTTONUP => {
            if let Some(drag) = mouse.drag.take() {
                ReleaseCapture();
                if drag.moved {
                    let r = rect(hwnd);
                    let mut info = MONITORINFO {
                        cbSize: size_of::<MONITORINFO>() as u32,
                        ..Default::default()
                    };
                    if GetMonitorInfoW(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), &mut info)
                        != 0
                    {
                        let work = info.rcWork;
                        place(
                            hwnd,
                            r.left.min(work.right - (r.right - r.left)).max(work.left),
                            r.top.min(work.bottom - (r.bottom - r.top)).max(work.top),
                        );
                    }
                    mouse.events.borrow_mut().push("move");
                } else {
                    mouse.events.borrow_mut().push("click");
                }
            }
            return 0;
        }
        WM_RBUTTONDOWN => {
            mouse.events.borrow_mut().push("context");
            return 0;
        }
        WM_CLOSE => return 0,
        _ => {}
    }
    DefSubclassProc(hwnd, msg, wparam, lparam)
}
#[pyclass(unsendable)]
pub struct Mascot {
    hwnd: HWND,
    mouse: Rc<Mouse>,
    started: Instant,
    last: Option<(u32, u8, bool, bool, i32)>,
    cache: [Option<Vec<u8>>; 4],
}
impl Drop for Mascot {
    fn drop(&mut self) {
        self.close()
    }
}
fn error() -> PyErr {
    PyOSError::new_err(std::io::Error::last_os_error().to_string())
}
#[pymethods]
impl Mascot {
    #[new]
    fn new() -> PyResult<Self> {
        unsafe {
            let module = GetModuleHandleW(null());
            let class = w!("DeskBuddy.Mascot.v3");
            let wc = WNDCLASSW {
                lpfnWndProc: Some(DefWindowProcW),
                hInstance: module,
                lpszClassName: class,
                hCursor: LoadCursorW(null_mut(), IDC_HAND),
                ..Default::default()
            };
            if RegisterClassW(&wc) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
                return Err(error());
            }
            let hwnd = CreateWindowExW(
                WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_LAYERED,
                class,
                w!("DeskBuddy"),
                WS_POPUP,
                0,
                0,
                116,
                126,
                null_mut(),
                null_mut(),
                module,
                null(),
            );
            if hwnd.is_null() {
                return Err(error());
            }
            let mouse = Rc::new(Mouse::default());
            let raw = Rc::into_raw(mouse.clone());
            if SetWindowSubclass(hwnd, Some(on_mouse), 1, raw as usize) == 0 {
                let e = error();
                drop(Rc::from_raw(raw));
                DestroyWindow(hwnd);
                return Err(e);
            }
            Ok(Self {
                hwnd,
                mouse,
                started: Instant::now(),
                last: None,
                cache: Default::default(),
            })
        }
    }
    fn close(&mut self) {
        if !self.hwnd.is_null() {
            unsafe {
                DestroyWindow(self.hwnd);
            }
            self.hwnd = null_mut();
        }
    }
    fn visible(&self) -> bool {
        unsafe { IsWindowVisible(self.hwnd) != 0 }
    }
    fn dragging(&self) -> bool {
        self.mouse.drag.get().is_some()
    }
    fn events(&self) -> Vec<&'static str> {
        self.mouse.events.take()
    }
    fn position(&self) -> (i32, i32) {
        unsafe {
            let r = rect(self.hwnd);
            (r.left, r.top)
        }
    }
    fn move_to(&self, x: i32, y: i32) {
        unsafe {
            place(self.hwnd, x, y);
        }
    }
    fn show(&self, visible: bool) {
        unsafe {
            ShowWindow(self.hwnd, if visible { SW_SHOWNOACTIVATE } else { SW_HIDE });
        }
    }
    fn refresh(&mut self, day: u8) -> PyResult<()> {
        if self.hwnd.is_null() || !(1..=31).contains(&day) {
            return Err(PyOSError::new_err("Invalid mascot state"));
        }
        let time = self.started.elapsed().as_secs_f32();
        let dpi = unsafe { GetDpiForWindow(self.hwnd) }.clamp(48, 576);
        let scale = dpi as f32 / 96.;
        let blink = time % 10. >= 9.7;
        let hover = self.mouse.over.get();
        let dy = (time.sin() * 2. * scale).round() as i32;
        let state = (dpi, day, blink, hover, dy);
        if self.last == Some(state) {
            return Ok(());
        }
        if self.last.is_none_or(|s| s.0 != dpi || s.1 != day) {
            self.cache = Default::default()
        }
        let pixels = self.cache[blink as usize * 2 + hover as usize]
            .get_or_insert_with(|| mascot::render(scale, day, blink, hover).2);
        let w = (116. * scale).round() as i32;
        let h = (126. * scale).round() as i32;
        unsafe {
            paint(self.hwnd, pixels, w, h, dy)?;
        }
        self.last = Some(state);
        Ok(())
    }
}
unsafe fn paint(hwnd: HWND, pixels: &[u8], w: i32, h: i32, dy: i32) -> PyResult<()> {
    let dc = CreateCompatibleDC(null_mut());
    if dc.is_null() {
        return Err(error());
    }
    let info = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: w,
            biHeight: -h,
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB,
            ..Default::default()
        },
        ..Default::default()
    };
    let mut bits = null_mut();
    let bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
    if bitmap.is_null() {
        let e = error();
        DeleteDC(dc);
        return Err(e);
    }
    let old = SelectObject(dc, bitmap);
    let offset = dy.unsigned_abs() as usize * w as usize * 4;
    // A top-down 32-bit DIB has exactly width*4 bytes per scanline.
    let out = std::slice::from_raw_parts_mut(bits.cast::<u8>(), pixels.len());
    out.fill(0);
    let n = pixels.len() - offset;
    if dy < 0 {
        out[..n].copy_from_slice(&pixels[offset..])
    } else {
        out[offset..].copy_from_slice(&pixels[..n])
    }
    let size = SIZE { cx: w, cy: h };
    let blend = BLENDFUNCTION {
        BlendOp: AC_SRC_OVER as u8,
        BlendFlags: 0,
        SourceConstantAlpha: 255,
        AlphaFormat: AC_SRC_ALPHA as u8,
    };
    let ok = UpdateLayeredWindow(
        hwnd,
        null_mut(),
        null(),
        &size,
        dc,
        &POINT::default(),
        0,
        &blend,
        ULW_ALPHA,
    );
    let result = if ok == 0 { Err(error()) } else { Ok(()) };
    SelectObject(dc, old);
    DeleteObject(bitmap);
    DeleteDC(dc);
    result
}
