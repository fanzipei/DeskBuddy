//! State and hit testing for the two pages of DeskBuddy's hover window.
//! No HWNDs, database handles or callbacks into the interpreter live here.
use chrono::{Datelike, Duration, NaiveDate};
use std::collections::HashSet;

pub const WIDTH: i32 = 406;
pub const HEIGHT: i32 = 596;
pub const BOTTOM: i32 = 546;
pub const GRID: i32 = 174;
pub const CELL: i32 = 32;
pub const X: i32 = 21;
pub const W: i32 = 364;
pub type Event = (&'static str, Vec<String>);
pub type Note = (String, String);
pub type Appointment = (String, String, String, String, String);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Hit {
    None,
    Battery,
    Settings,
    Calendar,
    Notes,
    Back,
    Next,
    Year,
    Month,
    Today,
    Day(NaiveDate),
    Add,
    Save,
    Cancel,
    Remove,
    Row(usize),
    Scroll,
}
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Page {
    Calendar,
    Notes,
}
#[derive(Clone, Copy)]
pub enum Drag {
    Note {
        index: usize,
        start: i32,
        slot: Option<usize>,
    },
    Thumb {
        offset: i32,
    },
}

#[derive(Default)]
pub struct List {
    pub rows: Vec<(i32, i32)>,
    pub scroll: i32,
    pub maximum: i32,
    pub selected: Option<usize>,
}
impl List {
    pub fn offset(&mut self, amount: i32) {
        self.scroll = (self.scroll + amount).clamp(0, self.maximum);
    }
    pub fn thumb(&self, top: i32) -> (i32, i32) {
        let h = BOTTOM - top;
        let size = (h * h / (h + self.maximum)).max(24);
        (top + self.scroll * (h - size) / self.maximum.max(1), size)
    }
    fn at(&self, y: i32) -> Hit {
        self.rows
            .iter()
            .position(|&(a, b)| (a..b).contains(&(y + self.scroll)))
            .map_or(Hit::None, Hit::Row)
    }
    pub fn slot(&self, y: i32) -> usize {
        self.rows
            .iter()
            .take_while(|&&(a, b)| y + self.scroll >= (a + b) / 2)
            .count()
    }
}

#[derive(Default, Clone, PartialEq)]
pub struct Device {
    pub connected: bool,
    pub millivolts: i32,
    pub percent: Option<i32>,
}
#[derive(Clone, PartialEq)]
pub enum Pending {
    Save,
    Delete(String),
}

pub struct Model {
    pub today: NaiveDate,
    pub date: NaiveDate,
    pub marked: HashSet<i32>,
    pub page: Page,
    pub appointments: Vec<Appointment>,
    pub notes: Vec<Note>,
    pub agenda: List,
    pub cards: List,
    pub hover: Hit,
    pub drag: Option<Drag>,
    pub editing: Option<String>,
    pub text: String,
    draft: String,
    pub pending: Option<Pending>,
    pub result: String,
    pub unread: usize,
    pub queued: usize,
    pub calendar_link: Device,
    pub touch_link: Device,
    pub dark: bool,
    pub events: Vec<Event>,
}
impl Model {
    pub fn new(today: NaiveDate) -> Self {
        Self {
            today,
            date: today,
            marked: HashSet::new(),
            page: Page::Calendar,
            appointments: vec![],
            notes: vec![],
            agenda: List::default(),
            cards: List::default(),
            hover: Hit::None,
            drag: None,
            editing: None,
            text: String::new(),
            draft: String::new(),
            pending: None,
            result: String::new(),
            unread: 0,
            queued: 0,
            calendar_link: Device::default(),
            touch_link: Device::default(),
            dark: false,
            events: vec![],
        }
    }
    pub fn top(&self) -> i32 {
        if self.page == Page::Notes {
            300
        } else {
            419
        }
    }
    pub fn list(&self) -> &List {
        if self.page == Page::Notes {
            &self.cards
        } else {
            &self.agenda
        }
    }
    pub fn list_mut(&mut self) -> &mut List {
        if self.page == Page::Notes {
            &mut self.cards
        } else {
            &mut self.agenda
        }
    }
    pub fn start(&self) -> NaiveDate {
        let first = self.date.with_day(1).unwrap();
        first - Duration::days(first.weekday().num_days_from_monday() as i64)
    }
    pub fn choose(&mut self, day: NaiveDate) {
        if day == self.date || !(1..=9999).contains(&day.year()) {
            return;
        }
        if self.date.year() != day.year() || self.date.month() != day.month() {
            self.marked.clear()
        }
        self.date = day;
        self.agenda = List::default();
        self.appointments.clear();
        self.events.push(("date", vec![]));
    }
    pub fn month(&mut self, year: i32, month: u32) {
        for d in (1..=self.date.day()).rev() {
            if let Some(next) = NaiveDate::from_ymd_opt(year, month, d) {
                self.choose(next);
                return;
            }
        }
    }
    pub fn step(&mut self, n: i32) {
        let month = self.date.year() * 12 + self.date.month0() as i32 + n;
        self.month(month.div_euclid(12), month.rem_euclid(12) as u32 + 1);
    }
    pub fn switch(&mut self, page: Page) {
        if self.page != page {
            self.hover = Hit::None;
            self.drag = None;
            self.page = page;
            if page == Page::Notes {
                self.events.push(("snapshot", vec![]))
            }
        }
    }
    pub fn hit(&self, x: i32, y: i32) -> Hit {
        if !(X..X + W).contains(&x) {
            return Hit::None;
        }
        if (558..590).contains(&y) && x >= 204 {
            return Hit::Battery;
        }
        if (11..50).contains(&y) && x >= 316 {
            return Hit::Settings;
        }
        if (59..95).contains(&y) {
            return if x < 203 { Hit::Calendar } else { Hit::Notes };
        }
        if (self.top()..BOTTOM).contains(&y) {
            if self.list().maximum > 0 && x >= 375 {
                return Hit::Scroll;
            }
            return self.list().at(y);
        }
        if self.page == Page::Notes {
            if self.pending.is_none() && (232..268).contains(&y) {
                if x >= 276 && !self.text.trim().is_empty() {
                    return Hit::Save;
                }
                if self.editing.is_some() {
                    if x < 114 {
                        return Hit::Remove;
                    }
                    if (200..268).contains(&x) {
                        return Hit::Cancel;
                    }
                }
            }
        } else {
            if (103..141).contains(&y) {
                return match x {
                    ..=57 => Hit::Back,
                    64..=141 => Hit::Year,
                    142..=210 => Hit::Month,
                    260..=340 => Hit::Today,
                    348.. => Hit::Next,
                    _ => Hit::None,
                };
            }
            if (GRID..GRID + 6 * CELL).contains(&y) {
                let day =
                    self.start() + Duration::days((((y - GRID) / CELL) * 7 + (x - X) / 52) as i64);
                if (1..=9999).contains(&day.year()) {
                    return Hit::Day(day);
                }
            }
            if (374..411).contains(&y) && x >= 281 {
                return Hit::Add;
            }
        }
        Hit::None
    }
    pub fn activate(&mut self, hit: Hit) {
        match hit {
            Hit::Settings => self.events.push(("settings", vec![])),
            Hit::Add => self.events.push(("add", vec![self.date.to_string()])),
            Hit::Calendar => self.switch(Page::Calendar),
            Hit::Notes => self.switch(Page::Notes),
            Hit::Today => self.choose(self.today),
            Hit::Day(day) => self.choose(day),
            Hit::Back => self.step(-1),
            Hit::Next => self.step(1),
            Hit::Cancel if self.pending.is_none() => self.finish(),
            Hit::Remove if self.pending.is_none() => {
                if let Some(id) = &self.editing {
                    self.events.push(("remove", vec![id.clone()]))
                }
            }
            Hit::Save if self.pending.is_none() && !self.text.trim().is_empty() => {
                self.pending = Some(Pending::Save);
                self.events.push((
                    "save",
                    vec![self.editing.clone().unwrap_or_default(), self.text.clone()],
                ));
            }
            Hit::Row(i) => self.list_mut().selected = Some(i),
            _ => {}
        }
    }
    pub fn row_action(&mut self, index: usize, delete: bool) {
        if self.page == Page::Calendar {
            if let Some(item) = self.appointments.get(index) {
                self.events.push((
                    if delete { "delete_event" } else { "edit_event" },
                    vec![item.0.clone()],
                ));
            }
        } else if self.pending.is_none() {
            let Some((key, text)) = self.notes.get(index) else {
                return;
            };
            if delete {
                self.events.push(("remove", vec![key.clone()]))
            } else if let Some(current) = &self.editing {
                if current != key {
                    self.result = "请先保存或取消当前编辑。".into()
                }
            } else {
                self.editing = Some(key.clone());
                self.draft = std::mem::replace(&mut self.text, text.clone());
                self.result.clear();
            }
        }
    }
    pub fn begin_delete(&mut self, id: String) {
        if self.pending.is_none() && self.notes.iter().any(|n| n.0 == id) {
            self.pending = Some(Pending::Delete(id.clone()));
            self.events.push(("delete_note", vec![id]));
        }
    }
    fn finish(&mut self) {
        self.editing = None;
        self.text = std::mem::take(&mut self.draft);
        self.result.clear();
    }
    pub fn complete(&mut self, error: String) {
        let Some(op) = self.pending.take() else {
            return;
        };
        if !error.is_empty() {
            self.result = error;
            return;
        }
        let saved = op == Pending::Save;
        if saved || matches!(op,Pending::Delete(ref id) if self.editing.as_ref()==Some(id)) {
            self.finish()
        }
        self.result = if saved { "已保存" } else { "已删除" }.into();
    }
    pub fn reorder(&mut self, index: usize, slot: usize) {
        let dest = slot.saturating_sub(usize::from(slot > index));
        if self.pending.is_some()
            || index >= self.notes.len()
            || dest >= self.notes.len()
            || dest == index
        {
            return;
        }
        let item = self.notes.remove(index);
        self.notes.insert(dest, item);
        self.cards.selected = Some(dest);
        self.events
            .push(("order", self.notes.iter().map(|v| v.0.clone()).collect()));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn model() -> Model {
        Model::new(NaiveDate::from_ymd_opt(2024, 1, 31).unwrap())
    }
    #[test]
    fn monday_grid_and_clamping() {
        let mut m = model();
        assert_eq!(m.start().to_string(), "2024-01-01");
        m.step(1);
        assert_eq!(m.date.to_string(), "2024-02-29");
        m.month(2025, 2);
        assert_eq!(m.date.to_string(), "2025-02-28");
        let h = m.hit(X, GRID);
        m.activate(h);
        assert_eq!(m.date.to_string(), "2025-01-27");
        m.activate(Hit::Today);
        assert_eq!(m.date, m.today);
        m.step(-1);
        assert_eq!(m.date.to_string(), "2023-12-31");
    }
    #[test]
    fn save_and_delete_protect_draft() {
        let mut m = model();
        m.switch(Page::Notes);
        m.text = "draft".into();
        m.notes = vec![("a".into(), "A".into()), ("b".into(), "B".into())];
        m.row_action(0, false);
        m.text = "new".into();
        m.activate(Hit::Save);
        m.activate(Hit::Cancel);
        m.activate(Hit::Save);
        assert_eq!(m.events.iter().filter(|e| e.0 == "save").count(), 1);
        m.complete("error".into());
        assert_eq!(m.text, "new");
        m.begin_delete("b".into());
        m.complete(String::new());
        assert_eq!(m.text, "new");
        m.begin_delete("a".into());
        m.complete(String::new());
        assert_eq!(m.text, "draft");
    }
    #[test]
    fn reorder_preserves_identity() {
        let mut m = model();
        m.notes = ["a", "b", "c"].map(|s| (s.into(), s.into())).to_vec();
        m.reorder(0, 3);
        assert_eq!(m.notes[2].0, "a");
        m.reorder(2, 0);
        assert_eq!(m.notes[0].0, "a");
        m.reorder(1, 2);
        assert_eq!(m.events.len(), 2);
    }
}
