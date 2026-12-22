//! Win32 owner-drawn hover panel. All windows and resources belong to the
//! desktop thread. The controller drains commands outside of the Win32 callback.
mod model;
pub(crate) mod view;
use crate::shell::{os_error, read, set, wide};
use chrono::{Datelike, Duration, NaiveDate};
use model::*;
use pyo3::{exceptions::PyValueError, prelude::*};
use std::{
    cell::{Cell, RefCell},
    mem::size_of,
    ptr::{null, null_mut},
    rc::Rc,
};
use view::{px, Resources};
use windows_sys::{
    core::w,
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        System::LibraryLoader::GetModuleHandleW,
        UI::{
            Controls::{EM_LIMITTEXT, EM_SETREADONLY, EM_SETSEL, WM_MOUSELEAVE},
            Input::KeyboardAndMouse::*,
            Shell::*,
            WindowsAndMessaging::*,
        },
    },
};
const EDIT: i32 = 20;
const SCROLL_TIMER: usize = 12;
struct Ui {
    hwnd: HWND,
    edit: HWND,
    model: RefCell<Model>,
    resources: RefCell<Resources>,
    scale: Cell<f32>,
    busy: Cell<bool>,
    syncing: Cell<bool>,
    down: Cell<Hit>,
    closed: Cell<bool>,
    drag_y: Cell<i32>,
}
fn date(n: i32) -> PyResult<NaiveDate> {
    NaiveDate::from_num_days_from_ce_opt(n)
        .filter(|d| (1..=9999).contains(&d.year()))
        .ok_or_else(|| PyValueError::new_err("Invalid calendar date"))
}
fn point(lp: LPARAM, s: f32) -> (i32, i32) {
    (
        (lp as i16 as f32 / s).floor() as i32,
        ((lp >> 16) as i16 as f32 / s).floor() as i32,
    )
}
impl Ui {
    fn invalidate(&self) {
        if !self.closed.get() {
            unsafe {
                InvalidateRect(self.hwnd, null(), 0);
            }
        }
    }
    unsafe fn resize(&self, s: f32) {
        let scale = s.clamp(0.5, 6.);
        if self.scale.replace(scale) != scale {
            let next = Resources::new(scale);
            SendMessageW(self.edit, WM_SETFONT, next.editor_font() as usize, 0);
            self.resources.replace(next);
        }
        SetWindowPos(
            self.edit,
            null_mut(),
            px(33, scale),
            px(147, scale),
            px(340, scale),
            px(66, scale),
            SWP_NOZORDER | SWP_NOACTIVATE,
        );
    }
    unsafe fn sync(&self, focus: bool) {
        // Never borrow the model across a synchronous window call. EDIT sends
        // WM_COMMAND back to its parent during SetWindowTextW.
        self.syncing.set(true);
        let (notes, locked, text) = {
            let m = self.model.borrow();
            (m.page == Page::Notes, m.pending.is_some(), m.text.clone())
        };
        if notes {
            if read(self.edit) != text {
                set(self.edit, &text.replace('\n', "\r\n"));
                SendMessageW(self.edit, EM_SETSEL, usize::MAX, -1);
            }
            SendMessageW(self.edit, EM_SETREADONLY, locked as usize, 0);
            ShowWindow(self.edit, SW_SHOWNA);
            if focus && IsWindowVisible(self.hwnd) != 0 {
                SetForegroundWindow(self.hwnd);
                SetFocus(self.edit);
            }
        } else {
            ShowWindow(self.edit, SW_HIDE);
        }
        self.syncing.set(false);
        self.invalidate();
    }
    unsafe fn editor_changed(&self) {
        if self.syncing.get() {
            return;
        }
        let value = read(self.edit);
        let mut m = self.model.borrow_mut();
        if m.pending.is_none() {
            m.text = value;
            m.result.clear();
        }
        self.invalidate();
    }
    unsafe fn activate(&self, hit: Hit) {
        if matches!(hit, Hit::Year | Hit::Month) {
            self.choose_month(hit == Hit::Year);
            return;
        }
        self.model.borrow_mut().activate(hit);
        if matches!(hit, Hit::Calendar | Hit::Notes | Hit::Save | Hit::Cancel) {
            self.sync(hit == Hit::Cancel);
        } else {
            self.invalidate()
        }
    }
    unsafe fn popup(&self, choices: &[String], selected: Option<usize>) -> Option<usize> {
        if self.busy.replace(true) {
            return None;
        }
        let menu = CreatePopupMenu();
        if menu.is_null() {
            self.busy.set(false);
            return None;
        }
        for (i, label) in choices.iter().enumerate() {
            let flags = if selected == Some(i) {
                MF_CHECKED
            } else {
                MF_STRING
            };
            AppendMenuW(menu, flags, i + 1, wide(label).as_ptr());
        }
        let mut p = POINT::default();
        GetCursorPos(&mut p);
        SetForegroundWindow(self.hwnd);
        let action = TrackPopupMenu(
            menu,
            TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON,
            p.x,
            p.y,
            0,
            self.hwnd,
            null(),
        );
        DestroyMenu(menu);
        self.busy.set(false);
        if action > 0 && !self.closed.get() {
            Some(action as usize - 1)
        } else {
            None
        }
    }
    unsafe fn choose_month(&self, year: bool) {
        let d = self.model.borrow().date;
        if year {
            let mut start = (d.year() - 5).clamp(1, 9989);
            loop {
                let mut labels = vec!["更早年份".to_string()];
                labels.extend((start..start + 11).map(|n| format!("{n} 年")));
                labels.push("更晚年份".to_string());
                let selected = (start..start + 11)
                    .contains(&d.year())
                    .then(|| (d.year() - start + 1) as usize);
                match self.popup(&labels, selected) {
                    Some(0) if start > 1 => start = (start - 11).max(1),
                    Some(12) if start < 9989 => start = (start + 11).min(9989),
                    Some(i @ 1..=11) => {
                        self.model
                            .borrow_mut()
                            .month(start + i as i32 - 1, d.month());
                        break;
                    }
                    _ => break,
                }
            }
        } else {
            let labels: Vec<_> = (1..=12).map(|n| format!("{n} 月")).collect();
            if let Some(i) = self.popup(&labels, Some(d.month0() as usize)) {
                self.model.borrow_mut().month(d.year(), i as u32 + 1);
            }
        }
        self.invalidate();
    }
    unsafe fn row(&self, i: usize, menu: bool) {
        let key = {
            let m = self.model.borrow();
            if m.page == Page::Notes && m.pending.is_some() {
                return;
            }
            item_key(&m, i)
        };
        let Some(key) = key else { return };
        let delete = if menu {
            match self.popup(&["编辑".into(), "删除".into()], None) {
                Some(action) => action == 1,
                None => return,
            }
        } else {
            false
        };
        // A snapshot can arrive while the native context menu is open.
        if item_key(&self.model.borrow(), i).as_ref() != Some(&key) {
            return;
        }
        self.model.borrow_mut().row_action(i, delete);
        self.sync(!delete && key.0 == Page::Notes);
    }
    unsafe fn mouse_down(&self, x: i32, y: i32, double: bool) {
        let hit = self.model.borrow().hit(x, y);
        if let Hit::Row(i) = hit {
            if double {
                self.row(i, false);
                return;
            }
        }
        if GetFocus() == self.edit {
            SetFocus(self.hwnd);
        }
        self.down.set(hit);
        {
            let mut m = self.model.borrow_mut();
            if let Hit::Row(index) = hit {
                m.list_mut().selected = Some(index);
                if m.page == Page::Notes && m.pending.is_none() {
                    m.drag = Some(Drag::Note {
                        index,
                        start: y,
                        slot: None,
                    });
                }
            } else if hit == Hit::Scroll {
                let (top, size) = m.list().thumb(m.top());
                let offset = if (top..top + size).contains(&y) {
                    y - top
                } else {
                    size / 2
                };
                m.drag = Some(Drag::Thumb { offset });
            }
        }
        SetCapture(self.hwnd);
        if hit == Hit::Scroll {
            self.mouse_move(x, y);
        }
        self.invalidate();
    }
    unsafe fn mouse_move(&self, x: i32, y: i32) {
        self.drag_y.set(y);
        let mut m = self.model.borrow_mut();
        let hit = m.hit(x, y);
        let changed = hit != m.hover;
        m.hover = hit;
        match m.drag {
            Some(Drag::Thumb { offset }) => {
                let top = m.top();
                let list = m.list_mut();
                let available = (BOTTOM - top - list.thumb(top).1).max(1);
                list.scroll = (y - top - offset).clamp(0, available) * list.maximum / available;
            }
            Some(Drag::Note { index, start, slot }) if slot.is_some() || (start - y).abs() >= 5 => {
                if slot.is_none() {
                    SetTimer(self.hwnd, SCROLL_TIMER, 55, None);
                }
                m.drag = Some(Drag::Note {
                    index,
                    start,
                    slot: Some(m.cards.slot(y)),
                });
            }
            _ if !changed => return,
            _ => {}
        }
        drop(m);
        self.invalidate();
    }
    fn auto_scroll(&self) {
        let mut m = self.model.borrow_mut();
        if let Some(Drag::Note {
            index,
            start,
            slot: Some(_),
        }) = m.drag
        {
            let y = self.drag_y.get();
            if y < m.top() + 14 {
                m.cards.offset(-15)
            } else if y > BOTTOM - 14 {
                m.cards.offset(15)
            } else {
                return;
            }
            m.drag = Some(Drag::Note {
                index,
                start,
                slot: Some(m.cards.slot(y)),
            });
            self.invalidate();
        }
    }
    unsafe fn mouse_up(&self, x: i32, y: i32) {
        let down = self.down.replace(Hit::None);
        let drag = self.model.borrow_mut().drag.take();
        if GetCapture() == self.hwnd {
            ReleaseCapture();
        }
        KillTimer(self.hwnd, SCROLL_TIMER);
        if let Some(Drag::Note {
            index,
            slot: Some(slot),
            ..
        }) = drag
        {
            if (X..X + W).contains(&x) {
                self.model.borrow_mut().reorder(index, slot)
            }
            self.invalidate();
        } else if down != Hit::None && self.model.borrow().hit(x, y) == down {
            self.activate(down);
        }
    }
    unsafe fn key(&self, key: u16) -> bool {
        if key == VK_ESCAPE {
            let edit = {
                let m = self.model.borrow();
                m.page == Page::Notes && m.editing.is_some()
            };
            if edit {
                self.activate(Hit::Cancel)
            } else {
                ShowWindow(self.hwnd, SW_HIDE);
            }
            return true;
        }
        if key == VK_TAB {
            let page = self.model.borrow().page;
            self.activate(if page == Page::Notes {
                Hit::Calendar
            } else {
                Hit::Notes
            });
            return true;
        }
        if self.model.borrow().page == Page::Notes {
            if key == VK_RETURN {
                SetFocus(self.edit);
                return true;
            }
            return false;
        }
        let mut m = self.model.borrow_mut();
        let day = m.date;
        match key {
            VK_LEFT => m.choose(day - Duration::days(1)),
            VK_RIGHT => m.choose(day + Duration::days(1)),
            VK_UP => m.choose(day - Duration::days(7)),
            VK_DOWN => m.choose(day + Duration::days(7)),
            VK_PRIOR => m.step(-1),
            VK_NEXT => m.step(1),
            VK_HOME => m.activate(Hit::Today),
            VK_RETURN => m.activate(Hit::Add),
            _ => return false,
        }
        self.invalidate();
        true
    }
}
fn item_key(m: &Model, i: usize) -> Option<(Page, String)> {
    let key = if m.page == Page::Notes {
        &m.notes.get(i)?.0
    } else {
        &m.appointments.get(i)?.0
    };
    Some((m.page, key.clone()))
}

