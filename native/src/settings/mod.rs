//! Native DeskBuddy settings. Callbacks only enqueue control identifiers.
//! In particular neither key contents nor verification codes enter the queue.
mod layout;
mod view;
use crate::panel::view::{bgr, colors, px, Canvas, Resources};
use crate::shell::{os_error, read, set, wide};
use layout::*;
use pyo3::{exceptions::PyValueError, prelude::*};
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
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
        UI::{
            Controls::{Dialogs::*, *},
            HiDpi::*,
            Input::KeyboardAndMouse::*,
            Shell::*,
            WindowsAndMessaging::*,
        },
    },
};
const STYLE: u32 = WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN;
const ID: usize = 100;
type Key = &'static str;
struct Widget {
    hwnd: HWND,
    key: Key,
    kind: Key,
    choices: RefCell<Vec<String>>,
    // Display the last saved model even when the server is offline or
    // refreshing. Never treat that label as a newly fetched model.
    fallback: RefCell<String>,
}
impl Widget {
    unsafe fn value(&self) -> String {
        match self.kind {
            CHECK => {
                (SendMessageW(self.hwnd, BM_GETCHECK, 0, 0) == BST_CHECKED as isize).to_string()
            }
            COMBO => {
                let i = SendMessageW(self.hwnd, CB_GETCURSEL, 0, 0) as usize;
                self.choices
                    .borrow()
                    .get(i)
                    .cloned()
                    .unwrap_or_else(|| self.fallback.borrow().clone())
            }
            _ => read(self.hwnd),
        }
    }
    unsafe fn assign(&self, value: &str) {
        match self.kind {
            CHECK => {
                SendMessageW(self.hwnd, BM_SETCHECK, usize::from(value == "true"), 0);
            }
            COMBO => {
                let mut index = self
                    .choices
                    .borrow()
                    .iter()
                    .position(|s| s == value)
                    .unwrap_or(usize::MAX);
                // A dropdown list ignores the cue banner on some Windows themes.
                // Its disabled display row must never enter the selectable model IDs.
                if self.key == "model_id" && self.choices.borrow().is_empty() {
                    SendMessageW(self.hwnd, CB_RESETCONTENT, 0, 0);
                    if !value.is_empty() {
                        SendMessageW(self.hwnd, CB_ADDSTRING, 0, wide(value).as_ptr() as isize);
                        index = 0;
                    }
                }
                self.fallback.replace(value.to_string());
                SendMessageW(self.hwnd, CB_SETCURSEL, index, 0);
                SendMessageW(self.hwnd, CB_SETCUEBANNER, 0, wide(value).as_ptr() as isize);
            }
            _ => set(self.hwnd, value),
        }
        InvalidateRect(self.hwnd, null(), 0);
    }
}
struct Ui {
    hwnd: HWND,
    host: HWND,
    icon: Cell<HICON>,
    widgets: Vec<Widget>,
    gfx: RefCell<Resources>,
    scale: Cell<f32>,
    dark: bool,
    closed: Cell<bool>,
    syncing: Cell<bool>,
    moving: Cell<bool>,
    page: Cell<Page>,
    offset: Cell<i32>,
    maximum: Cell<i32>,
    default_api: Cell<bool>,
    verify: Cell<bool>,
    notes: Cell<usize>,
    qr: RefCell<Vec<u8>>,
    labels: RefCell<HashMap<String, String>>,
    queue: RefCell<Vec<Key>>,
}
impl Ui {
    fn widget(&self, key: &str) -> Option<&Widget> {
        self.widgets.iter().find(|w| w.key == key)
    }
    fn event(&self, key: Key) {
        if !self.syncing.get() && !self.closed.get() {
            let mut q = self.queue.borrow_mut();
            if q.last() != Some(&key) || matches!(key, "api_add" | "collect") {
                q.push(key)
            }
        }
    }
    fn px(&self, n: i32) -> i32 {
        px(n, self.scale.get())
    }
    fn logical(&self, n: i32) -> i32 {
        (n as f32 / self.scale.get()).round() as i32
    }
    unsafe fn size(&self, hwnd: HWND) -> (i32, i32) {
        let mut r = RECT::default();
        GetClientRect(hwnd, &mut r);
        (self.logical(r.right), self.logical(r.bottom))
    }
    unsafe fn content(&self) -> Layout {
        Layout::page(
            self.page.get(),
            self.size(self.host).0,
            !self.qr.borrow().is_empty(),
            self.verify.get(),
            self.default_api.get(),
            self.notes.get(),
        )
    }
    unsafe fn shell(&self) -> Layout {
        let (w, h) = self.size(self.hwnd);
        Layout::shell(w, h)
    }
    unsafe fn invalidate(&self) {
        if self.closed.get() {
            return;
        }
        InvalidateRect(self.hwnd, null(), 0);
        InvalidateRect(self.host, null(), 0);
    }
    unsafe fn fonts(&self, s: f32) {
        self.scale.set(s);
        let new = Resources::new(s);
        for widget in &self.widgets {
            let h = widget.hwnd;
            SendMessageW(h, WM_SETFONT, new.editor_font() as usize, 0);
            if widget.kind == COMBO {
                SendMessageW(h, CB_SETITEMHEIGHT, usize::MAX, self.px(26) as isize);
                SendMessageW(h, CB_SETITEMHEIGHT, 0, self.px(28) as isize);
            }
        }
        self.gfx.replace(new);
    }
    unsafe fn layout(&self) {
        if self.closed.get() || self.moving.replace(true) {
            return;
        }
        let (w, h) = self.size(self.hwnd);
        let viewport = (h - FOOT).max(1);
        MoveWindow(
            self.host,
            self.px(LEFT),
            0,
            self.px((w - LEFT).max(1)),
            self.px(viewport),
            1,
        );
        let height = self.content().height;
        let maximum = (height - viewport).max(0);
        self.maximum.set(maximum);
        let offset = self.offset.get().clamp(0, maximum);
        self.offset.set(offset);
        let scroll = SCROLLINFO {
            cbSize: size_of::<SCROLLINFO>() as u32,
            fMask: SIF_RANGE | SIF_POS | SIF_PAGE,
            nMin: 0,
            nMax: height - 1,
            nPage: viewport as u32,
            nPos: offset,
            ..Default::default()
        };
        SetScrollInfo(self.host, SB_VERT, &scroll, 1);
        let shell = self.shell();
        let content = self.content();
        for widget in &self.widgets {
            let child = GetParent(widget.hwnd) == self.host;
            let controls = if child {
                &content.controls
            } else {
                &shell.controls
            };
            let Some(control) = controls.iter().find(|c| c.key == widget.key) else {
                ShowWindow(widget.hwnd, SW_HIDE);
                continue;
            };
            let (mut x, mut y, mut width, mut height) = control.area;
            if child {
                y -= offset
            }
            match widget.kind {
                EDIT | PASS => {
                    x += 10;
                    y += 7;
                    width -= 20;
                    height = 23
                }
                COMBO => {
                    y += 2;
                    height = 290
                }
                _ => {}
            }
            SetWindowPos(
                widget.hwnd,
                null_mut(),
                self.px(x),
                self.px(y),
                self.px(width.max(1)),
                self.px(height),
                SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            );
        }
        self.invalidate();
        self.moving.set(false);
    }
    unsafe fn scroll(&self, n: i32) {
        let pos = n.clamp(0, self.maximum.get());
        if self.offset.replace(pos) != pos {
            self.layout()
        }
    }
    unsafe fn tab(&self, h: HWND) {
        let mut order = self.shell().controls;
        let bottom = order.split_off(NAV.len());
        order.extend(self.content().controls);
        order.extend(bottom);
        let Some(mut index) = order
            .iter()
            .position(|c| self.widget(c.key).is_some_and(|w| w.hwnd == h))
        else {
            return;
        };
        let step = if GetKeyState(VK_SHIFT as i32) < 0 {
            order.len() - 1
        } else {
            1
        };
        for _ in 0..order.len() {
            index = (index + step) % order.len();
            let next = order[index];
            let Some(w) = self.widget(next.key) else {
                continue;
            };
            if IsWindowEnabled(w.hwnd) == 0 {
                continue;
            }
            if GetParent(w.hwnd) == self.host {
                let y = next.area.1;
                let bottom = y + next.area.3 + 8;
                let viewport = self.size(self.host).1;
                if y < self.offset.get() {
                    self.scroll(y - 8)
                } else if bottom > self.offset.get() + viewport {
                    self.scroll(bottom - viewport)
                }
            }
            SetFocus(w.hwnd);
            return;
        }
    }
}
unsafe fn widgets(hwnd: HWND, host: HWND) -> PyResult<Vec<Widget>> {
    let mut result = Vec::<Widget>::new();
    let mut layouts = vec![(hwnd, Layout::shell(980, 680))];
    for page in [
        Page::Overview,
        Page::General,
        Page::Calendar,
        Page::Touch,
        Page::Profiles,
        Page::Routes,
        Page::News,
        Page::Wechat,
    ] {
        layouts.push((host, Layout::page(page, 770, true, true, false, 3)));
    }
    for (parent, layout) in layouts {
        for c in layout.controls {
            if result.iter().any(|w| w.key == c.key) {
                continue;
            }
            let (class, style) = match c.kind {
                EDIT => ("EDIT", ES_AUTOHSCROLL as u32),
                PASS => ("EDIT", (ES_PASSWORD | ES_AUTOHSCROLL) as u32),
                COMBO => ("COMBOBOX", CBS_DROPDOWNLIST as u32 | WS_VSCROLL),
                CHECK => ("BUTTON", BS_AUTOCHECKBOX as u32),
                _ => ("BUTTON", BS_OWNERDRAW as u32),
            };
            let text = if matches!(c.kind, BTN | CHECK) {
                c.title
            } else {
                ""
            };
            let h = CreateWindowExW(
                0,
                wide(class).as_ptr(),
                wide(text).as_ptr(),
                WS_CHILD | WS_TABSTOP | style,
                0,
                0,
                1,
                1,
                parent,
                (ID + result.len()) as HMENU,
                GetModuleHandleW(null()),
                null(),
            );
            if h.is_null() {
                return Err(os_error());
            }
            result.push(Widget {
                hwnd: h,
                key: c.key,
                kind: c.kind,
                choices: RefCell::default(),
                fallback: RefCell::default(),
            });
        }
    }
    Ok(result)
}
unsafe fn attach(hwnd: HWND, form: &Rc<Ui>) -> PyResult<()> {
    let ptr = Rc::into_raw(form.clone());
    if SetWindowSubclass(hwnd, Some(proc), 1, ptr as usize) == 0 {
        drop(Rc::from_raw(ptr));
        return Err(os_error());
    }
    Ok(())
}
unsafe extern "system" fn proc(
    hwnd: HWND,
    msg: u32,
    wp: WPARAM,
    lp: LPARAM,
    id: usize,
    data: usize,
) -> LRESULT {
    let ptr = data as *const Ui;
    Rc::increment_strong_count(ptr);
    let ui = Rc::from_raw(ptr);
    if msg == WM_NCDESTROY {
        RemoveWindowSubclass(hwnd, Some(proc), id);
        drop(Rc::from_raw(ptr));
        return DefSubclassProc(hwnd, msg, wp, lp);
    }
    if ui.closed.get() {
        return DefSubclassProc(hwnd, msg, wp, lp);
    }
    let main = hwnd == ui.hwnd;
    let panel = hwnd == ui.host;
    let widget = if main || panel {
        None
    } else {
        ui.widgets
            .get((GetDlgCtrlID(hwnd) as usize).wrapping_sub(ID))
    };
    if msg == WM_KEYDOWN {
        let key = wp as u16;
        let ctrl = GetKeyState(VK_CONTROL as i32) < 0;
        if ctrl && key == b'S' as u16 {
            if lp & (1 << 30) == 0 {
                ui.event("save")
            }
            return 0;
        }
        if key == VK_TAB {
            ui.tab(hwnd);
            return 0;
        }
        if key == VK_ESCAPE {
            if widget.is_some_and(|w| w.kind == COMBO)
                && SendMessageW(hwnd, CB_GETDROPPEDSTATE, 0, 0) != 0
            {
                return DefSubclassProc(hwnd, msg, wp, lp);
            }
            ui.event("close");
            return 0;
        }
        if key == VK_RETURN {
            if let Some(w) = widget {
                match w.key {
                    "model_base" | "model_key" => {
                        ui.event("refresh_models");
                        return 0;
                    }
                    "code" => {
                        ui.event("verify_code");
                        return 0;
                    }
                    _ if w.kind == BTN => {
                        if lp & (1 << 30) == 0 {
                            ui.event(w.key)
                        }
                        return 0;
                    }
                    _ => {}
                }
            }
        }
        if matches!(key, VK_NEXT | VK_PRIOR) && !widget.is_some_and(|w| w.kind == COMBO) {
            ui.scroll(
                ui.offset.get() + (if key == VK_NEXT { 1 } else { -1 }) * (ui.size(ui.host).1 - 45),
            );
            return 0;
        }
    }
    if msg == WM_MOUSEWHEEL {
        if widget.is_some_and(|w| w.kind == COMBO)
            && SendMessageW(hwnd, CB_GETDROPPEDSTATE, 0, 0) != 0
        {
            return DefSubclassProc(hwnd, msg, wp, lp);
        }
        ui.scroll(ui.offset.get() - ((wp >> 16) as i16 as i32) * 60 / 120);
        return 0;
    }
    if let Some(w) = widget {
        match msg {
            WM_CHAR if wp == 1 && matches!(w.kind, EDIT | PASS) => {
                SendMessageW(hwnd, EM_SETSEL, 0, -1);
                return 0;
            }
            WM_CHAR if matches!(wp, 9 | 13 | 19 | 27) => return 0,
            WM_PAINT | WM_PRINTCLIENT if w.kind == CHECK => {
                let mut ps = PAINTSTRUCT::default();
                let dc = if msg == WM_PAINT {
                    BeginPaint(hwnd, &mut ps)
                } else {
                    wp as HDC
                };
                if !dc.is_null() {
                    ui.draw_check(w, dc)
                }
                if msg == WM_PAINT {
                    EndPaint(hwnd, &ps);
                }
                return 0;
            }
            WM_SETFOCUS | WM_KILLFOCUS => {
                ui.invalidate();
                InvalidateRect(hwnd, null(), 0);
            }
            _ => {}
        }
        return DefSubclassProc(hwnd, msg, wp, lp);
    }
    match msg {
        WM_CLOSE => {
            ui.event("close");
            return 0;
        }
        WM_SIZE if main && wp != SIZE_MINIMIZED as usize => {
            ui.layout();
            return 0;
        }
        WM_DPICHANGED if main => {
            let r = &*(lp as *const RECT);
            ui.fonts(((wp & 0xffff) as f32 / 96.).clamp(0.5, 6.));
            SetWindowPos(
                hwnd,
                null_mut(),
                r.left,
                r.top,
                r.right - r.left,
                r.bottom - r.top,
                SWP_NOZORDER | SWP_NOACTIVATE,
            );
            return 0;
        }
        WM_GETMINMAXINFO if main => {
            let info = &mut *(lp as *mut MINMAXINFO);
            info.ptMinTrackSize = POINT {
                x: ui.px(820),
                y: ui.px(510),
            };
            return 0;
        }
        WM_VSCROLL if panel => {
            let mut info = SCROLLINFO {
                cbSize: size_of::<SCROLLINFO>() as u32,
                fMask: SIF_ALL,
                ..Default::default()
            };
            GetScrollInfo(hwnd, SB_VERT, &mut info);
            let old = ui.offset.get();
            ui.scroll(match (wp & 0xffff) as i32 {
                SB_THUMBPOSITION | SB_THUMBTRACK => info.nTrackPos,
                SB_LINEUP => old - 30,
                SB_LINEDOWN => old + 30,
                SB_PAGEUP => old - info.nPage as i32,
                SB_PAGEDOWN => old + info.nPage as i32,
                SB_TOP => 0,
                SB_BOTTOM => ui.maximum.get(),
                _ => old,
            });
            return 0;
        }
        WM_COMMAND if lp != 0 => {
            let index = (wp & 0xffff).wrapping_sub(ID);
            if let Some(w) = ui.widgets.get(index) {
                let code = (wp >> 16) as u32;
                let changed = match w.kind {
                    EDIT | PASS => code == EN_CHANGE,
                    COMBO => code == CBN_SELCHANGE,
                    _ => code == BN_CLICKED,
                };
                if changed {
                    ui.event(w.key);
                    if w.kind == CHECK {
                        InvalidateRect(w.hwnd, null(), 0);
                    }
                    if w.key.starts_with("screen_") {
                        ui.invalidate()
                    }
                }
            }
            return 0;
        }
        WM_CTLCOLOREDIT | WM_CTLCOLORSTATIC | WM_CTLCOLORLISTBOX | WM_CTLCOLORBTN => {
            let dc = wp as HDC;
            let c = colors(ui.dark);
            let field = if msg == WM_CTLCOLORBTN {
                c.paper
            } else {
                c.field
            };
            SetBkColor(dc, bgr(field));
            SetDCBrushColor(dc, bgr(field));
            SetTextColor(dc, bgr(c.ink));
            return GetStockObject(DC_BRUSH) as isize;
        }
        WM_DRAWITEM if lp != 0 => {
            ui.draw_button(&*(lp as *const DRAWITEMSTRUCT));
            return 1;
        }
        WM_ERASEBKGND => return 1,
        WM_PAINT | WM_PRINTCLIENT => {
            let mut ps = PAINTSTRUCT::default();
            let dc = if msg == WM_PAINT {
                BeginPaint(hwnd, &mut ps)
            } else {
                wp as HDC
            };
            if !dc.is_null() {
                ui.paint(hwnd, dc)
            }
            if msg == WM_PAINT {
                EndPaint(hwnd, &ps);
            }
            return 0;
        }
        _ => {}
    }
    DefSubclassProc(hwnd, msg, wp, lp)
}
#[pyclass(unsendable)]
pub struct SettingsWindow {
    inner: Rc<Ui>,
}
impl Drop for SettingsWindow {
    fn drop(&mut self) {
        self.close()
    }
}
impl SettingsWindow {
    fn lookup(&self, key: &str) -> PyResult<&Widget> {
        if self.inner.closed.get() {
            return Err(PyValueError::new_err("Window closed"));
        }
        self.inner
            .widget(key)
            .ok_or_else(|| PyValueError::new_err(format!("Unknown setting: {key}")))
    }
}
#[pymethods]
impl SettingsWindow {
    #[new]
    fn new(dark: bool, icon: &str) -> PyResult<Self> {
        unsafe {
            let module = GetModuleHandleW(null());
            let class = w!("DeskBuddy.Settings.v6");
            let wc = WNDCLASSW {
                lpfnWndProc: Some(DefWindowProcW),
                hInstance: module,
                lpszClassName: class,
                hCursor: LoadCursorW(null_mut(), IDC_ARROW),
                ..Default::default()
            };
            if RegisterClassW(&wc) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
                return Err(os_error());
            }
            let mut work = RECT::default();
            if SystemParametersInfoW(SPI_GETWORKAREA, 0, (&mut work as *mut RECT).cast(), 0) == 0 {
                return Err(os_error());
            }
            let w = work.right - work.left;
            let h = work.bottom - work.top;
            let s = (GetDpiForSystem() as f32 / 96.)
                .min(w as f32 / 850.)
                .min(h as f32 / 550.)
                .clamp(0.5, 6.);
            let dw = px(990, s).min(w - 12);
            let dh = px(712, s).min(h - 16);
            let hwnd = CreateWindowExW(
                0,
                class,
                w!("DeskBuddy 设置"),
                STYLE,
                work.left + (w - dw) / 2,
                work.top + (h - dh) / 2,
                dw,
                dh,
                null_mut(),
                null_mut(),
                module,
                null(),
            );
            if hwnd.is_null() {
                return Err(os_error());
            }
            let host = CreateWindowExW(
                0,
                class,
                w!(""),
                WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN | WS_VSCROLL,
                0,
                0,
                1,
                1,
                hwnd,
                10 as HMENU,
                module,
                null(),
            );
            if host.is_null() {
                let e = os_error();
                DestroyWindow(hwnd);
                return Err(e);
            }
            let widgets = match widgets(hwnd, host) {
                Ok(w) => w,
                Err(e) => {
                    DestroyWindow(hwnd);
                    return Err(e);
                }
            };
            let out = Self {
                inner: Rc::new(Ui {
                    hwnd,
                    host,
                    icon: Cell::new(null_mut()),
                    widgets,
                    dark,
                    scale: Cell::new(s),
                    closed: Cell::new(false),
                    moving: Cell::new(false),
                    syncing: Cell::new(false),
                    page: Cell::new(Page::Overview),
                    offset: Cell::new(0),
                    maximum: Cell::new(0),
                    default_api: Cell::new(true),
                    verify: Cell::new(false),
                    notes: Cell::new(0),
                    queue: RefCell::default(),
                    labels: RefCell::default(),
                    qr: RefCell::default(),
                    gfx: RefCell::new(Resources::new(s)),
                }),
            };
            let ui = &out.inner;
            attach(hwnd, ui)?;
            attach(host, ui)?;
            for widget in &ui.widgets {
                attach(widget.hwnd, ui)?
            }
            ui.fonts(s);
            out.set_icon(icon);
            ui.layout();
            Ok(out)
        }
    }
    fn set_icon(&self, path: &str) {
        if self.inner.closed.get() {
            return;
        }
        unsafe {
            let icon = LoadImageW(
                null_mut(),
                wide(path).as_ptr(),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            );
            if !icon.is_null() {
                for id in [ICON_SMALL, ICON_BIG] {
                    SendMessageW(self.inner.hwnd, WM_SETICON, id as usize, icon as isize);
                }
                let old = self.inner.icon.replace(icon);
                if !old.is_null() {
                    DestroyIcon(old);
                }
            }
        }
    }
    #[getter]
    fn handle(&self) -> usize {
        if self.inner.closed.get() {
            0
        } else {
            self.inner.hwnd as usize
        }
    }
    fn close(&self) {
        let ui = &self.inner;
        if !ui.closed.replace(true) {
            unsafe {
                DestroyWindow(ui.hwnd);
                let icon = ui.icon.replace(null_mut());
                if !icon.is_null() {
                    DestroyIcon(icon);
                }
            }
        }
    }
    fn show(&self) {
        if self.handle() == 0 {
            return;
        }
        unsafe {
            let h = self.inner.hwnd;
            ShowWindow(
                h,
                if IsIconic(h) != 0 {
                    SW_RESTORE
                } else {
                    SW_SHOW
                },
            );
            SetForegroundWindow(h);
        }
    }
    fn resize(&self, w: i32, h: i32) {
        let f = &self.inner;
        if self.handle() != 0 {
            unsafe {
                SetWindowPos(
                    f.hwnd,
                    null_mut(),
                    0,
                    0,
                    f.px(w),
                    f.px(h),
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOMOVE,
                );
            }
        }
    }
    fn select(&self, page: &str) -> PyResult<()> {
        let ui = &self.inner;
        let next =
            Page::from(page).ok_or_else(|| PyValueError::new_err("Unknown settings page"))?;
        if ui.page.replace(next) != next {
            ui.offset.set(0)
        }
        if !ui.closed.get() {
            unsafe {
                ui.layout();
                RedrawWindow(
                    ui.hwnd,
                    null(),
                    null_mut(),
                    RDW_INVALIDATE | RDW_ALLCHILDREN,
                );
            }
        }
        Ok(())
    }
    fn events(&self) -> Vec<Key> {
        std::mem::take(&mut self.inner.queue.borrow_mut())
    }
    fn fields(&self) -> Vec<(Key, Key)> {
        self.inner.widgets.iter().map(|w| (w.key, w.kind)).collect()
    }
    fn get(&self, key: &str) -> PyResult<String> {
        unsafe { Ok(self.lookup(key)?.value()) }
    }
    fn set(&self, key: &str, value: &str) -> PyResult<()> {
        let w = self.lookup(key)?;
        self.inner.syncing.set(true);
        unsafe { w.assign(value) }
        self.inner.syncing.set(false);
        Ok(())
    }
    fn choices(&self, key: &str, choices: Vec<String>) -> PyResult<()> {
        let w = self.lookup(key)?;
        if w.kind != COMBO {
            return Err(PyValueError::new_err("Dropdown expected"));
        }
        self.inner.syncing.set(true);
        unsafe {
            let previous = w.value();
            SendMessageW(w.hwnd, CB_RESETCONTENT, 0, 0);
            for s in &choices {
                SendMessageW(w.hwnd, CB_ADDSTRING, 0, wide(s).as_ptr() as isize);
            }
            w.choices.replace(choices);
            w.assign(&previous);
        }
        self.inner.syncing.set(false);
        Ok(())
    }
    fn enable(&self, key: &str, enabled: bool) -> PyResult<()> {
        let w = self.lookup(key)?;
        unsafe {
            EnableWindow(w.hwnd, enabled as i32);
            InvalidateRect(w.hwnd, null(), 0);
        }
        Ok(())
    }
    fn focus(&self, key: &str) -> PyResult<()> {
        let w = self.lookup(key)?;
        unsafe {
            SetFocus(w.hwnd);
            if matches!(w.kind, EDIT | PASS) {
                SendMessageW(w.hwnd, EM_SETSEL, 0, -1);
            }
        }
        Ok(())
    }
    fn control(&self, key: &str) -> PyResult<usize> {
        Ok(self.lookup(key)?.hwnd as usize)
    }
    fn bounds(&self, key: &str) -> PyResult<(i32, i32, i32, i32, bool)> {
        let w = self.lookup(key)?;
        let mut rect = RECT::default();
        unsafe {
            GetWindowRect(w.hwnd, &mut rect);
            let margin = if matches!(w.kind, EDIT | PASS) {
                self.inner.px(10)
            } else {
                0
            };
            Ok((
                rect.left - margin,
                rect.top,
                rect.right - rect.left + margin * 2,
                rect.bottom - rect.top,
                IsWindowVisible(w.hwnd) != 0,
            ))
        }
    }
    fn label(&self, key: String, text: String) {
        let f = &self.inner;
        if f.labels.borrow().get(&key) == Some(&text) {
            return;
        }
        f.labels.borrow_mut().insert(key, text);
        unsafe { f.invalidate() }
    }
    fn options(&self, default_api: bool, verify: bool, notes: usize) {
        let f = &self.inner;
        if (f.default_api.get(), f.verify.get(), f.notes.get()) != (default_api, verify, notes) {
            f.default_api.set(default_api);
            f.verify.set(verify);
            f.notes.set(notes);
            unsafe { f.layout() }
        }
    }
    fn set_qr(&self, modules: Vec<u8>) -> PyResult<()> {
        let side = (modules.len() as f64).sqrt() as usize;
        if side * side != modules.len() || side > 200 {
            return Err(PyValueError::new_err("Invalid QR matrix"));
        }
        let f = &self.inner;
        f.qr.replace(modules);
        if f.page.get() == Page::Wechat {
            f.offset.set(0)
        }
        unsafe { f.layout() }
        Ok(())
    }
    fn confirm(&self, py: Python<'_>, title: &str, message: &str) -> bool {
        let h = self.handle();
        if h == 0 {
            return false;
        }
        let title = wide(title);
        let body = wide(message);
        py.detach(move || unsafe {
            MessageBoxW(
                h as HWND,
                body.as_ptr(),
                title.as_ptr(),
                MB_YESNO | MB_DEFBUTTON2 | MB_ICONWARNING | MB_SETFOREGROUND,
            ) == IDYES
        })
    }
    fn export_path(&self, py: Python<'_>) -> String {
        let h = self.handle();
        if h == 0 {
            return String::new();
        }
        py.detach(move || unsafe {
            let mut buf = wide("DeskBuddy.ics");
            buf.resize(32768, 0);
            let filter = wide("日历\0*.ics\0");
            let mut dialog = OPENFILENAMEW {
                lStructSize: size_of::<OPENFILENAMEW>() as u32,
                hwndOwner: h as HWND,
                lpstrFilter: filter.as_ptr(),
                lpstrFile: buf.as_mut_ptr(),
                nMaxFile: buf.len() as u32,
                lpstrTitle: w!("导出日历"),
                lpstrDefExt: w!("ics"),
                Flags: OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR,
                ..Default::default()
            };
            if GetSaveFileNameW(&mut dialog) == 0 {
                return String::new();
            }
            String::from_utf16_lossy(&buf[..buf.iter().position(|&x| x == 0).unwrap_or(buf.len())])
        })
    }
}
