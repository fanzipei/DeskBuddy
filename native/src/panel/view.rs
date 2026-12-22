//! Double buffered panel. Geometry and input use the same 96-DPI coordinates.
use super::model::*;
use crate::shell::wide;
use chrono::{Datelike, Duration};
use std::{mem::size_of, ptr::null_mut};
use windows_sys::{
    core::w,
    Win32::{Foundation::*, Graphics::Gdi::*},
};

pub struct Colors {
    pub paper: u32,
    pub soft: u32,
    pub ink: u32,
    pub muted: u32,
    pub accent: u32,
    pub action: u32,
    pub edge: u32,
    pub orange: u32,
    pub danger: u32,
    pub field: u32,
}
pub fn colors(dark: bool) -> Colors {
    if dark {
        Colors {
            paper: 0x1b2521,
            soft: 0x293832,
            ink: 0xe1ede6,
            muted: 0xa2b6ac,
            accent: 0xa3d6b9,
            action: 0x396d57,
            edge: 0x40554a,
            orange: 0xf5b580,
            danger: 0xffb7a9,
            field: 0x14201b,
        }
    } else {
        Colors {
            paper: 0xfbfcf8,
            soft: 0xedf2eb,
            ink: 0x213e34,
            muted: 0x60776c,
            accent: 0x285f49,
            action: 0x305e4e,
            edge: 0xdce5db,
            orange: 0xd47b38,
            danger: 0xa13c32,
            field: 0xffffff,
        }
    }
}
pub fn bgr(v: u32) -> u32 {
    (v & 255) << 16 | (v & 0xff00) | (v >> 16) & 255
}
pub fn px(n: i32, s: f32) -> i32 {
    (n as f32 * s).round() as i32
}
const SMALL: usize = 0;
const BODY: usize = 1;
const BOLD: usize = 2;
const TITLE: usize = 3;
const NORMAL: usize = 4;
const BRAND: usize = 5;

