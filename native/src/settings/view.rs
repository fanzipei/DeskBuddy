use super::*;
const WRAP: u32 = DT_WORDBREAK | DT_EDITCONTROL | DT_NOPREFIX | DT_END_ELLIPSIS;
impl Ui {
    pub(super) unsafe fn paint(&self, hwnd: HWND, dc: HDC) {
        let saved = SaveDC(dc);
        let (w, h) = self.size(hwnd);
        let labels = self.labels.borrow();
        let label = |key: &str| labels.get(key).map(String::as_str).unwrap_or("");
        let mut gfx = self.gfx.borrow_mut();
        let p = Canvas::plain(dc, &gfx, self.dark);
        let c = &p.col;
        p.block((0, 0, w + 1, h + 1), 0, c.paper);
        if hwnd == self.hwnd {
            p.block((0, 0, LEFT - 1, h + 1), 0, c.soft);
            p.block((LEFT - 1, 0, 1, h), 0, c.edge);
            p.label("DeskBuddy", (61, 15, 122, 35), 3, c.ink);
            p.label("设置", (26, 54, 125, 22), 4, c.muted);
            p.label("设备状态", (24, h - 103, 146, 26), 2, c.ink);
            p.label(label("link_calendar"), (24, h - 73, 148, 24), 4, c.muted);
            p.label(label("link_touch"), (24, h - 46, 148, 24), 4, c.muted);
            p.block((LEFT, h - FOOT, w - LEFT, 1), 0, c.edge);
            let status = label("status");
            if status.is_empty() {
                p.label(
                    "Ctrl + S 保存更改     ·     Esc 关闭",
                    (LEFT + 30, h - 56, w - LEFT - 282, 36),
                    4,
                    c.muted,
                );
            } else {
                p.draw(
                    status,
                    (LEFT + 30, h - 55, w - LEFT - 286, 49),
                    4,
                    if status == "设置已保存" || status == "正在保存…" {
                        c.accent
                    } else {
                        c.danger
                    },
                    WRAP,
                );
            }
            let day = label("today").parse::<u32>().unwrap_or(1).clamp(1, 31);
            gfx.logo(dc, day);
        } else {
            let offset = self.offset.get();
            let layout = self.content();
            for (item, (x, y, width, height)) in layout.items {
                let y = y - offset;
                if y + height < 0 || y > h {
                    continue;
                }
                let area = (x, y, width, height);
                match item {
                    Item::Heading(s) => p.label(s, area, 5, c.ink),
                    Item::Section(s) => p.label(s, area, 3, c.ink),
                    Item::Text(s) => p.label(s, area, 1, c.ink),
                    Item::Hint(s) => p.label(s, area, 4, c.muted),
                    Item::Info(key) => {
                        p.draw(label(key), area, 4, c.muted, WRAP);
                    }
                    Item::Report(key) => {
                        p.block(area, 10, c.soft);
                        p.draw(
                            label(key),
                            (x + 15, y + 12, width - 30, height - 16),
                            4,
                            if label("model_level") == "warning" {
                                c.danger
                            } else {
                                c.accent
                            },
                            WRAP,
                        );
                    }
                    Item::Card(s, key) => {
                        p.block(area, 12, c.soft);
                        p.label(s, (x + 17, y + 11, width - 34, 26), 4, c.muted);
                        p.label(label(key), (x + 17, y + 40, width - 34, 36), 5, c.accent);
                    }
                    Item::Qr => {
                        let matrix = self.qr.borrow();
                        let n = (matrix.len() as f64).sqrt() as i32;
                        if n == 0 {
                            continue;
                        }
                        let scale = (self.px(width) / n).max(1);
                        let margin = (self.px(width) - n * scale).max(0) / 2;
                        let left = self.px(x) + margin;
                        let top = self.px(y) + margin;
                        p.block(area, 0, 0xffffff);
                        SetDCBrushColor(dc, 0);
                        for (i, m) in matrix.iter().enumerate() {
                            if *m == 0 {
                                continue;
                            }
                            let x = left + (i as i32 % n) * scale;
                            let y = top + (i as i32 / n) * scale;
                            FillRect(
                                dc,
                                &RECT {
                                    left: x,
                                    top: y,
                                    right: x + scale,
                                    bottom: y + scale,
                                },
                                GetStockObject(DC_BRUSH),
                            );
                        }
                    }
                    Item::Preview => {
                        let setting =
                            |key: &str| self.widget(key).map(|w| w.value()).unwrap_or_default();
                        let dark = setting("screen_theme") == "黑底白字";
                        let font = setting("screen_font_size")
                            .parse::<i32>()
                            .unwrap_or(24)
                            .clamp(12, 48);
                        let gap = setting("screen_line_spacing")
                            .parse::<i32>()
                            .unwrap_or(0)
                            .clamp(0, 16);
                        p.block(area, 10, if dark { 0x161b22 } else { 0xf0f4f1 });
                        p.label(
                            &format!("阅读预览     {font} px   ·   行距 {gap}"),
                            (x + 18, y + 11, width - 36, 26),
                            4,
                            if dark { 0xb3c7c0 } else { 0x546662 },
                        );
                        let font = CreateFontW(
                            -self.px((font * 2 / 3).max(14)),
                            0,
                            0,
                            0,
                            400,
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
                        let old = SelectObject(dc, font);
                        SetTextColor(dc, bgr(if dark { 0xe4e9f0 } else { 0x222831 }));
                        for (i, s) in ["把重要的事留在眼前。", "让桌面保持专注与从容。"]
                            .iter()
                            .enumerate()
                        {
                            let s = wide(s);
                            let mut line = RECT::default();
                            DrawTextW(dc, s.as_ptr(), -1, &mut line, DT_CALCRECT | DT_SINGLELINE);
                            TextOutW(
                                dc,
                                self.px(x + 18),
                                self.px(y + 45) + i as i32 * (line.bottom + self.px(gap / 2)),
                                s.as_ptr(),
                                s.len() as i32 - 1,
                            );
                        }
                        SelectObject(dc, old);
                        DeleteObject(font);
                    }
                }
            }
            for control in layout.controls {
                if !matches!(control.kind, EDIT | PASS) {
                    continue;
                }
                let (x, y, w, h) = control.area;
                let y = y - offset;
                let focus = self
                    .widget(control.key)
                    .is_some_and(|entry| entry.hwnd == GetFocus());
                p.block((x, y, w, h), 7, if focus { c.accent } else { c.edge });
                p.block((x + 1, y + 1, w - 2, h - 2), 6, c.field);
            }
        }
        RestoreDC(dc, saved);
    }
    pub(super) unsafe fn draw_check(&self, widget: &Widget, dc: HDC) {
        let saved = SaveDC(dc);
        let gfx = self.gfx.borrow();
        let p = Canvas::plain(dc, &gfx, self.dark);
        let c = &p.col;
        let (w, h) = self.size(widget.hwnd);
        let checked = widget.value() == "true";
        p.block((0, 0, w + 1, h + 1), 0, c.paper);
        p.block(
            (1, h / 2 - 9, 18, 18),
            4,
            if checked { c.action } else { c.muted },
        );
        if checked {
            p.center("✓", (1, h / 2 - 11, 18, 22), 2, 0xffffff)
        } else {
            p.block((2, h / 2 - 8, 16, 16), 3, c.paper)
        }
        p.label(&read(widget.hwnd), (29, 0, w - 32, h), 1, c.ink);
        if GetFocus() == widget.hwnd {
            let mut r = RECT::default();
            GetClientRect(widget.hwnd, &mut r);
            DrawFocusRect(dc, &r);
        }
        RestoreDC(dc, saved);
    }
    pub(super) unsafe fn draw_button(&self, item: &DRAWITEMSTRUCT) {
        let Some(widget) = self.widgets.get((item.CtlID as usize).wrapping_sub(ID)) else {
            return;
        };
        let key = widget.key;
        let dc = item.hDC;
        let saved = SaveDC(dc);
        let gfx = self.gfx.borrow();
        let p = Canvas::plain(dc, &gfx, self.dark);
        let c = &p.col;
        let (w, h) = (
            self.logical(item.rcItem.right),
            self.logical(item.rcItem.bottom),
        );
        let nav = NAV.iter().any(|(name, _)| *name == key);
        let page = self.page.get();
        let active = key == NAV[page.nav()].0
            || matches!(
                (page, key),
                (Page::Calendar, "calendar_tab")
                    | (Page::Touch, "touch_tab")
                    | (Page::Profiles, "profiles")
                    | (Page::Routes, "routes")
            );
        let primary = active || matches!(key, "save" | "new_event" | "login" | "verify_code");
        let (bg, ink) = if item.itemState & ODS_DISABLED != 0 {
            (c.soft, c.muted)
        } else if primary {
            (
                if item.itemState & ODS_SELECTED != 0 {
                    0x234337
                } else {
                    c.action
                },
                0xffffff,
            )
        } else {
            (
                if item.itemState & ODS_SELECTED != 0 {
                    c.edge
                } else {
                    c.soft
                },
                if matches!(key, "api_delete" | "unbind") {
                    c.danger
                } else if nav {
                    c.ink
                } else {
                    c.accent
                },
            )
        };
        p.block((0, 0, w + 1, h + 1), 0, if nav { c.soft } else { c.paper });
        p.block((0, 0, w, h), 8, bg);
        let title = read(widget.hwnd);
        if nav {
            p.label(&title, (17, 0, w - 24, h), if active { 2 } else { 1 }, ink)
        } else if key.starts_with("note_") {
            p.label(&title, (12, 0, w - 80, h), 4, ink);
            p.center("查看", (w - 65, 0, 60, h), 4, ink)
        } else {
            p.center(&title, (0, 0, w, h), 2, ink)
        }
        if item.itemState & ODS_FOCUS != 0 {
            let mut r = item.rcItem;
            InflateRect(&mut r, -4, -4);
            DrawFocusRect(dc, &r);
        }
        RestoreDC(dc, saved);
    }
}
