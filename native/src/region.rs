//! Region selection over an in-memory BGRA monitor snapshot. No clipboard,
//! global hooks or temporary image files are involved.
use crate::shell::os_error;
use pyo3::{exceptions::PyValueError, prelude::*, types::PyBytes};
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

fn bitmap_info(w: i32, h: i32) -> BITMAPINFO {
    BITMAPINFO {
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
    }
}

fn byte_count(w: i32, h: i32) -> PyResult<usize> {
    if !(1..=32767).contains(&w)
        || !(1..=32767).contains(&h)
        || w as i64 * h as i64 > 64 * 1024 * 1024
    {
        return Err(PyValueError::new_err("Invalid screenshot dimensions"));
    }
    Ok(w as usize * h as usize * 4)
}

// Caller owns source. Never leave the bitmap selected when reading or freeing it.
unsafe fn snapshot(source: HDC, x: i32, y: i32, w: i32, h: i32, flags: u32) -> PyResult<Vec<u8>> {
    let mut bytes = vec![0; byte_count(w, h)?];
    let dc = CreateCompatibleDC(source);
    if dc.is_null() {
        return Err(os_error());
    }
    let bitmap = CreateCompatibleBitmap(source, w, h);
    if bitmap.is_null() {
        let error = os_error();
        DeleteDC(dc);
        return Err(error);
    }
    let old = SelectObject(dc, bitmap);
    let mut error = None;
    if old.is_null() || BitBlt(dc, 0, 0, w, h, source, x, y, flags) == 0 {
        error = Some(os_error());
    }
    if !old.is_null() {
        SelectObject(dc, old);
    }
    DeleteDC(dc);
    if error.is_none()
        && GetDIBits(
            source,
            bitmap,
            0,
            h as u32,
            bytes.as_mut_ptr().cast(),
            &mut bitmap_info(w, h),
            DIB_RGB_COLORS,
        ) != h
    {
        error = Some(os_error());
    }
    DeleteObject(bitmap);
    error.map_or(Ok(bytes), Err)
}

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
        let info = bitmap_info(w, h);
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
impl RegionSelector {
    fn open(left: i32, top: i32, width: i32, height: i32, bgra: Vec<u8>) -> PyResult<Self> {
        let ui = Rc::new(Overlay {
            width,
            height,
            dim: bgra.iter().map(|v| v - v / 3).collect(),
            original: bgra,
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
}

#[pymethods]
impl RegionSelector {
    #[new]
    fn new(left: i32, top: i32, width: i32, height: i32, bgra: &[u8]) -> PyResult<Self> {
        if bgra.len() != byte_count(width, height)? {
            return Err(PyValueError::new_err("Invalid screenshot dimensions"));
        }
        Self::open(left, top, width, height, bgra.to_vec())
    }

    #[staticmethod]
    fn capture() -> PyResult<Self> {
        unsafe {
            let x = GetSystemMetrics(SM_XVIRTUALSCREEN);
            let y = GetSystemMetrics(SM_YVIRTUALSCREEN);
            let w = GetSystemMetrics(SM_CXVIRTUALSCREEN);
            let h = GetSystemMetrics(SM_CYVIRTUALSCREEN);
            let dc = GetDC(null_mut());
            if dc.is_null() {
                return Err(os_error());
            }
            let image = snapshot(dc, x, y, w, h, SRCCOPY | CAPTUREBLT);
            ReleaseDC(null_mut(), dc);
            Self::open(x, y, w, h, image?)
        }
    }

    fn selected_rgb<'py>(&self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyBytes>>> {
        let Some((left, top, right, bottom)) = self.selection() else {
            return Ok(None);
        };
        let width = (right - left) as usize;
        let len = width * (bottom - top) as usize * 3;
        PyBytes::new_with(py, len, |dst| {
            for (y, row) in (top..bottom).zip(dst.chunks_exact_mut(width * 3)) {
                let start = (y as usize * self.ui.width as usize + left as usize) * 4;
                let pixels = self.ui.original[start..start + width * 4]
                    .as_chunks::<4>()
                    .0
                    .iter();
                for (rgb, bgrx) in row.as_chunks_mut::<3>().0.iter_mut().zip(pixels) {
                    rgb.copy_from_slice(&[bgrx[2], bgrx[1], bgrx[0]]);
                }
            }
            Ok(())
        })
        .map(Some)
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

#[test]
fn offscreen_gdi_uses_top_down_rows_and_source_offsets() {
    // Only paint and copy a test-owned memory bitmap. Never read desktop pixels.
    unsafe {
        let dc = CreateCompatibleDC(null_mut());
        assert!(!dc.is_null());
        let mut ptr = null_mut();
        let bitmap = CreateDIBSection(
            dc,
            &bitmap_info(12, 10),
            DIB_RGB_COLORS,
            &mut ptr,
            null_mut(),
            0,
        );
        assert!(!bitmap.is_null());
        let old = SelectObject(dc, bitmap);
        SetPixel(dc, 2, 1, 0x00112233);
        SetPixel(dc, 9, 8, 0x00aabbcc);
        let pixels = snapshot(dc, 2, 1, 8, 8, SRCCOPY);
        SelectObject(dc, old);
        DeleteObject(bitmap);
        DeleteDC(dc);
        let pixels = pixels.unwrap();
        assert_eq!(&pixels[..3], &[0x11, 0x22, 0x33]);
        assert_eq!(&pixels[252..255], &[0xaa, 0xbb, 0xcc]);
    }
}
