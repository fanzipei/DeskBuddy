//! Win32 tray, global shortcuts and note windows. All HWNDs are owned by the
//! creating UI thread. Window callbacks queue values, never call Python.
use pyo3::{
    exceptions::{PyOSError, PyValueError},
    prelude::*,
};
use std::{
    cell::{Cell, RefCell},
    mem::size_of,
    ptr::{null, null_mut},
    rc::Rc,
    time::{Duration, Instant},
};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::LibraryLoader::GetModuleHandleW,
        UI::{
            Controls::{EM_LIMITTEXT, EM_SETREADONLY, EM_SETSEL},
            HiDpi::GetDpiForWindow,
            Input::{Ime::*, KeyboardAndMouse::*},
            Shell::*,
            WindowsAndMessaging::*,
        },
    },
};

const TRAY: u32 = WM_APP + 38;
const MENU: [(&str, &str); 6] = [
    ("记日程…", "calendar_input"),
    ("查看日历", "calendar"),
    ("新建便签…", "compose"),
    ("设置…", "settings"),
    ("手机微信…", "wechat_login"),
    ("退出 DeskBuddy", "quit"),
];
const HINT: &str = "Enter 发送  ·  Shift+Enter 换行  ·  Esc 收起";
const PAPER: u32 = 0xf8fcfb;
const INK: u32 = 0x374f26;
const GREEN: u32 = 0x516837;
const BODY: i32 = 11;
const ACTION: i32 = 12;
const CAPTION: i32 = 13;
const STATUS: i32 = 14;
const SS_NOTIFY: u32 = 0x100;
type Event = (&'static str, String);
type Combo = (u32, u32);

pub(super) fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(Some(0)).collect()
}
fn put(buf: &mut [u16], text: &str) {
    let mut n = 0;
    for c in text.chars() {
        if n + c.len_utf16() >= buf.len() {
            break;
        }
        n += c.encode_utf16(&mut buf[n..]).len();
    }
    buf[n] = 0;
}
pub(super) unsafe fn read(hwnd: HWND) -> String {
    let mut buf = vec![0u16; GetWindowTextLengthW(hwnd) as usize + 1];
    let n = GetWindowTextW(hwnd, buf.as_mut_ptr(), buf.len() as i32);
    String::from_utf16_lossy(&buf[..n as usize]).replace("\r\n", "\n")
}
pub(super) unsafe fn set(hwnd: HWND, s: &str) {
    SetWindowTextW(hwnd, wide(s).as_ptr());
}
pub(super) fn os_error() -> PyErr {
    PyOSError::new_err(std::io::Error::last_os_error().to_string())
}

#[pyfunction]
pub fn parse_hotkey(value: &str) -> PyResult<Combo> {
    let parts: Vec<_> = value.split('+').map(|p| p.trim().to_uppercase()).collect();
    if parts.len() < 2
        || parts
            .iter()
            .enumerate()
            .any(|(i, k)| parts[..i].contains(k))
    {
        return Err(PyValueError::new_err(
            "快捷键请使用 Ctrl+Alt+J 这样的格式。",
        ));
    }
    let mut mask = MOD_NOREPEAT;
    for part in &parts[..parts.len() - 1] {
        mask |= match part.as_str() {
            "ALT" => MOD_ALT,
            "CTRL" | "CONTROL" => MOD_CONTROL,
            "SHIFT" => MOD_SHIFT,
            "WIN" => MOD_WIN,
            _ => return Err(PyValueError::new_err("修饰键支持 Ctrl、Alt、Shift、Win。")),
        };
    }
    let key = parts.last().unwrap().as_str();
    let code = if key == "SPACE" {
        32
    } else if key.len() == 1 && key.as_bytes()[0].is_ascii_alphanumeric() {
        key.as_bytes()[0] as u32
    } else if let Some(f) = key
        .strip_prefix('F')
        .filter(|s| s.bytes().all(|c| c.is_ascii_digit()))
        .and_then(|s| s.parse::<u32>().ok())
        .filter(|n| (1..=24).contains(n))
    {
        0x6f + f
    } else {
        return Err(PyValueError::new_err(
            "主键支持字母、数字、Space 或 F1–F24。",
        ));
    };
    Ok((mask, code))
}

