//! Win32 calendar dialogs. All child handles and GDI objects live on the
//! desktop thread. Commands are drained after native dispatch, outside WndProc.
mod edit;
mod view;

use crate::panel::view::{bgr, colors, px, Canvas, Resources};
use crate::shell::{os_error, read, set, wide};
use pyo3::{exceptions::PyValueError, prelude::*};
use std::{
    cell::{Cell, RefCell},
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
            Input::{Ime::*, KeyboardAndMouse::*},
            Shell::*,
            WindowsAndMessaging::*,
        },
    },
};

const HINT: i32 = 10;
const SAVE: i32 = 11;
const CANCEL: i32 = 12;
const DELETE: i32 = 13;
const TITLE: i32 = 20;
const START: i32 = 21;
const TIME: i32 = 22;
const ALL_DAY: i32 = 23;
const HAS_END: i32 = 24;
const END: i32 = 25;
const END_TIME: i32 = 26;
const REMIND: i32 = 27;
const MINUTES: i32 = 28;
const LOCATION: i32 = 29;
const REPEAT: i32 = 30;
const HAS_UNTIL: i32 = 31;
const UNTIL: i32 = 32;
const NOTES: i32 = 33;
const INPUT: i32 = 40;
const PASTE: i32 = 41;
const SNIP: i32 = 42;
const FILE: i32 = 43;
const RESET: i32 = 44;
const UNDO: i32 = 45;
const FIRST: i32 = 50;
const LAST: i32 = 53;
const STYLE: u32 = WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN;
type Command = (&'static str, String);
type Attachment = (String, Vec<u8>);
fn value_error(s: &str) -> PyErr {
    PyValueError::new_err(s.to_string())
}
fn lines(s: &str) -> String {
    s.replace("\r\n", "\n").replace('\n', "\r\n")
}

struct Form {
    hwnd: HWND,
    icon: Cell<HICON>,
    editor: bool,
    handles: RefCell<Vec<(i32, HWND)>>,
    gfx: RefCell<Resources>,
    dark: Cell<bool>,
    scale: Cell<f32>,
    closed: Cell<bool>,
    busy: Cell<bool>,
    series: Cell<bool>,
    previous: Cell<Option<chrono::NaiveDateTime>>,
    queue: RefCell<Vec<Command>>,
    attachments: RefCell<Vec<Attachment>>,
    error: RefCell<String>,
}
impl Form {
    fn get(&self, id: i32) -> HWND {
        if self.closed.get() {
            return null_mut();
        }
        unsafe { GetDlgItem(self.hwnd, id) }
    }
    fn main_id(&self) -> i32 {
        if self.editor {
            TITLE
        } else {
            INPUT
        }
    }
    fn send(&self, key: &'static str, data: String) {
        self.queue.borrow_mut().push((key, data))
    }
    fn invalidate(&self) {
        if !self.closed.get() {
            unsafe {
                InvalidateRect(self.hwnd, null(), 0);
            }
        }
    }
    unsafe fn child(
        self: &Rc<Self>,
        id: i32,
        class: &str,
        label: &str,
        style: u32,
    ) -> PyResult<HWND> {
        let hwnd = CreateWindowExW(
            0,
            wide(class).as_ptr(),
            wide(label).as_ptr(),
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | style,
            0,
            0,
            1,
            1,
            self.hwnd,
            id as HMENU,
            GetModuleHandleW(null()),
            null(),
        );
        if hwnd.is_null() {
            return Err(os_error());
        }
        attach(hwnd, self)?;
        self.handles.borrow_mut().push((id, hwnd));
        Ok(hwnd)
    }
    unsafe fn field(self: &Rc<Self>, id: i32, limit: usize) -> PyResult<()> {
        let multi = matches!(id, NOTES | INPUT | HINT);
        let style = if multi {
            (ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN) as u32 | WS_VSCROLL
        } else {
            ES_AUTOHSCROLL as u32
        };
        let extra = match id {
            MINUTES => ES_NUMBER,
            HINT => ES_READONLY,
            _ => 0,
        };
        let h = self.child(id, "EDIT", "", style | extra as u32)?;
        SendMessageW(h, EM_LIMITTEXT, limit, 0);
        Ok(())
    }
    unsafe fn button(self: &Rc<Self>, id: i32, label: &str) -> PyResult<()> {
        self.child(id, "BUTTON", label, BS_OWNERDRAW as u32)?;
        Ok(())
    }
    unsafe fn setup(self: &Rc<Self>) -> PyResult<()> {
        if self.editor {
            self.child(HINT, "STATIC", "保存后自动同步到日历屏。", 0)?;
            self.field(TITLE, 320)?;
            for (id, label) in [
                (START, ""),
                (TIME, ""),
                (ALL_DAY, "全天"),
                (HAS_END, "结束时间"),
                (END, ""),
                (END_TIME, ""),
                (REMIND, "提醒"),
            ] {
                if label.is_empty() {
                    self.picker(id)?
                } else {
                    self.child(id, "BUTTON", label, BS_AUTOCHECKBOX as u32)?;
                }
            }
            self.field(MINUTES, 5)?;
            self.field(LOCATION, 600)?;
            let combo = self.child(REPEAT, "COMBOBOX", "", CBS_DROPDOWNLIST as u32 | WS_VSCROLL)?;
            for s in ["不重复", "每天", "每周", "每月"] {
                SendMessageW(combo, CB_ADDSTRING, 0, wide(s).as_ptr() as isize);
            }
            self.child(HAS_UNTIL, "BUTTON", "截至", BS_AUTOCHECKBOX as u32)?;
            self.picker(UNTIL)?;
            self.field(NOTES, 0)?;
            self.button(DELETE, "删除此日程")?;
            self.button(CANCEL, "取消")?;
            self.button(SAVE, "保存修改")?;
        } else {
            self.field(HINT, 0)?;
            self.field(INPUT, 0)?;
            for i in FIRST..=LAST {
                self.button(i, "")?;
                ShowWindow(self.get(i), SW_HIDE);
            }
            for (id, label) in [
                (PASTE, "粘贴"),
                (SNIP, "截图"),
                (FILE, "文件"),
                (RESET, "新话题"),
                (SAVE, "理解并加入"),
                (UNDO, "撤销上次"),
            ] {
                self.button(id, label)?;
            }
            DragAcceptFiles(self.hwnd, 1);
            DragAcceptFiles(self.get(INPUT), 1);
        }
        Ok(())
    }
    unsafe fn picker(self: &Rc<Self>, id: i32) -> PyResult<()> {
        let time = matches!(id, TIME | END_TIME);
        let h = self.child(
            id,
            "SysDateTimePick32",
            "",
            if time {
                DTS_TIMEFORMAT
            } else {
                DTS_SHORTDATEFORMAT
            },
        )?;
        let format = if time {
            "HH:mm"
        } else {
            "yyyy 年 MM 月 dd 日"
        };
        SendMessageW(h, DTM_SETFORMATW, 0, wide(format).as_ptr() as isize);
        Ok(())
    }
    unsafe fn click(&self, id: i32) {
        if self.busy.get() {
            return;
        }
        let command = match id {
            SAVE => {
                if self.editor {
                    "save"
                } else {
                    "submit"
                }
            }
            DELETE => "delete",
            CANCEL => {
                self.dismiss();
                return;
            }
            PASTE => "paste",
            SNIP => "capture",
            FILE => "file",
            RESET => "reset",
            UNDO => "undo",
            FIRST..=LAST => {
                self.send("remove", (id - FIRST).to_string());
                return;
            }
            HAS_UNTIL | REMIND | HAS_END | ALL_DAY | REPEAT => {
                self.controls();
                return;
            }
            _ => return,
        };
        if self.editor && (id == SAVE || id == DELETE) {
            self.busy.set(true)
        }
        self.send(command, String::new());
    }
    unsafe fn dismiss(&self) {
        if self.editor && self.busy.get() {
            return;
        }
        ShowWindow(self.hwnd, SW_HIDE);
        if self.editor {
            self.send("cancel", String::new())
        }
    }
    unsafe fn tab(&self, hwnd: HWND) {
        let list = self.handles.borrow().clone();
        let Some(mut i) = list.iter().position(|v| v.1 == hwnd) else {
            return;
        };
        let step = if GetKeyState(VK_SHIFT as i32) < 0 {
            list.len() - 1
        } else {
            1
        };
        for _ in 0..list.len() {
            i = (i + step) % list.len();
            let (id, h) = list[i];
            if id != HINT && IsWindowVisible(h) != 0 && IsWindowEnabled(h) != 0 {
                SetFocus(h);
                break;
            }
        }
    }
    unsafe fn dropped(&self, handle: HDROP) {
        if !self.editor && !self.busy.get() {
            for i in 0..DragQueryFileW(handle, u32::MAX, null_mut(), 0).min(5) {
                let n = DragQueryFileW(handle, i, null_mut(), 0);
                let mut buf = vec![0; n as usize + 1];
                if DragQueryFileW(handle, i, buf.as_mut_ptr(), n + 1) == n {
                    self.send("attach", String::from_utf16_lossy(&buf[..n as usize]));
                }
            }
        }
        DragFinish(handle);
    }
}

unsafe fn attach(hwnd: HWND, form: &Rc<Form>) -> PyResult<()> {
    let ptr = Rc::into_raw(form.clone());
    if SetWindowSubclass(hwnd, Some(proc), 1, ptr as usize) == 0 {
        drop(Rc::from_raw(ptr));
        return Err(os_error());
    }
    Ok(())
}
unsafe fn composing(hwnd: HWND) -> bool {
    let context = ImmGetContext(hwnd);
    if context.is_null() {
        return false;
    }
    let active = ImmGetCompositionStringW(context, GCS_COMPSTR, null_mut(), 0) > 0;
    ImmReleaseContext(hwnd, context);
    active
}
unsafe extern "system" fn proc(
    hwnd: HWND,
    msg: u32,
    wp: WPARAM,
    lp: LPARAM,
    id: usize,
    data: usize,
) -> LRESULT {
    // One reference belongs to each subclass, plus one for this (possibly nested) dispatch.
    let ptr = data as *const Form;
    Rc::increment_strong_count(ptr);
    let f = Rc::from_raw(ptr);
    if msg == WM_NCDESTROY {
        RemoveWindowSubclass(hwnd, Some(proc), id);
        drop(Rc::from_raw(ptr));
        return DefSubclassProc(hwnd, msg, wp, lp);
    }
    if f.closed.get() {
        return DefSubclassProc(hwnd, msg, wp, lp);
    }
    if msg == WM_DROPFILES {
        f.dropped(wp as HDROP);
        return 0;
    }
    if hwnd != f.hwnd {
        let item = GetDlgCtrlID(hwnd);
        let text = matches!(item, INPUT | NOTES | TITLE | MINUTES | LOCATION | HINT);
        let ctrl = GetKeyState(VK_CONTROL as i32) < 0;
        match msg {
            WM_PAINT | WM_PRINTCLIENT if matches!(item, ALL_DAY | HAS_END | REMIND | HAS_UNTIL) => {
                let mut ps = PAINTSTRUCT::default();
                let dc = if msg == WM_PAINT {
                    BeginPaint(hwnd, &mut ps)
                } else {
                    wp as HDC
                };
                if !dc.is_null() {
                    f.draw_check(dc, item)
                }
                if msg == WM_PAINT {
                    EndPaint(hwnd, &ps);
                }
                return 0;
            }
            WM_KEYDOWN if !composing(hwnd) => {
                let key = wp as u16;
                if key == VK_TAB {
                    f.tab(hwnd);
                    return 0;
                }
                if key == VK_ESCAPE {
                    if item == REPEAT && SendMessageW(hwnd, CB_GETDROPPEDSTATE, 0, 0) != 0 {
                        return DefSubclassProc(hwnd, msg, wp, lp);
                    }
                    if matches!(item, START | END | UNTIL)
                        && SendMessageW(hwnd, DTM_GETMONTHCAL, 0, 0) != 0
                    {
                        return DefSubclassProc(hwnd, msg, wp, lp);
                    }
                    f.dismiss();
                    return 0;
                }
                if key == VK_RETURN {
                    if ctrl || matches!(item, TITLE | LOCATION | MINUTES) {
                        if lp & (1 << 30) == 0 {
                            f.click(SAVE)
                        }
                        return 0;
                    }
                    if matches!(item,DELETE|CANCEL|SAVE|FIRST..=LAST|PASTE..=UNDO) {
                        if lp & (1 << 30) == 0 {
                            f.click(item)
                        }
                        return 0;
                    }
                }
            }
            WM_CHAR if wp == 1 && text => {
                SendMessageW(hwnd, EM_SETSEL, 0, -1);
                return 0;
            }
            WM_CHAR if wp == 9 || wp == 10 || wp == 27 || (wp == 13 && ctrl) => return 0,
            WM_CHAR if item == INPUT && wp == 22 => {
                f.click(PASTE);
                return 0;
            }
            WM_PASTE if item == INPUT => {
                f.click(PASTE);
                return 0;
            }
            WM_SETFOCUS | WM_KILLFOCUS => {
                f.invalidate();
                InvalidateRect(hwnd, null(), 0);
            }
            WM_ENABLE | BM_SETCHECK if matches!(item, ALL_DAY | HAS_END | REMIND | HAS_UNTIL) => {
                let result = DefSubclassProc(hwnd, msg, wp, lp);
                InvalidateRect(hwnd, null(), 0);
                return result;
            }
            _ => {}
        }
        return DefSubclassProc(hwnd, msg, wp, lp);
    }
    match msg {
        WM_CLOSE => {
            f.dismiss();
            return 0;
        }
        WM_SIZE if wp != SIZE_MINIMIZED as usize => {
            f.layout();
            return 0;
        }
        WM_GETMINMAXINFO => {
            let info = &mut *(lp as *mut MINMAXINFO);
            let (w, h) = f.outer(564, if f.editor { 565 } else { 434 });
            info.ptMinTrackSize = POINT { x: w, y: h };
            return 0;
        }
        WM_DPICHANGED => {
            let rect = &*(lp as *const RECT);
            f.rescale(((wp & 0xffff) as f32 / 96.).clamp(0.5, 6.));
            SetWindowPos(
                hwnd,
                null_mut(),
                rect.left,
                rect.top,
                rect.right - rect.left,
                rect.bottom - rect.top,
                SWP_NOACTIVATE | SWP_NOZORDER,
            );
            return 0;
        }
        WM_COMMAND if lp != 0 => {
            let item = (wp & 0xffff) as i32;
            let code = (wp >> 16) as u32;
            if (item == REPEAT && code == CBN_SELCHANGE) || (item != REPEAT && code == BN_CLICKED) {
                f.click(item);
            }
            return 0;
        }
        WM_NOTIFY if lp != 0 && f.editor => {
            let header = &*(lp as *const NMHDR);
            if header.code == DTN_DATETIMECHANGE && matches!(header.idFrom as i32, START | TIME) {
                f.moved()
            }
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
                f.paint(dc)
            }
            if msg == WM_PAINT {
                EndPaint(hwnd, &ps);
            }
            return 0;
        }
        WM_DRAWITEM if lp != 0 => {
            f.draw_button(&*(lp as *const DRAWITEMSTRUCT));
            return 1;
        }
        WM_CTLCOLORSTATIC | WM_CTLCOLOREDIT | WM_CTLCOLORBTN | WM_CTLCOLORLISTBOX => {
            let dc = wp as HDC;
            let item = GetDlgCtrlID(lp as HWND);
            let col = colors(f.dark.get());
            let bg = match item {
                HINT if !f.editor => col.soft,
                INPUT | NOTES | TITLE | LOCATION | MINUTES => col.field,
                _ if msg == WM_CTLCOLORLISTBOX => col.field,
                _ => col.paper,
            };
            SetTextColor(dc, bgr(if item == HINT { col.accent } else { col.ink }));
            SetBkColor(dc, bgr(bg));
            SetDCBrushColor(dc, bgr(bg));
            return GetStockObject(DC_BRUSH) as isize;
        }
        _ => {}
    }
    DefSubclassProc(hwnd, msg, wp, lp)
}

