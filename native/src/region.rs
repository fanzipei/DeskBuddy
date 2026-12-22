//! Region selection over an in-memory BGRA monitor snapshot. No clipboard,
//! global hooks or temporary image files are involved.
use crate::shell::os_error;
use pyo3::{exceptions::PyValueError, prelude::*};
use std::{
    cell::Cell,
    mem::size_of,
    ptr::{null, null_mut},
    rc::Rc,
};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::LibraryLoader::GetModuleHandleW,
        UI::{Input::KeyboardAndMouse::*, Shell::*, WindowsAndMessaging::*},
    },
};

type Region = (i32, i32, i32, i32);
struct Overlay {
    width: i32,
    height: i32,
    original: Vec<u8>,
    dim: Vec<u8>,
    start: Cell<Option<(i32, i32)>>,
    end: Cell<(i32, i32)>,
    done: Cell<bool>,
    result: Cell<Option<Region>>,
}
impl Overlay {
    fn bounds(&self) -> Option<Region> {
        let (x, y) = self.start.get()?;
        let (a, b) = self.end.get();
        Some((x.min(a), y.min(b), x.max(a), y.max(b)))
    }
    unsafe fn draw(&self, dc: HDC) {
        let (w, h) = (self.width, self.height);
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
        let paint = |data: &[u8]| {
            SetDIBitsToDevice(
                dc,
                0,
                0,
                w as u32,
                h as u32,
                0,
                0,
                0,
                h as u32,
                data.as_ptr().cast(),
                &info,
                DIB_RGB_COLORS,
            );
        };
        paint(&self.dim);
        if let Some((left, top, right, bottom)) = self.bounds() {
            let saved = SaveDC(dc);
            IntersectClipRect(dc, left, top, right, bottom);
            paint(&self.original);
            RestoreDC(dc, saved);
            let brush = GetStockObject(DC_BRUSH);
            SetDCBrushColor(dc, 0x00a5e377);
            let mut rect = RECT {
                left,
                top,
                right,
                bottom,
            };
            FrameRect(dc, &rect, brush);
            InflateRect(&mut rect, 1, 1);
            FrameRect(dc, &rect, brush);
        }
    }
    unsafe fn finish(&self, h: HWND, region: Option<Region>) {
        if self.done.replace(true) {
            return;
        }
        self.result.set(region);
        if GetCapture() == h {
            ReleaseCapture();
        }
        ShowWindow(h, SW_HIDE);
    }
}
unsafe extern "system" fn proc(
    h: HWND,
    msg: u32,
    wp: WPARAM,
    lp: LPARAM,
    id: usize,
    data: usize,
) -> LRESULT {
    let ptr = data as *const Overlay;
    Rc::increment_strong_count(ptr);
    let ui = Rc::from_raw(ptr);
    if msg == WM_NCDESTROY {
        RemoveWindowSubclass(h, Some(proc), id);
        drop(Rc::from_raw(ptr));
        return DefSubclassProc(h, msg, wp, lp);
    }
    if ui.done.get() {
        return DefSubclassProc(h, msg, wp, lp);
    }
    let point = (
        (lp as i16 as i32).clamp(0, ui.width),
        ((lp >> 16) as i16 as i32).clamp(0, ui.height),
    );
    match msg {
        WM_ERASEBKGND => return 1,
        WM_PAINT | WM_PRINTCLIENT => {
            let mut ps = PAINTSTRUCT::default();
            let dc = if msg == WM_PAINT {
                BeginPaint(h, &mut ps)
            } else {
                wp as HDC
            };
            if !dc.is_null() {
                ui.draw(dc)
            }
            if msg == WM_PAINT {
                EndPaint(h, &ps);
            }
            return 0;
        }
        WM_LBUTTONDOWN => {
            ui.start.set(Some(point));
            ui.end.set(point);
            SetCapture(h);
            return 0;
        }
        WM_MOUSEMOVE if ui.start.get().is_some() => {
            ui.end.set(point);
            InvalidateRect(h, null(), 0);
            return 0;
        }
        WM_LBUTTONUP if ui.start.get().is_some() => {
            ui.end.set(point);
            ui.finish(
                h,
                ui.bounds().filter(|&(l, t, r, b)| r - l >= 8 && b - t >= 8),
            );
            return 0;
        }
        WM_KEYDOWN if wp == VK_ESCAPE as usize => {
            ui.finish(h, None);
            return 0;
        }
        WM_CLOSE | WM_RBUTTONDOWN | WM_CANCELMODE | WM_CAPTURECHANGED | WM_KILLFOCUS => {
            ui.finish(h, None);
            return 0;
        }
        _ => {}
    }
    DefSubclassProc(h, msg, wp, lp)
}
#[pyclass(unsendable)]
pub struct RegionSelector {
    hwnd: Cell<HWND>,
    ui: Rc<Overlay>,
}
impl Drop for RegionSelector {
    fn drop(&mut self) {
        self.close()
    }
}
#[pymethods]
impl RegionSelector {
    #[new]
    fn new(left: i32, top: i32, width: i32, height: i32, bgra: &[u8]) -> PyResult<Self> {
        if !(1..=32767).contains(&width)
            || !(1..=32767).contains(&height)
            || bgra.len() != width as usize * height as usize * 4
        {
            return Err(PyValueError::new_err("Invalid screenshot dimensions"));
        }
        let ui = Rc::new(Overlay {
            width,
            height,
            original: bgra.to_vec(),
            dim: bgra.iter().map(|v| v - v / 3).collect(),
            start: Cell::new(None),
            end: Cell::new((0, 0)),
            done: Cell::new(false),
            result: Cell::new(None),
        });
        unsafe {
            let module = GetModuleHandleW(null());
            let class = w!("DeskBuddy.Region.v6");
            let wc = WNDCLASSW {
                lpfnWndProc: Some(DefWindowProcW),
                hInstance: module,
                lpszClassName: class,
                hCursor: LoadCursorW(null_mut(), IDC_CROSS),
                ..Default::default()
            };
            if RegisterClassW(&wc) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
                return Err(os_error());
            }
            let h = CreateWindowExW(
                WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
                class,
                w!("框选要识别的区域 · Esc 取消"),
                WS_POPUP,
                left,
                top,
                width,
                height,
                null_mut(),
                null_mut(),
                module,
                null(),
            );
            if h.is_null() {
                return Err(os_error());
            }
            let raw = Rc::into_raw(ui.clone());
            if SetWindowSubclass(h, Some(proc), 1, raw as usize) == 0 {
                let error = os_error();
                drop(Rc::from_raw(raw));
                DestroyWindow(h);
                return Err(error);
            }
            ShowWindow(h, SW_SHOW);
            SetForegroundWindow(h);
            SetFocus(h);
            UpdateWindow(h);
            Ok(Self {
                hwnd: Cell::new(h),
                ui,
            })
        }
    }
    #[getter]
    fn handle(&self) -> usize {
        self.hwnd.get() as usize
    }
    fn done(&self) -> bool {
        self.ui.done.get()
    }
    fn selection(&self) -> Option<Region> {
        self.ui.result.get()
    }
    fn close(&self) {
        let h = self.hwnd.replace(null_mut());
        if !h.is_null() {
            unsafe {
                self.ui.finish(h, None);
                DestroyWindow(h);
            }
        }
    }
}