unsafe fn attach(hwnd: HWND, ui: &Rc<Ui>) -> PyResult<()> {
    let ptr = Rc::into_raw(ui.clone());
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
    // Each subclass owns a reference until its WM_NCDESTROY. Nested modal
    // dispatch may destroy the window, so pin the UI for this invocation.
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
    if hwnd == ui.edit {
        match msg {
            // ES_MULTILINE does not send EN_CHANGE for WM_SETTEXT.
            WM_SETTEXT => {
                let result = DefSubclassProc(hwnd, msg, wp, lp);
                if result != 0 {
                    ui.editor_changed();
                }
                return result;
            }
            WM_KEYDOWN if wp == VK_ESCAPE as usize || wp == VK_TAB as usize => {
                ui.key(wp as u16);
                return 0;
            }
            WM_KEYDOWN if wp == VK_RETURN as usize && GetKeyState(VK_CONTROL as i32) < 0 => {
                if lp & (1 << 30) == 0 {
                    ui.activate(Hit::Save);
                }
                return 0;
            }
            WM_CHAR if wp == 1 => {
                SendMessageW(hwnd, EM_SETSEL, 0, -1);
                return 0;
            }
            WM_CHAR if wp == 10 || wp == 9 || (wp == 13 && GetKeyState(VK_CONTROL as i32) < 0) => {
                return 0
            }
            WM_SETFOCUS | WM_KILLFOCUS => ui.invalidate(),
            _ => {}
        }
        return DefSubclassProc(hwnd, msg, wp, lp);
    }
    let (x, y) = point(lp, ui.scale.get());
    match msg {
        WM_CLOSE => {
            ShowWindow(hwnd, SW_HIDE);
            return 0;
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
                if let (Ok(mut r), Ok(mut m)) =
                    (ui.resources.try_borrow_mut(), ui.model.try_borrow_mut())
                {
                    view::paint(dc, &mut r, &mut m, GetFocus() == ui.edit);
                }
            }
            if msg == WM_PAINT {
                EndPaint(hwnd, &ps);
            }
            return 0;
        }
        WM_COMMAND if (wp & 0xffff) == EDIT as usize && (wp >> 16) == EN_CHANGE as usize => {
            ui.editor_changed();
            return 0;
        }
        WM_CTLCOLOREDIT | WM_CTLCOLORSTATIC if lp as HWND == ui.edit => {
            let dark = ui.model.borrow().dark;
            let dc = wp as HDC;
            SetBkColor(dc, view::bgr(view::colors(dark).field));
            SetTextColor(dc, view::bgr(if dark { 0xe1ede6 } else { 0x213e34 }));
            return ui.resources.borrow().brushes[dark as usize] as isize;
        }
        WM_KEYDOWN if ui.key(wp as u16) => return 0,
        WM_LBUTTONDOWN | WM_LBUTTONDBLCLK => {
            ui.mouse_down(x, y, msg == WM_LBUTTONDBLCLK);
            return 0;
        }
        WM_LBUTTONUP => {
            ui.mouse_up(x, y);
            return 0;
        }
        WM_RBUTTONUP => {
            let hit = ui.model.borrow().hit(x, y);
            if let Hit::Row(i) = hit {
                ui.row(i, true);
            }
            return 0;
        }
        WM_MOUSEMOVE => {
            let mut track = TRACKMOUSEEVENT {
                cbSize: size_of::<TRACKMOUSEEVENT>() as u32,
                dwFlags: TME_LEAVE,
                hwndTrack: hwnd,
                dwHoverTime: 0,
            };
            TrackMouseEvent(&mut track);
            ui.mouse_move(x, y);
            return 0;
        }
        WM_MOUSELEAVE => {
            ui.model.borrow_mut().hover = Hit::None;
            ui.invalidate();
            return 0;
        }
        WM_SETCURSOR if (lp & 0xffff) == HTCLIENT as isize => {
            let hit = ui.model.borrow().hover;
            SetCursor(LoadCursorW(
                null_mut(),
                if matches!(hit, Hit::None | Hit::Battery) {
                    IDC_ARROW
                } else {
                    IDC_HAND
                },
            ));
            return 1;
        }
        WM_MOUSEWHEEL => {
            let mut p = POINT {
                x: lp as i16 as i32,
                y: (lp >> 16) as i16 as i32,
            };
            ScreenToClient(hwnd, &mut p);
            let mut m = ui.model.borrow_mut();
            let delta = (wp >> 16) as i16 as i32;
            if m.page == Page::Calendar && p.y < px(m.top(), ui.scale.get()) {
                m.step(-delta.signum())
            } else {
                m.list_mut().offset(-delta * 48 / 120)
            }
            ui.invalidate();
            return 0;
        }
        WM_TIMER if wp == SCROLL_TIMER => {
            ui.auto_scroll();
            return 0;
        }
        WM_CAPTURECHANGED => {
            ui.down.set(Hit::None);
            ui.model.borrow_mut().drag = None;
            KillTimer(hwnd, SCROLL_TIMER);
            ui.invalidate();
            return 0;
        }
        _ => {}
    }
    DefSubclassProc(hwnd, msg, wp, lp)
}