unsafe fn choose_files(hwnd: HWND) -> Vec<String> {
    let mut buf = vec![0u16; 65536];
    let filter=wide("日程资料\0*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.pdf;*.docx;*.xlsx;*.pptx;*.txt;*.md;*.csv;*.tsv;*.json;*.ics;*.html;*.htm\0所有文件\0*.*\0");
    let mut dialog = OPENFILENAMEW {
        lStructSize: size_of::<OPENFILENAMEW>() as u32,
        hwndOwner: hwnd,
        lpstrFilter: filter.as_ptr(),
        lpstrFile: buf.as_mut_ptr(),
        nMaxFile: buf.len() as u32,
        lpstrTitle: w!("选择日程图片或文件"),
        Flags: OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_ALLOWMULTISELECT | OFN_NOCHANGEDIR,
        ..Default::default()
    };
    if GetOpenFileNameW(&mut dialog) == 0 {
        return vec![];
    }
    let mut parts = buf
        .split(|&v| v == 0)
        .take_while(|s| !s.is_empty())
        .map(String::from_utf16_lossy);
    let Some(first) = parts.next() else {
        return vec![];
    };
    let files: Vec<_> = parts
        .take(5)
        .map(|name| {
            std::path::Path::new(&first)
                .join(name)
                .to_string_lossy()
                .into_owned()
        })
        .collect();
    if files.is_empty() {
        vec![first]
    } else {
        files
    }
}
#[pyclass(unsendable)]
pub struct CalendarForm {
    inner: Rc<Form>,
}
impl Drop for CalendarForm {
    fn drop(&mut self) {
        self.close();
    }
}
#[pymethods]
impl CalendarForm {
    #[new]
    fn new(editor: bool) -> PyResult<Self> {
        unsafe {
            let icc = INITCOMMONCONTROLSEX {
                dwSize: size_of::<INITCOMMONCONTROLSEX>() as u32,
                dwICC: ICC_DATE_CLASSES,
            };
            if InitCommonControlsEx(&icc) == 0 {
                return Err(os_error());
            }
            let module = GetModuleHandleW(null());
            let class = w!("DeskBuddy.CalendarForm.v5");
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
            let title = if editor {
                w!("DeskBuddy · 修改日程")
            } else {
                w!("DeskBuddy · 记日程")
            };
            let hwnd = CreateWindowExW(
                WS_EX_TOPMOST,
                class,
                title,
                STYLE,
                0,
                0,
                600,
                600,
                null_mut(),
                null_mut(),
                module,
                null(),
            );
            if hwnd.is_null() {
                return Err(os_error());
            }
            let result = Self {
                inner: Rc::new(Form {
                    hwnd,
                    editor,
                    icon: Cell::new(null_mut()),
                    closed: Cell::new(false),
                    busy: Cell::new(false),
                    handles: RefCell::new(Vec::new()),
                    dark: Cell::new(false),
                    scale: Cell::new(1.),
                    gfx: RefCell::new(Resources::new(1.)),
                    queue: RefCell::default(),
                    attachments: RefCell::default(),
                    error: RefCell::default(),
                    series: Cell::new(false),
                    previous: Cell::new(None),
                }),
            };
            let f = &result.inner;
            attach(hwnd, f)?;
            f.setup()?;
            f.rescale(1.);
            Ok(result)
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
        if !self.inner.closed.replace(true) {
            unsafe {
                DestroyWindow(self.inner.hwnd);
                let icon = self.inner.icon.replace(null_mut());
                if !icon.is_null() {
                    DestroyIcon(icon);
                }
            }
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
    fn events(&self) -> Vec<Command> {
        std::mem::take(&mut self.inner.queue.borrow_mut())
    }
    fn visible(&self) -> bool {
        !self.inner.closed.get() && unsafe { IsWindowVisible(self.inner.hwnd) != 0 }
    }
    fn hide(&self) {
        if self.visible() {
            unsafe {
                ShowWindow(self.inner.hwnd, SW_HIDE);
            }
        }
    }
    fn focus(&self) {
        let f = &self.inner;
        if self.visible() {
            unsafe {
                if IsIconic(f.hwnd) != 0 {
                    ShowWindow(f.hwnd, SW_RESTORE);
                }
                SetForegroundWindow(f.hwnd);
                SetFocus(f.get(f.main_id()));
            }
        }
    }
    fn show_at(
        &self,
        area: (i32, i32, i32, i32),
        ratio: f32,
        dark: bool,
        review: bool,
    ) -> PyResult<()> {
        let f = &self.inner;
        let (x, y, w, h) = area;
        if f.closed.get() || !(0.5..=6.).contains(&ratio) || w < 1 || h < 1 {
            return Err(value_error("Invalid form bounds"));
        }
        let (width, height) = if f.editor {
            (604, 588)
        } else if review {
            (660, 590)
        } else {
            (606, 462)
        };
        unsafe {
            f.dark.set(dark);
            if !self.visible() || (review && IsZoomed(f.hwnd) == 0) {
                let scale = ratio
                    .min(w as f32 / (width + 24) as f32)
                    .min(h as f32 / (height + 64) as f32)
                    .max(0.5);
                f.rescale(scale);
                let (dw, dh) = f.outer(width, height);
                if IsIconic(f.hwnd) != 0 {
                    ShowWindow(f.hwnd, SW_RESTORE);
                }
                if SetWindowPos(
                    f.hwnd,
                    HWND_TOPMOST,
                    x + (w - dw) / 2,
                    y + (h - dh) / 2,
                    dw,
                    dh,
                    SWP_SHOWWINDOW,
                ) == 0
                {
                    return Err(os_error());
                }
            }
            f.layout();
            RedrawWindow(f.hwnd, null(), null_mut(), RDW_INVALIDATE | RDW_ALLCHILDREN);
        }
        self.focus();
        Ok(())
    }
    fn load(&self, record: &str, occurrence: &str) -> PyResult<()> {
        if !self.inner.editor || self.inner.closed.get() {
            return Err(value_error("Editor required"));
        }
        let r = serde_json::from_str(record).map_err(|e| value_error(&e.to_string()))?;
        unsafe { self.inner.load_record(r, occurrence) }
    }
    fn values(&self) -> PyResult<String> {
        if !self.inner.editor || self.inner.closed.get() {
            return Err(value_error("Editor required"));
        }
        unsafe { self.inner.values() }
    }
    fn feedback(&self, text: &str) {
        let f = &self.inner;
        if f.closed.get() {
            return;
        }
        if f.editor {
            f.error.replace(text.to_owned());
            f.busy.set(false);
            f.invalidate();
        } else {
            unsafe { set(f.get(HINT), &lines(text)) }
        }
    }
    fn text(&self) -> String {
        unsafe { read(self.inner.get(INPUT)) }
    }
    fn set_text(&self, s: &str) {
        unsafe {
            set(self.inner.get(INPUT), &lines(s));
        }
    }
    fn insert(&self, s: &str) {
        unsafe {
            if !self.inner.busy.get() {
                SendMessageW(
                    self.inner.get(INPUT),
                    EM_REPLACESEL,
                    1,
                    wide(&lines(s)).as_ptr() as isize,
                );
            }
        }
    }
    fn set_busy(&self, busy: bool) {
        let f = &self.inner;
        if f.closed.get() || f.editor {
            return;
        }
        f.busy.set(busy);
        unsafe {
            SendMessageW(f.get(INPUT), EM_SETREADONLY, busy as usize, 0);
            for id in [PASTE, SNIP, FILE, RESET, SAVE, UNDO]
                .into_iter()
                .chain(FIRST..=LAST)
            {
                EnableWindow(f.get(id), (!busy) as i32);
            }
            set(
                f.get(SAVE),
                if busy {
                    "正在理解…"
                } else {
                    "理解并加入"
                },
            );
            InvalidateRect(f.get(SAVE), null(), 1);
        }
    }
    fn set_attachments(&self, items: Vec<Attachment>) -> PyResult<()> {
        let f = &self.inner;
        if f.editor
            || f.closed.get()
            || items.len() > 4
            || items
                .iter()
                .any(|(_, bytes)| !bytes.is_empty() && bytes.len() != 192 * 96 * 4)
        {
            return Err(value_error(
                "Expected up to four 192x96 BGRA thumbnails or file labels",
            ));
        }
        let count = items.len();
        f.attachments.replace(items);
        unsafe {
            f.layout();
            for id in FIRST..=LAST {
                let h = f.get(id);
                ShowWindow(
                    h,
                    if id - FIRST < count as i32 {
                        SW_SHOWNA
                    } else {
                        SW_HIDE
                    },
                );
                InvalidateRect(h, null(), 1);
            }
        }
        Ok(())
    }
    fn choose_files(&self, py: Python<'_>) -> Vec<String> {
        let h = self.handle();
        if h == 0 {
            return vec![];
        }
        py.detach(move || unsafe { choose_files(h as HWND) })
    }
    fn confirm_delete(&self, py: Python<'_>, title: &str) -> bool {
        let h = self.handle();
        if h == 0 || !self.inner.editor {
            return false;
        }
        let scope = if self.inner.series.get() {
            "整个重复日程系列"
        } else {
            "这条日程"
        };
        let msg = wide(&format!("确定删除{scope}吗？\n\n{title}"));
        py.detach(move || unsafe {
            MessageBoxW(
                h as HWND,
                msg.as_ptr(),
                w!("删除日程"),
                MB_OKCANCEL | MB_DEFBUTTON2 | MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND,
            ) == IDOK
        }) && !self.inner.closed.get()
    }
}