pub struct Resources {
    pub scale: f32,
    pub fonts: [HFONT; 6],
    pub brushes: [HBRUSH; 2],
    logo: Vec<u8>,
    logo_size: (i32, i32),
    day: u32,
}
impl Resources {
    pub unsafe fn new(s: f32) -> Self {
        let fonts = [
            (12, 400),
            (14, 400),
            (14, 600),
            (17, 600),
            (13, 400),
            (23, 700),
        ]
        .map(|(n, weight)| {
            CreateFontW(
                -px(n, s),
                0,
                0,
                0,
                weight,
                0,
                0,
                0,
                DEFAULT_CHARSET as u32,
                0,
                0,
                CLEARTYPE_QUALITY as u32,
                0,
                w!("Microsoft YaHei UI"),
            )
        });
        Self {
            scale: s,
            fonts,
            brushes: [false, true].map(|dark| CreateSolidBrush(bgr(colors(dark).field))),
            logo: vec![],
            logo_size: (0, 0),
            day: 0,
        }
    }
    pub fn editor_font(&self) -> HFONT {
        self.fonts[BODY]
    }
    pub(crate) unsafe fn logo(&mut self, dc: HDC, day: u32) {
        if self.day != day {
            let (width, height, pixels) =
                crate::mascot::render(self.scale * 0.32, day as u8, false, false);
            self.logo_size = (width, height);
            self.logo = pixels;
            self.day = day;
        }
        let (cx, cy) = self.logo_size;
        let temp = CreateCompatibleDC(dc);
        if temp.is_null() {
            return;
        }
        let info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: cx,
                biHeight: -cy,
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bits = null_mut();
        let bmp = CreateDIBSection(temp, &info, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
        if !bmp.is_null() {
            std::ptr::copy_nonoverlapping(self.logo.as_ptr(), bits.cast(), self.logo.len());
            let old = SelectObject(temp, bmp);
            AlphaBlend(
                dc,
                px(18, self.scale),
                px(12, self.scale),
                cx,
                cy,
                temp,
                0,
                0,
                cx,
                cy,
                BLENDFUNCTION {
                    BlendOp: AC_SRC_OVER as u8,
                    BlendFlags: 0,
                    SourceConstantAlpha: 255,
                    AlphaFormat: AC_SRC_ALPHA as u8,
                },
            );
            SelectObject(temp, old);
            DeleteObject(bmp);
        }
        DeleteDC(temp);
    }
}
impl Drop for Resources {
    fn drop(&mut self) {
        unsafe {
            for f in self.fonts {
                DeleteObject(f);
            }
            for b in self.brushes {
                DeleteObject(b);
            }
        }
    }
}
type Area = (i32, i32, i32, i32);
pub struct Canvas<'a> {
    dc: HDC,
    resources: &'a Resources,
    pub col: Colors,
    hover: Hit,
}
const LINE: u32 = DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX;
const WRAP: u32 = DT_WORDBREAK | DT_EDITCONTROL | DT_NOPREFIX;
impl<'a> Canvas<'a> {
    pub unsafe fn plain(dc: HDC, resources: &'a Resources, dark: bool) -> Self {
        SelectObject(dc, GetStockObject(DC_BRUSH));
        SelectObject(dc, GetStockObject(NULL_PEN));
        SetBkMode(dc, TRANSPARENT as i32);
        Self {
            dc,
            resources,
            col: colors(dark),
            hover: Hit::None,
        }
    }
    fn p(&self, n: i32) -> i32 {
        px(n, self.resources.scale)
    }
    fn rect(&self, (x, y, w, h): Area) -> RECT {
        RECT {
            left: self.p(x),
            top: self.p(y),
            right: self.p(x + w),
            bottom: self.p(y + h),
        }
    }
    pub fn block(&self, area: Area, r: i32, color: u32) {
        let b = self.rect(area);
        unsafe {
            SetDCBrushColor(self.dc, bgr(color));
            if r == 0 {
                FillRect(self.dc, &b, GetStockObject(DC_BRUSH));
            } else {
                let d = self.p(2 * r);
                RoundRect(self.dc, b.left, b.top, b.right + 1, b.bottom + 1, d, d);
            }
        }
    }
    fn line(&self, points: &[(i32, i32)], width: i32, rgb: u32) {
        unsafe {
            let pen = CreatePen(PS_SOLID, self.p(width).max(1), bgr(rgb));
            let old = SelectObject(self.dc, pen);
            for (i, &(x, y)) in points.iter().enumerate() {
                if i == 0 {
                    MoveToEx(self.dc, self.p(x), self.p(y), null_mut());
                } else {
                    LineTo(self.dc, self.p(x), self.p(y));
                }
            }
            SelectObject(self.dc, old);
            DeleteObject(pen);
        }
    }
    pub fn draw(&self, text: &str, area: Area, font: usize, rgb: u32, flags: u32) -> i32 {
        let mut b = self.rect(area);
        let mut s = wide(text);
        unsafe {
            SelectObject(self.dc, self.resources.fonts[font]);
            SetTextColor(self.dc, bgr(rgb));
            DrawTextW(self.dc, s.as_mut_ptr(), (s.len() - 1) as i32, &mut b, flags)
        }
    }
    pub fn label(&self, text: &str, area: Area, font: usize, color: u32) {
        self.draw(text, area, font, color, LINE);
    }
    pub fn center(&self, text: &str, area: Area, font: usize, color: u32) {
        self.draw(text, area, font, color, LINE | DT_CENTER);
    }
    fn button(&self, text: &str, area: Area, id: Hit, primary: bool) {
        let hovered = id == self.hover;
        let c = &self.col;
        self.block(
            area,
            9,
            match (primary, hovered) {
                (true, true) => 0x417962,
                (true, false) => c.action,
                (false, true) => c.edge,
                _ => c.soft,
            },
        );
        self.center(text, area, BOLD, if primary { 0xffffff } else { c.accent });
    }
    fn header(&self, model: &Model) {
        let c = &self.col;
        self.label("DeskBuddy", (61, 10, 215, 41), BRAND, c.ink);
        if self.hover == Hit::Settings {
            self.block((316, 14, 69, 32), 9, c.soft)
        }
        self.center("设置", (316, 14, 69, 32), BODY, c.accent);
        self.block((X, 59, W, 36), 10, c.soft);
        for (x, label, page, hit) in [
            (24, "日程", Page::Calendar, Hit::Calendar),
            (204, "小屏", Page::Notes, Hit::Notes),
        ] {
            let area = (x, 62, 178, 30);
            if model.page == page {
                self.block(area, 8, c.action)
            } else if self.hover == hit {
                self.block(area, 8, c.edge)
            }
            self.center(
                label,
                area,
                BOLD,
                if model.page == page {
                    0xffffff
                } else {
                    c.muted
                },
            );
        }
    }
    fn calendar(&self, m: &Model) {
        let c = &self.col;
        for (mid, dir, hit) in [(39, -1, Hit::Back), (367, 1, Hit::Next)] {
            if self.hover == hit {
                self.block((mid - 17, 106, 34, 32), 9, c.soft)
            }
            self.line(
                &[
                    (mid - dir * 3, 116),
                    (mid + dir * 3, 122),
                    (mid - dir * 3, 128),
                ],
                2,
                c.accent,
            );
        }
        for (area, text, hit) in [
            (
                (64, 106, 77, 32),
                format!("{} 年", m.date.year()),
                Hit::Year,
            ),
            (
                (142, 106, 62, 32),
                format!("{} 月", m.date.month()),
                Hit::Month,
            ),
        ] {
            if self.hover == hit {
                self.block(area, 7, c.soft)
            }
            self.center(&text, area, TITLE, c.ink);
        }
        if self.hover == Hit::Today {
            self.block((260, 107, 80, 30), 8, c.soft)
        }
        self.center("回到今天", (260, 106, 80, 32), NORMAL, c.accent);
        let weekdays = ["一", "二", "三", "四", "五", "六", "日"];
        for (i, day) in weekdays.iter().enumerate() {
            self.center(day, (X + i as i32 * 52, 143, 52, 27), SMALL, c.muted);
        }
        let first = m.start();
        for i in 0..42 {
            let d = first + Duration::days(i);
            if !(1..=9999).contains(&d.year()) {
                continue;
            }
            let x = X + (i as i32 % 7) * 52;
            let y = GRID + (i as i32 / 7) * CELL;
            let selected = d == m.date;
            if selected {
                self.block((x + 5, y + 1, 42, 30), 10, c.action)
            } else if self.hover == Hit::Day(d) || d == m.today {
                self.block((x + 5, y + 1, 42, 30), 10, c.soft)
            }
            let color = if selected {
                0xffffff
            } else if d.month() != m.date.month() {
                if m.dark {
                    0x778a80
                } else {
                    0x98a79e
                }
            } else if d == m.today {
                c.accent
            } else if i % 7 >= 5 {
                c.muted
            } else {
                c.ink
            };
            self.center(
                &d.day().to_string(),
                (x, y, 52, 28),
                if selected || d == m.today { BOLD } else { BODY },
                color,
            );
            if m.marked.contains(&d.num_days_from_ce()) {
                self.block(
                    (x + 24, y + 24, 4, 4),
                    2,
                    if selected { 0xffd39a } else { c.orange },
                )
            }
        }
        let day = format!(
            "{} 月 {} 日  ·  星期{}",
            m.date.month(),
            m.date.day(),
            weekdays[m.date.weekday().num_days_from_monday() as usize]
        );
        self.label(&day, (X, 374, 250, 37), BOLD, c.ink);
        self.button("＋ 记日程", (281, 375, 104, 34), Hit::Add, true);
    }
    fn notes(&self, m: &Model, focus: bool) {
        let c = &self.col;
        self.label(
            &format!("{} 条待同步  ·  {} 条未读新闻", m.queued, m.unread),
            (X, 103, 350, 26),
            NORMAL,
            c.muted,
        );
        self.block((X, 137, W, 86), 10, if focus { c.accent } else { c.edge });
        self.block((X + 1, 138, W - 2, 84), 9, c.field);
        let editing = m.editing.is_some();
        if editing {
            self.block(
                (X, 232, 93, 36),
                9,
                if self.hover == Hit::Remove {
                    c.edge
                } else {
                    c.soft
                },
            );
            self.center("删除便签", (X, 232, 93, 36), BODY, c.danger);
            self.button("取消", (200, 232, 68, 36), Hit::Cancel, false);
        }
        let label = if m.pending.is_some() {
            "处理中…"
        } else if editing {
            "保存修改"
        } else {
            "保存到小屏"
        };
        self.button(
            label,
            (276, 232, 109, 36),
            Hit::Save,
            m.pending.is_none() && !m.text.trim().is_empty(),
        );
        if !editing {
            self.label("Ctrl + Enter 保存", (X, 232, 190, 36), SMALL, c.muted)
        }
        self.label("最近便签", (X, 269, 85, 30), BOLD, c.ink);
        let (label, color) = if m.result.is_empty() {
            ("双击编辑 · 拖动排序", c.muted)
        } else if matches!(m.result.as_str(), "已删除" | "已保存") {
            (m.result.as_str(), c.accent)
        } else {
            (m.result.as_str(), c.danger)
        };
        self.draw(label, (110, 269, 275, 30), SMALL, color, LINE | DT_RIGHT);
    }
    fn cards(&self, m: &mut Model) {
        let top = m.top();
        let c = &self.col;
        let notes = m.page == Page::Notes;
        let mut y = top;
        let mut rows = vec![];
        if notes {
            for (_, text) in &m.notes {
                let height = self.draw(text, (0, 0, 324, 0), BODY, c.ink, WRAP | DT_CALCRECT);
                let h = (height as f32 / self.resources.scale).ceil() as i32;
                let end = y + 20 + h.max(20);
                rows.push((y, end));
                y = end + 7;
            }
        } else {
            for row in &m.appointments {
                let end = y + if row.3.is_empty() { 40 } else { 58 };
                rows.push((y, end));
                y = end + 6;
            }
        }
        let list = m.list_mut();
        list.rows = rows;
        list.maximum = list.rows.last().map_or(0, |p| (p.1 - BOTTOM).max(0));
        list.offset(0);
        let list = m.list();
        if list.rows.is_empty() {
            self.block((X, top, W, 48), 10, c.soft);
            self.label(
                if notes {
                    "还没有便签"
                } else {
                    "当天没有日程"
                },
                (X + 14, top, W - 28, 48),
                NORMAL,
                c.muted,
            );
            return;
        }
        let saved = unsafe { SaveDC(self.dc) };
        unsafe {
            IntersectClipRect(
                self.dc,
                self.p(X),
                self.p(top),
                self.p(X + W),
                self.p(BOTTOM),
            );
        }
        let width = if list.maximum > 0 { W - 12 } else { W };
        for (i, &(a, b)) in list.rows.iter().enumerate() {
            let y = a - list.scroll;
            if y >= BOTTOM {
                break;
            }
            if b - list.scroll <= top {
                continue;
            }
            let h = b - a;
            let active = list.selected == Some(i);
            self.block(
                (X, y, width, h),
                9,
                if self.hover == Hit::Row(i) {
                    c.edge
                } else {
                    c.soft
                },
            );
            if active {
                self.block((X + 3, y + 9, 3, h - 18), 1, c.action)
            }
            if notes {
                self.draw(
                    &m.notes[i].1,
                    (X + 14, y + 10, 324, h - 16),
                    BODY,
                    c.ink,
                    WRAP,
                );
            } else {
                let (_, time, title, loc, _) = &m.appointments[i];
                self.label(time, (X + 13, y + 1, 56, 38), BOLD, c.accent);
                self.label(title, (X + 76, y + 1, width - 86, 38), BODY, c.ink);
                if !loc.is_empty() {
                    self.label(loc, (X + 76, y + 30, width - 86, 22), SMALL, c.muted)
                }
            }
        }
        if let Some(Drag::Note {
            slot: Some(slot), ..
        }) = m.drag
        {
            let pos = list.rows.get(slot).map_or(y - 4, |row| row.0 - 3);
            self.block(
                (X, (pos - list.scroll).clamp(top, BOTTOM - 3), width, 3),
                1,
                c.action,
            );
        }
        if list.maximum > 0 {
            let (y, h) = list.thumb(top);
            self.block(
                (379, y, 5, h),
                2,
                if m.hover == Hit::Scroll {
                    c.accent
                } else {
                    c.muted
                },
            );
        }
        unsafe {
            RestoreDC(self.dc, saved);
        }
    }
    fn status(&self, m: &Model) {
        let c = &self.col;
        let s = if m.page == Page::Calendar {
            &m.calendar_link
        } else {
            &m.touch_link
        };
        self.block((X, 556, W, 1), 0, c.edge);
        self.label(
            if m.page == Page::Calendar {
                "双击编辑 · 右键操作"
            } else {
                "触屏"
            },
            (X, 559, 175, 34),
            SMALL,
            c.muted,
        );
        let ink = if s.connected { c.accent } else { c.muted };
        self.line(
            &[
                (208, 570),
                (220, 580),
                (213, 585),
                (213, 566),
                (220, 571),
                (208, 581),
            ],
            2,
            ink,
        );
        if !s.connected {
            self.line(&[(205, 585), (223, 566)], 1, ink)
        }
        self.label(
            if s.connected {
                "已连接"
            } else {
                "未连接"
            },
            (228, 559, 64, 34),
            SMALL,
            ink,
        );
        self.block((305, 569, 26, 14), 3, ink);
        self.block((307, 571, 22, 10), 1, c.paper);
        self.block((332, 573, 2, 6), 1, ink);
        let mut text = "—".into();
        if let Some(value) = s.percent.filter(|_| s.connected) {
            let value = value.clamp(0, 100);
            let n = (value * 20 + 50) / 100;
            if n > 0 {
                self.block(
                    (308, 572, n, 8),
                    1,
                    if value <= 15 { c.orange } else { ink },
                )
            }
            text = format!("{value}%");
        }
        self.label(&text, (341, 559, 44, 34), SMALL, ink);
    }
}