#[pyclass(unsendable)]
pub struct HoverPanel {
    ui: Rc<Ui>,
}
impl Drop for HoverPanel {
    fn drop(&mut self) {
        self.close();
    }
}
#[pymethods]
impl HoverPanel {
    #[new]
    fn new(today: i32) -> PyResult<Self> {
        let model = Model::new(date(today)?);
        unsafe {
            let module = GetModuleHandleW(null());
            let class = w!("DeskBuddy.Hover.v4");
            let wc = WNDCLASSW {
                style: CS_DBLCLKS,
                lpfnWndProc: Some(DefWindowProcW),
                hInstance: module,
                lpszClassName: class,
                hCursor: LoadCursorW(null_mut(), IDC_ARROW),
                ..Default::default()
            };
            if RegisterClassW(&wc) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS {
                return Err(os_error());
            }
            let hwnd = CreateWindowExW(
                WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
                class,
                w!("DeskBuddy · 月历"),
                WS_POPUP | WS_CLIPCHILDREN,
                0,
                0,
                WIDTH,
                HEIGHT,
                null_mut(),
                null_mut(),
                module,
                null(),
            );
            if hwnd.is_null() {
                return Err(os_error());
            }
            let edit = CreateWindowExW(
                0,
                w!("EDIT"),
                w!(""),
                WS_CHILD
                    | WS_VSCROLL
                    | (ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN | ES_NOHIDESEL) as u32,
                0,
                0,
                1,
                1,
                hwnd,
                EDIT as HMENU,
                module,
                null(),
            );
            if edit.is_null() {
                let error = os_error();
                DestroyWindow(hwnd);
                return Err(error);
            }
            let panel = Self {
                ui: Rc::new(Ui {
                    hwnd,
                    edit,
                    model: RefCell::new(model),
                    resources: RefCell::new(Resources::new(1.)),
                    scale: Cell::new(1.),
                    busy: Cell::new(false),
                    syncing: Cell::new(false),
                    down: Cell::new(Hit::None),
                    closed: Cell::new(false),
                    drag_y: Cell::new(0),
                }),
            };
            attach(hwnd, &panel.ui)?;
            attach(edit, &panel.ui)?;
            SendMessageW(edit, EM_LIMITTEXT, 0, 0);
            SendMessageW(
                edit,
                WM_SETFONT,
                panel.ui.resources.borrow().editor_font() as usize,
                0,
            );
            panel.ui.resize(1.);
            Ok(panel)
        }
    }
    #[getter]
    fn handle(&self) -> usize {
        if self.ui.closed.get() {
            0
        } else {
            self.ui.hwnd as usize
        }
    }
    fn close(&self) {
        if !self.ui.closed.replace(true) {
            unsafe {
                DestroyWindow(self.ui.hwnd);
            }
        }
    }
    fn events(&self) -> Vec<Event> {
        std::mem::take(&mut self.ui.model.borrow_mut().events)
    }
    fn visible(&self) -> bool {
        !self.ui.closed.get() && unsafe { IsWindowVisible(self.ui.hwnd) != 0 }
    }
    fn interacting(&self) -> bool {
        self.ui.busy.get()
            || self.ui.model.borrow().drag.is_some()
            || unsafe { GetFocus() == self.ui.edit }
    }
    fn hide(&self) {
        if self.visible() {
            unsafe {
                ShowWindow(self.ui.hwnd, SW_HIDE);
            }
        }
    }
    fn show_at(&self, x: i32, y: i32, scale: f32) -> PyResult<()> {
        if self.ui.closed.get() || !(0.5..=6.).contains(&scale) {
            return Err(PyValueError::new_err("Invalid panel scale or handle"));
        }
        unsafe {
            self.ui.resize(scale);
            self.ui.sync(false);
            if SetWindowPos(
                self.ui.hwnd,
                HWND_TOPMOST,
                x,
                y,
                px(WIDTH, scale),
                px(HEIGHT, scale),
                SWP_NOACTIVATE | SWP_SHOWWINDOW,
            ) == 0
            {
                return Err(os_error());
            }
            self.ui.invalidate();
        }
        Ok(())
    }
    fn update_style(&self, today: i32, dark: bool) -> PyResult<()> {
        let mut m = self.ui.model.borrow_mut();
        let today = date(today)?;
        if m.today != today || m.dark != dark {
            m.dark = dark;
            m.today = today;
            self.ui.invalidate();
            unsafe {
                InvalidateRect(self.ui.edit, null(), 1);
            }
        }
        Ok(())
    }
    fn calendar_range(&self) -> (i32, i32, i32) {
        let m = self.ui.model.borrow();
        let n = m.start().num_days_from_ce();
        (n.max(1), (n + 41).min(3652059), m.date.num_days_from_ce())
    }
    fn set_agenda(&self, marked: Vec<i32>, rows: Vec<Appointment>) {
        let mut m = self.ui.model.borrow_mut();
        m.marked = marked.into_iter().collect();
        if m.appointments != rows {
            m.appointments = rows;
            m.agenda = List::default();
        }
        self.ui.invalidate();
    }
    fn set_calendar_status(&self, connected: bool, millivolts: i32, percent: i32) {
        self.ui.model.borrow_mut().calendar_link = Device {
            connected,
            millivolts,
            percent: (percent >= 0).then_some(percent),
        };
        self.ui.invalidate();
    }
    fn set_notes(
        &self,
        notes: Vec<Note>,
        queued: usize,
        unread: usize,
        connected: bool,
        millivolts: i32,
        percent: i32,
    ) {
        let mut m = self.ui.model.borrow_mut();
        m.touch_link = Device {
            connected,
            millivolts,
            percent: (percent >= 0).then_some(percent),
        };
        m.queued = queued;
        m.unread = unread;
        if m.notes != notes {
            m.cards.selected = None;
            m.cards.rows.clear();
            m.drag = None;
            m.notes = notes;
        }
        self.ui.invalidate();
    }
    fn prepare(&self) {
        let mut m = self.ui.model.borrow_mut();
        if m.text.is_empty() && m.editing.is_none() {
            m.switch(Page::Calendar)
        }
    }
    fn is_notes(&self) -> bool {
        self.ui.model.borrow().page == Page::Notes
    }
    fn write_note(&self) {
        self.ui.model.borrow_mut().switch(Page::Notes);
        unsafe {
            self.ui.sync(true);
        }
    }
    fn set_draft(&self, value: String) {
        if self.ui.model.borrow().pending.is_none() {
            self.ui.model.borrow_mut().text = value;
            unsafe {
                self.ui.sync(false);
            }
        }
    }
    fn send_note(&self) {
        unsafe { self.ui.activate(Hit::Save) }
    }
    fn delete_note(&self, id: String) {
        self.ui.model.borrow_mut().begin_delete(id);
        unsafe {
            self.ui.sync(false);
        }
    }
    fn complete(&self, error: String) {
        self.ui.model.borrow_mut().complete(error);
        unsafe {
            self.ui.sync(false);
        }
    }
    fn error(&self, message: String) {
        self.ui.model.borrow_mut().result = message;
        self.ui.invalidate();
    }
    fn confirm(&self, py: Python<'_>, kind: &str, text: &str) -> bool {
        if self.ui.closed.get() || self.ui.busy.replace(true) {
            return false;
        }
        let message = wide(&format!("确定删除{kind}吗？\n\n{text}"));
        let title = wide(&format!("删除{kind}"));
        let hwnd = self.ui.hwnd as usize;
        let result = py.detach(move || unsafe {
            MessageBoxW(
                hwnd as HWND,
                message.as_ptr(),
                title.as_ptr(),
                MB_OKCANCEL | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND,
            )
        });
        self.ui.busy.set(false);
        result == IDOK && !self.ui.closed.get()
    }
    fn tooltip(&self) -> String {
        let m = self.ui.model.borrow();
        match m.hover {
            Hit::Row(i) if m.page == Page::Calendar => m
                .appointments
                .get(i)
                .map(|row| format!("{}\n{}\n{}", row.2, row.3, row.4))
                .unwrap_or_default(),
            Hit::Battery => {
                let link = if m.page == Page::Notes {
                    &m.touch_link
                } else {
                    &m.calendar_link
                };
                if !link.connected {
                    "蓝牙未连接".into()
                } else if link.millivolts > 0 {
                    format!(
                        "电压 {:.2} V · 电量为估算值",
                        link.millivolts as f64 / 1000.
                    )
                } else {
                    "暂无电量数据".into()
                }
            }
            Hit::Row(_) => "双击编辑 · 右键操作 · 拖动排序".into(),
            _ => String::new(),
        }
    }
}
