//! Layout in logical pixels. Native controls handle text selection, IME and dates.
use super::*;
const BODY: usize = 1;
const BOLD: usize = 2;
const BRAND: usize = 5;
impl Form {
    fn px(&self, n: i32) -> i32 {
        px(n, self.scale.get())
    }
    fn logical(&self, n: i32) -> i32 {
        (n as f32 / self.scale.get()).round() as i32
    }
    pub(super) unsafe fn outer(&self, w: i32, h: i32) -> (i32, i32) {
        let mut r = RECT {
            left: 0,
            top: 0,
            right: self.px(w),
            bottom: self.px(h),
        };
        windows_sys::Win32::UI::HiDpi::AdjustWindowRectExForDpi(
            &mut r,
            STYLE,
            0,
            WS_EX_TOPMOST,
            self.px(96) as u32,
        );
        (r.right - r.left, r.bottom - r.top)
    }
    unsafe fn size(&self) -> (i32, i32) {
        let mut r = RECT::default();
        GetClientRect(self.hwnd, &mut r);
        (self.logical(r.right), self.logical(r.bottom))
    }
    pub(super) unsafe fn rescale(&self, scale: f32) {
        self.scale.set(scale);
        let next = Resources::new(scale);
        let list = self.handles.borrow().clone();
        for (id, h) in list {
            let font = next.fonts[if id == HINT { 4 } else { BODY }];
            SendMessageW(h, WM_SETFONT, font as usize, 0);
            if matches!(id, TITLE | MINUTES | LOCATION | NOTES | INPUT | HINT) {
                SendMessageW(
                    h,
                    EM_SETMARGINS,
                    (EC_LEFTMARGIN | EC_RIGHTMARGIN) as usize,
                    0,
                );
            }
        }
        self.gfx.replace(next);
    }
    pub(super) unsafe fn layout(&self) {
        let (w, h) = self.size();
        let place = |id, x, y, width: i32, height: i32| {
            MoveWindow(
                self.get(id),
                self.px(x),
                self.px(y),
                self.px(width.max(1)),
                self.px(height.max(1)),
                1,
            );
        };
        if self.editor {
            place(HINT, 26, 57, w - 52, 24);
            place(TITLE, 134, 100, w - 172, 23);
            place(START, 122, 142, 196, 34);
            place(TIME, 332, 142, 110, 34);
            place(ALL_DAY, 466, 142, 76, 34);
            place(HAS_END, 26, 190, 92, 34);
            place(END, 122, 190, 196, 34);
            place(END_TIME, 332, 190, 110, 34);
            place(REMIND, 26, 238, 92, 34);
            place(MINUTES, 181, 245, 64, 23);
            place(LOCATION, 134, 292, w - 172, 23);
            place(REPEAT, 122, 338, 148, 180);
            place(HAS_UNTIL, 288, 334, 74, 36);
            place(UNTIL, 366, 335, w - 392, 34);
            place(NOTES, 134, 396, w - 170, h - 512);
            place(DELETE, 26, h - 62, 135, 39);
            place(CANCEL, w - 256, h - 62, 100, 39);
            place(SAVE, w - 146, h - 62, 120, 39);
        } else {
            place(HINT, 38, 73, w - 76, 46);
            let count = self.attachments.borrow().len();
            place(
                INPUT,
                38,
                156,
                w - 76,
                h - 299 - if count > 0 { 74 } else { 0 },
            );
            let width = (w - 52 - 3 * 8) / 4;
            for id in FIRST..=LAST {
                place(id, 26 + (id - FIRST) * (width + 8), h - 195, width, 62)
            }
            place(PASTE, 26, h - 113, 75, 39);
            place(SNIP, 110, h - 113, 75, 39);
            place(FILE, 194, h - 113, 75, 39);
            place(RESET, 278, h - 113, 86, 39);
            place(SAVE, w - 167, h - 113, 141, 39);
            place(UNDO, w - 126, h - 55, 100, 33);
        }
        self.invalidate();
    }
    pub(super) unsafe fn paint(&self, dc: HDC) {
        let saved = SaveDC(dc);
        let gfx = self.gfx.borrow();
        let canvas = Canvas::plain(dc, &gfx, self.dark.get());
        let c = &canvas.col;
        let (w, h) = self.size();
        canvas.block((0, 0, w + 1, h + 1), 0, c.paper);
        let field = |id, x, y, w, h| {
            canvas.block(
                (x, y, w, h),
                8,
                if GetFocus() == self.get(id) {
                    c.accent
                } else {
                    c.edge
                },
            );
            canvas.block((x + 1, y + 1, w - 2, h - 2), 7, c.field);
        };
        if self.editor {
            canvas.label("修改日程", (26, 13, w - 52, 39), BRAND, c.ink);
            let day = self.checked(ALL_DAY);
            for (s, y) in [
                ("日程名称", 93),
                (
                    if self.series.get() {
                        "系列起始"
                    } else {
                        "开始时间"
                    },
                    141,
                ),
                ("地点", 285),
                ("重复", 333),
                ("备注", 385),
            ] {
                canvas.label(s, (26, y, 94, 36), BOLD, c.ink);
            }
            field(TITLE, 122, 92, w - 148, 37);
            if day {
                canvas.label("含当天", (332, 190, 150, 34), BODY, c.muted);
                canvas.label(
                    "当天首次连接日历屏时提醒一次",
                    (122, 238, w - 150, 34),
                    BODY,
                    c.muted,
                );
            } else {
                canvas.label("提前", (122, 238, 44, 34), BODY, c.muted);
                field(MINUTES, 169, 237, 88, 36);
                canvas.label("分钟", (268, 238, 100, 34), BODY, c.muted);
            }
            field(LOCATION, 122, 284, w - 148, 37);
            field(NOTES, 122, 383, w - 148, h - 488);
            canvas.draw(
                &self.error.borrow(),
                (26, h - 102, w - 52, 38),
                4,
                c.danger,
                DT_WORDBREAK | DT_NOPREFIX | DT_END_ELLIPSIS,
            );
        } else {
            canvas.label("记日程", (26, 12, 156, 40), BRAND, c.ink);
            canvas.draw(
                "支持文字、图片和文件",
                (185, 15, w - 211, 36),
                BODY,
                c.muted,
                DT_VCENTER | DT_SINGLELINE | DT_RIGHT | DT_NOPREFIX,
            );
            canvas.block((26, 61, w - 52, 70), 10, c.soft);
            field(
                INPUT,
                26,
                143,
                w - 52,
                h - 274
                    - if self.attachments.borrow().is_empty() {
                        0
                    } else {
                        74
                    },
            );
            canvas.label(
                "Ctrl + Enter 发送     ·     Esc 收起",
                (26, h - 55, 343, 33),
                4,
                c.muted,
            );
        }
        RestoreDC(dc, saved);
    }
    pub(super) unsafe fn draw_check(&self, dc: HDC, id: i32) {
        let hwnd = self.get(id);
        let saved = SaveDC(dc);
        let gfx = self.gfx.borrow();
        let canvas = Canvas::plain(dc, &gfx, self.dark.get());
        let c = &canvas.col;
        let mut rect = RECT::default();
        GetClientRect(hwnd, &mut rect);
        let (w, h) = (self.logical(rect.right), self.logical(rect.bottom));
        let checked = self.checked(id);
        let enabled = IsWindowEnabled(hwnd) != 0;
        canvas.block((0, 0, w + 1, h + 1), 0, c.paper);
        canvas.block(
            (1, h / 2 - 8, 16, 16),
            4,
            if !enabled {
                c.edge
            } else if checked {
                c.action
            } else {
                c.muted
            },
        );
        if checked {
            canvas.center(
                "✓",
                (1, h / 2 - 10, 16, 20),
                BOLD,
                if enabled { 0xffffff } else { c.muted },
            );
        } else {
            canvas.block((2, h / 2 - 7, 14, 14), 3, c.paper)
        }
        canvas.label(
            &read(hwnd),
            (23, 0, w - 23, h),
            BODY,
            if enabled { c.ink } else { c.muted },
        );
        if GetFocus() == hwnd {
            DrawFocusRect(dc, &rect);
        }
        RestoreDC(dc, saved);
    }
    pub(super) unsafe fn draw_button(&self, item: &DRAWITEMSTRUCT) {
        let id = item.CtlID as i32;
        let dc = item.hDC;
        let saved = SaveDC(dc);
        let gfx = self.gfx.borrow();
        let canvas = Canvas::plain(dc, &gfx, self.dark.get());
        let c = &canvas.col;
        let (w, h) = (
            self.logical(item.rcItem.right),
            self.logical(item.rcItem.bottom),
        );
        let selected = item.itemState & ODS_SELECTED != 0;
        let disabled = item.itemState & ODS_DISABLED != 0;
        let (paper, ink) = if disabled {
            (c.soft, c.muted)
        } else if id == SAVE {
            (if selected { 0x234337 } else { c.action }, 0xffffff)
        } else {
            (
                if selected { c.edge } else { c.soft },
                if id == DELETE { c.danger } else { c.accent },
            )
        };
        canvas.block((0, 0, w + 1, h + 1), 0, c.paper);
        canvas.block((0, 0, w, h), 8, paper);
        if (FIRST..=LAST).contains(&id) {
            if let Some((name, pixels)) = self.attachments.borrow().get((id - FIRST) as usize) {
                if pixels.is_empty() {
                    canvas.label(name, (9, 0, w - 34, h), 4, ink);
                } else {
                    let info = BITMAPINFO {
                        bmiHeader: BITMAPINFOHEADER {
                            biSize: size_of::<BITMAPINFOHEADER>() as u32,
                            biWidth: 192,
                            biHeight: -96,
                            biPlanes: 1,
                            biBitCount: 32,
                            biCompression: BI_RGB,
                            ..Default::default()
                        },
                        ..Default::default()
                    };
                    SetStretchBltMode(dc, HALFTONE);
                    StretchDIBits(
                        dc,
                        self.px(6),
                        self.px(7),
                        self.px(96),
                        self.px(48),
                        0,
                        0,
                        192,
                        96,
                        pixels.as_ptr().cast(),
                        &info,
                        DIB_RGB_COLORS,
                        SRCCOPY,
                    );
                }
                canvas.center("×", (w - 27, 0, 25, h), BOLD, c.muted);
            }
        } else {
            canvas.center(&read(item.hwndItem), (0, 0, w, h), BOLD, ink);
        }
        if item.itemState & ODS_FOCUS != 0 {
            let mut rect = item.rcItem;
            InflateRect(&mut rect, -4, -4);
            DrawFocusRect(dc, &rect);
        }
        RestoreDC(dc, saved);
    }
}