pub unsafe fn paint(target: HDC, resources: &mut Resources, model: &mut Model, focus: bool) {
    let s = resources.scale;
    let w = px(WIDTH, s);
    let h = px(HEIGHT, s);
    let dc = CreateCompatibleDC(target);
    if dc.is_null() {
        return;
    }
    let bmp = CreateCompatibleBitmap(target, w, h);
    if bmp.is_null() {
        DeleteDC(dc);
        return;
    }
    let old = SelectObject(dc, bmp);
    SelectObject(dc, GetStockObject(DC_BRUSH));
    SelectObject(dc, GetStockObject(NULL_PEN));
    SetBkMode(dc, TRANSPARENT as i32);
    {
        let c = Canvas {
            dc,
            resources,
            col: colors(model.dark),
            hover: model.hover,
        };
        c.block((0, 0, WIDTH, HEIGHT), 0, c.col.edge);
        c.block((1, 1, WIDTH - 2, HEIGHT - 2), 0, c.col.paper);
        c.header(model);
        if model.page == Page::Calendar {
            c.calendar(model)
        } else {
            c.notes(model, focus)
        }
        c.cards(model);
        c.status(model);
    }
    resources.logo(dc, model.today.day());
    BitBlt(target, 0, 0, w, h, dc, 0, 0, SRCCOPY);
    SelectObject(dc, old);
    DeleteObject(bmp);
    DeleteDC(dc);
}