#[derive(Default)]
struct Ui {
    input: Cell<HWND>,
    preview: Cell<HWND>,
    icon: Cell<HICON>,
    brush: Cell<HBRUSH>,
    fonts: RefCell<Vec<HFONT>>,
    taskbar: u32,
    active: Cell<bool>,
    title: RefCell<String>,
    events: RefCell<Vec<Event>>,
    shortcuts: RefCell<Vec<(i32, Combo)>>,
    pending: Cell<bool>,
    voice_until: Cell<Option<Instant>>,
}
impl Ui {
    fn push(&self, name: &'static str) {
        self.events.borrow_mut().push((name, String::new()))
    }
    fn data(&self) -> NOTIFYICONDATAW {
        let mut data = NOTIFYICONDATAW {
            cbSize: size_of::<NOTIFYICONDATAW>() as u32,
            hWnd: self.input.get(),
            uID: 1,
            uFlags: NIF_MESSAGE | NIF_ICON | NIF_TIP,
            uCallbackMessage: TRAY,
            hIcon: self.icon.get(),
            ..Default::default()
        };
        put(&mut data.szTip, &self.title.borrow());
        data
    }
    unsafe fn menu(&self) {
        let hwnd = self.input.get();
        let menu = CreatePopupMenu();
        if menu.is_null() {
            return;
        }
        for (i, (label, _)) in MENU.iter().enumerate() {
            if i == 3 || i == 5 {
                AppendMenuW(menu, MF_SEPARATOR, 0, null());
            }
            AppendMenuW(menu, MF_STRING, i + 1, wide(label).as_ptr());
        }
        SetMenuDefaultItem(menu, 4, 0);
        let mut point = POINT::default();
        GetCursorPos(&mut point);
        SetForegroundWindow(hwnd);
        let id = TrackPopupMenu(
            menu,
            TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
            point.x,
            point.y,
            0,
            hwnd,
            null(),
        );
        DestroyMenu(menu);
        PostMessageW(hwnd, WM_NULL, 0, 0);
        if id > 0 {
            if let Some((_, name)) = MENU.get(id as usize - 1) {
                self.push(name)
            }
        }
    }
    unsafe fn submit(&self) {
        let hwnd = self.input.get();
        if self.pending.get() {
            return;
        }
        let body = GetDlgItem(hwnd, BODY);
        let value = read(body);
        if value.trim().is_empty() {
            ShowWindow(hwnd, SW_HIDE);
            return;
        }
        self.pending.set(true);
        SendMessageW(body, EM_SETREADONLY, 1, 0);
        set(GetDlgItem(hwnd, STATUS), "正在保存…");
        self.events.borrow_mut().push(("native_note", value));
    }
    unsafe fn destroy(&self) {
        if self.active.replace(false) {
            Shell_NotifyIconW(NIM_DELETE, &self.data());
        }
        let input = self.input.get();
        for (id, _) in self.shortcuts.take() {
            UnregisterHotKey(input, id);
        }
        for cell in [&self.preview, &self.input] {
            let hwnd = cell.replace(null_mut());
            if !hwnd.is_null() {
                DestroyWindow(hwnd);
            }
        }
        for font in self.fonts.take() {
            DeleteObject(font);
        }
        let b = self.brush.replace(null_mut());
        if !b.is_null() {
            DeleteObject(b);
        }
        let icon = self.icon.replace(null_mut());
        if !icon.is_null() {
            DestroyIcon(icon);
        }
    }
}
// Each subclass owns an Rc until WM_NCDESTROY. Take a temporary strong
// reference so nested Win32 dispatch cannot invalidate the current callback.
unsafe fn attach(hwnd: HWND, ui: &Rc<Ui>) -> PyResult<()> {
    let raw = Rc::into_raw(Rc::clone(ui));
    if SetWindowSubclass(hwnd, Some(proc), 1, raw as usize) == 0 {
        drop(Rc::from_raw(raw));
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
    if hwnd != ui.input.get() && hwnd != ui.preview.get() {
        if msg == WM_KEYDOWN && wp == VK_ESCAPE as usize {
            ShowWindow(GetParent(hwnd), SW_HIDE);
            return 0;
        }
        if msg == WM_CHAR && wp == 1 {
            SendMessageW(hwnd, EM_SETSEL, 0, -1);
            return 0;
        }
        if msg == WM_CHAR
            && wp == 13
            && GetParent(hwnd) == ui.input.get()
            && GetKeyState(VK_SHIFT as i32) >= 0
        {
            let context = ImmGetContext(hwnd);
            if !context.is_null() {
                let composing = ImmGetCompositionStringW(context, GCS_COMPSTR, null_mut(), 0) > 0;
                ImmReleaseContext(hwnd, context);
                if composing {
                    return DefSubclassProc(hwnd, msg, wp, lp);
                }
            }
            ui.submit();
            return 0;
        }
        return DefSubclassProc(hwnd, msg, wp, lp);
    }
    let input = hwnd == ui.input.get();
    if input && msg == ui.taskbar && msg != 0 && ui.active.get() {
        Shell_NotifyIconW(NIM_ADD, &ui.data());
        return 0;
    }
    match msg {
        TRAY if input => {
            match lp as u32 {
                WM_LBUTTONUP => ui.push("settings"),
                WM_RBUTTONUP => ui.menu(),
                _ => {}
            }
            return 0;
        }
        WM_HOTKEY if input => {
            if let Some(i) = ui
                .shortcuts
                .borrow()
                .iter()
                .position(|(id, _)| *id == wp as i32)
            {
                if let Some(&action) = ["native_capture", "compose", "screenshot"].get(i) {
                    ui.push(action)
                }
            }
            return 0;
        }
        WM_CLOSE => {
            ShowWindow(hwnd, SW_HIDE);
            return 0;
        }
        WM_ACTIVATE if input && wp & 0xffff == WA_INACTIVE as usize => {
            SetTimer(hwnd, 10, 210, None);
        }
        WM_TIMER if wp == 10 => {
            if ui
                .voice_until
                .get()
                .is_none_or(|until| until <= Instant::now())
            {
                KillTimer(hwnd, 10);
                if GetForegroundWindow() != hwnd {
                    ShowWindow(hwnd, SW_HIDE);
                }
            }
            return 0;
        }
        WM_ERASEBKGND => {
            let mut rect = RECT::default();
            GetClientRect(hwnd, &mut rect);
            FillRect(wp as HDC, &rect, ui.brush.get());
            return 1;
        }
        WM_CTLCOLOREDIT | WM_CTLCOLORSTATIC => {
            let dc = wp as HDC;
            let child = GetDlgCtrlID(lp as HWND);
            SetTextColor(
                dc,
                if child == BODY {
                    INK
                } else if child == STATUS {
                    0x707d69
                } else {
                    GREEN
                },
            );
            SetBkColor(dc, PAPER);
            return ui.brush.get() as isize;
        }
        WM_COMMAND => {
            let item = (wp & 0xffff) as i32;
            let event = (wp >> 16) as u32;
            if item == ACTION && event == STN_CLICKED {
                if input {
                    ui.voice_until
                        .set(Some(Instant::now() + Duration::from_secs(5)));
                    SetFocus(GetDlgItem(hwnd, BODY));
                    ui.push("native_voice");
                } else {
                    ShowWindow(hwnd, SW_HIDE);
                }
                return 0;
            }
            if input && item == BODY && event == EN_CHANGE && !ui.pending.get() {
                set(GetDlgItem(hwnd, STATUS), HINT);
            }
        }
        _ => {}
    }
    DefSubclassProc(hwnd, msg, wp, lp)
}

unsafe fn popup(ui: &Rc<Ui>, preview: bool, scale: f64) -> PyResult<()> {
    let px = |v: i32| (v as f64 * scale).round() as i32;
    let module = GetModuleHandleW(null());
    let class = w!("DeskBuddy.Notes.v3");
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
    let (width, height, title) = if preview {
        (440, 320, "DeskBuddy · 便签")
    } else {
        (408, 164, "DeskBuddy · 输入便签")
    };
    let hwnd = CreateWindowExW(
        WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
        class,
        wide(title).as_ptr(),
        WS_POPUP | WS_CLIPCHILDREN | WS_BORDER,
        0,
        0,
        px(width),
        px(height),
        null_mut(),
        null_mut(),
        module,
        null(),
    );
    if hwnd.is_null() {
        return Err(os_error());
    }
    if preview {
        ui.preview.set(hwnd)
    } else {
        ui.input.set(hwnd)
    }
    attach(hwnd, ui)?;
    let control = |id: i32,
                   label: &str,
                   style: u32,
                   x: i32,
                   y: i32,
                   width: i32,
                   height: i32,
                   size: i32,
                   bold: bool|
     -> PyResult<HWND> {
        let class = if id == BODY { w!("EDIT") } else { w!("STATIC") };
        let child = CreateWindowExW(
            0,
            class,
            wide(label).as_ptr(),
            WS_CHILD | WS_VISIBLE | style,
            px(x),
            px(y),
            px(width),
            px(height),
            hwnd,
            id as HMENU,
            module,
            null(),
        );
        if child.is_null() {
            return Err(os_error());
        }
        let font = CreateFontW(
            -px(size),
            0,
            0,
            0,
            if bold { 600 } else { 400 },
            0,
            0,
            0,
            DEFAULT_CHARSET as u32,
            0,
            0,
            CLEARTYPE_QUALITY as u32,
            0,
            w!("Microsoft YaHei UI"),
        );
        if !font.is_null() {
            ui.fonts.borrow_mut().push(font);
            SendMessageW(child, WM_SETFONT, font as usize, 0);
        }
        Ok(child)
    };
    control(
        CAPTION,
        if preview { "便签" } else { "写便签" },
        0,
        16,
        12,
        width - 110,
        24,
        15,
        true,
    )?;
    control(
        ACTION,
        if preview {
            "关闭  ×"
        } else {
            "语音输入"
        },
        SS_NOTIFY | 2,
        width - 100,
        12,
        80,
        24,
        14,
        false,
    )?;
    let style = (ES_MULTILINE | ES_AUTOVSCROLL | ES_NOHIDESEL) as u32
        | if preview {
            ES_READONLY as u32 | WS_VSCROLL
        } else {
            ES_WANTRETURN as u32
        };
    let edit = control(
        BODY,
        "",
        style,
        16,
        45,
        width - 32,
        height - if preview { 60 } else { 88 },
        17,
        false,
    )?;
    attach(edit, ui)?;
    if !preview {
        // Do not silently clip a paste to the device limit. The repository
        // checks normalized UTF-8 length and reports an error before clearing.
        SendMessageW(edit, EM_LIMITTEXT, 0, 0);
        control(STATUS, HINT, 0, 16, height - 32, width - 32, 26, 12, false)?;
    }
    Ok(())
}
type Rect = (i32, i32, i32, i32);
#[pyfunction]
pub fn popup_position(
    work: Rect,
    icon: Option<Rect>,
    width: i32,
    height: i32,
    gap: i32,
) -> (i32, i32) {
    let (l, t, r, b) = work;
    let xmax = r - width - gap;
    let ymax = b - height - gap;
    let (x, y) = match icon {
        None => (xmax, ymax),
        Some((_, it, ir, _)) if it >= b => (ir - width, ymax),
        Some((_, _, ir, ib)) if ib <= t => (ir - width, t + gap),
        Some((il, _, _, ib)) if il >= r => (xmax, ib - height),
        Some((_, _, ir, ib)) if ir <= l => (l + gap, ib - height),
        Some((_, it, ir, _)) => (ir - width, it - height - gap),
    };
    (x.min(xmax).max(l + gap), y.min(ymax).max(t + gap))
}
unsafe fn show(ui: &Ui, hwnd: HWND) {
    let id = NOTIFYICONIDENTIFIER {
        cbSize: size_of::<NOTIFYICONIDENTIFIER>() as u32,
        hWnd: ui.input.get(),
        uID: 1,
        ..Default::default()
    };
    let mut rect = RECT::default();
    let anchor = (Shell_NotifyIconGetRect(&id, &mut rect) == 0).then_some((
        rect.left,
        rect.top,
        rect.right,
        rect.bottom,
    ));
    let monitor = MonitorFromRect(&rect, MONITOR_DEFAULTTONEAREST);
    let mut info = MONITORINFO {
        cbSize: size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    if GetMonitorInfoW(monitor, &mut info) != 0 {
        let r = info.rcWork;
        GetWindowRect(hwnd, &mut rect);
        let gap = (GetDpiForWindow(hwnd) as i32 * 10 / 96).max(8);
        let (x, y) = popup_position(
            (r.left, r.top, r.right, r.bottom),
            anchor,
            rect.right - rect.left,
            rect.bottom - rect.top,
            gap,
        );
        SetWindowPos(hwnd, HWND_TOPMOST, x, y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE);
    }
    ShowWindow(hwnd, SW_SHOW);
    SetForegroundWindow(hwnd);
    SetFocus(GetDlgItem(hwnd, BODY));
}

#[pyclass(unsendable)]
pub struct DesktopShell {
    ui: Rc<Ui>,
}
impl Drop for DesktopShell {
    fn drop(&mut self) {
        unsafe { self.ui.destroy() }
    }
}
#[pymethods]
impl DesktopShell {
    #[new]
    fn new(icon_path: &str, scale: f64) -> PyResult<Self> {
        unsafe {
            let shell = Self {
                ui: Rc::new(Ui {
                    taskbar: RegisterWindowMessageW(w!("TaskbarCreated")),
                    ..Default::default()
                }),
            };
            let ui = &shell.ui;
            ui.brush.set(CreateSolidBrush(PAPER));
            ui.icon.set(LoadImageW(
                null_mut(),
                wide(icon_path).as_ptr(),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            ));
            if ui.icon.get().is_null() || ui.brush.get().is_null() {
                return Err(os_error());
            }
            popup(ui, false, scale)?;
            popup(ui, true, scale)?;
            Ok(shell)
        }
    }
    fn run_detached(&self) -> PyResult<()> {
        unsafe {
            if !self.ui.active.get() && Shell_NotifyIconW(NIM_ADD, &self.ui.data()) == 0 {
                return Err(PyOSError::new_err("无法创建 DeskBuddy 托盘图标"));
            }
            self.ui.active.set(true);
        }
        Ok(())
    }
    #[setter]
    fn set_title(&self, title: String) {
        if *self.ui.title.borrow() == title {
            return;
        }
        self.ui.title.replace(title);
        if self.ui.active.get() {
            unsafe {
                Shell_NotifyIconW(NIM_MODIFY, &self.ui.data());
            }
        }
    }
    fn notify(&self, message: &str, title: &str) {
        let mut data = self.ui.data();
        data.uFlags = NIF_INFO;
        data.dwInfoFlags = NIIF_INFO;
        put(&mut data.szInfo, message);
        put(&mut data.szInfoTitle, title);
        if self.ui.active.get() {
            unsafe {
                Shell_NotifyIconW(NIM_MODIFY, &data);
            }
        }
    }
    fn events(&self) -> Vec<Event> {
        self.ui.events.take()
    }
    fn show_input(&self) {
        unsafe {
            show(&self.ui, self.ui.input.get());
        }
    }
    fn hide_input(&self) {
        unsafe {
            ShowWindow(self.ui.input.get(), SW_HIDE);
        }
    }
    fn show_note(&self, text: &str, pinned: bool) {
        unsafe {
            self.hide_input();
            let hwnd = self.ui.preview.get();
            set(
                GetDlgItem(hwnd, CAPTION),
                if pinned { "置顶便签" } else { "便签" },
            );
            let body = GetDlgItem(hwnd, BODY);
            set(body, &text.replace("\r\n", "\n").replace('\n', "\r\n"));
            SendMessageW(body, EM_SETSEL, 0, 0);
            show(&self.ui, hwnd);
        }
    }
    fn finish_input(&self, error: &str) {
        unsafe {
            let hwnd = self.ui.input.get();
            let body = GetDlgItem(hwnd, BODY);
            if error.is_empty() {
                self.hide_input();
                set(body, "");
            }
            SendMessageW(body, EM_SETREADONLY, 0, 0);
            self.ui.pending.set(false);
            set(
                GetDlgItem(hwnd, STATUS),
                if error.is_empty() { HINT } else { error },
            );
        }
    }
    fn register_keys(&self, values: Vec<String>) -> PyResult<()> {
        let hwnd = self.ui.input.get();
        if hwnd.is_null() || values.len() > 3 {
            return Err(PyValueError::new_err("快捷键配置无效。"));
        }
        let keys = values
            .iter()
            .map(|s| parse_hotkey(s))
            .collect::<PyResult<Vec<_>>>()?;
        if keys.iter().enumerate().any(|(i, k)| keys[..i].contains(k)) {
            return Err(PyValueError::new_err("快捷键必须互不相同。"));
        }
        // Reuse unchanged keys (including swaps); reserve additions before
        // releasing old keys so a conflict cannot orphan the old binding.
        let old = self.ui.shortcuts.borrow().clone();
        let mut next = vec![];
        let mut added = vec![];
        for (i, key) in keys.into_iter().enumerate() {
            if let Some(&pair) = old.iter().find(|(_, k)| *k == key) {
                next.push(pair);
                continue;
            }
            let mut id = 101;
            while old.iter().any(|(v, _)| *v == id) || added.contains(&id) {
                id += 1
            }
            if unsafe { RegisterHotKey(hwnd, id, key.0, key.1) } == 0 {
                for undo in added {
                    unsafe {
                        UnregisterHotKey(hwnd, undo);
                    }
                }
                return Err(PyOSError::new_err(format!(
                    "快捷键 {} 已被占用，请在设置中修改。",
                    values[i]
                )));
            }
            added.push(id);
            next.push((id, key));
        }
        for (id, key) in old {
            if !next.contains(&(id, key)) {
                unsafe {
                    UnregisterHotKey(hwnd, id);
                }
            }
        }
        self.ui.shortcuts.replace(next);
        Ok(())
    }
    #[getter]
    fn input_handle(&self) -> usize {
        self.ui.input.get() as usize
    }
    #[getter]
    fn preview_handle(&self) -> usize {
        self.ui.preview.get() as usize
    }
    fn stop(&self) {
        unsafe { self.ui.destroy() }
    }
}
#[test]
fn placement_and_utf16() {
    assert_eq!(
        popup_position(
            (-1920, 0, 0, 1040),
            Some((-20, 1040, 0, 1060)),
            400,
            120,
            10
        ),
        (-410, 910)
    );
    let mut buf = [0; 3];
    put(&mut buf, "字😀");
    assert_eq!(buf, [0x5b57, 0, 0]);
}
