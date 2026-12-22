//! Settings page geometry in logical pixels. Shared by rendering, keyboard
//! traversal and native child placement, including the scrolled area.

pub const LEFT: i32 = 184;
pub const FOOT: i32 = 76;
pub const NAV: [(&str, &str); 6] = [
    ("overview", "概览"),
    ("general", "桌面与快捷键"),
    ("screen", "设备与显示"),
    ("api", "模型"),
    ("news", "新闻"),
    ("wechat", "微信"),
];
pub const ROUTES: [(&str, &str, &str); 6] = [
    ("model_route_calendar", "日程理解", "out_calendar"),
    ("model_route_screenshot", "截图识别", "out_screenshot"),
    (
        "model_route_recommendation",
        "新闻推荐",
        "out_recommendation",
    ),
    ("model_route_translation", "标题翻译", "out_translation"),
    ("model_route_brief", "正文简讯", "out_brief"),
    ("model_route_learning", "偏好学习", "out_learning"),
];
pub const BTN: &str = "button";
pub const EDIT: &str = "edit";
pub const CHECK: &str = "check";
pub const COMBO: &str = "combo";
pub const PASS: &str = "password";
pub type Area = (i32, i32, i32, i32);
type Key = &'static str;
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Page {
    Overview,
    General,
    Calendar,
    Touch,
    Profiles,
    Routes,
    News,
    Wechat,
}
impl Page {
    pub fn from(key: &str) -> Option<Self> {
        Some(match key {
            "overview" => Self::Overview,
            "general" => Self::General,
            "screen" => Self::Calendar,
            "touch" => Self::Touch,
            "api" => Self::Profiles,
            "routes" => Self::Routes,
            "news" => Self::News,
            "wechat" => Self::Wechat,
            _ => return None,
        })
    }
    pub fn nav(self) -> usize {
        match self {
            Self::Overview => 0,
            Self::General => 1,
            Self::Calendar | Self::Touch => 2,
            Self::Profiles | Self::Routes => 3,
            Self::News => 4,
            Self::Wechat => 5,
        }
    }
}
#[derive(Clone, Copy)]
pub struct Control {
    pub key: Key,
    pub kind: Key,
    pub title: Key,
    pub area: Area,
}
pub enum Item {
    Heading(Key),
    Text(Key),
    Hint(Key),
    Info(Key),
    Report(Key),
    Card(Key, Key),
    Section(Key),
    Preview,
    Qr,
}
#[derive(Default)]
pub struct Layout {
    pub controls: Vec<Control>,
    pub items: Vec<(Item, Area)>,
    pub height: i32,
}
impl Layout {
    fn field(&mut self, key: Key, title: Key, kind: Key, area: Area) {
        self.controls.push(Control {
            key,
            kind,
            title,
            area,
        });
    }
    fn button(&mut self, key: Key, title: Key, x: i32, y: i32, w: i32) {
        self.field(key, title, BTN, (x, y, w, 36));
    }
    fn section(&mut self, title: Key, w: i32) {
        self.items
            .push((Item::Section(title), (30, self.height, w - 60, 34)));
        self.height += 42;
    }
    fn row(&mut self, key: Key, title: Key, kind: Key, w: i32) {
        let y = self.height;
        self.items.push((Item::Text(title), (30, y, 155, 36)));
        self.field(key, title, kind, (190, y, w - 220, 36));
        self.height += 49;
    }
    fn check(&mut self, key: Key, title: Key, w: i32) {
        self.field(key, title, CHECK, (30, self.height, w - 60, 34));
        self.height += 45;
    }
    fn hint(&mut self, text: Key, w: i32) {
        self.items
            .push((Item::Hint(text), (30, self.height, w - 60, 24)));
        self.height += 34;
    }
    fn info(&mut self, key: Key, w: i32, h: i32) {
        self.items
            .push((Item::Info(key), (30, self.height, w - 60, h)));
        self.height += h + 10;
    }
    pub fn shell(w: i32, h: i32) -> Self {
        let mut l = Self::default();
        for (index, (key, label)) in NAV.iter().enumerate() {
            l.field(key, label, BTN, (13, 91 + index as i32 * 48, LEFT - 26, 41));
        }
        l.button("save", "保存更改", w - 244, h - 55, 116);
        l.button("close", "关闭", w - 116, h - 55, 88);
        l
    }
    pub fn page(
        page: Page,
        w: i32,
        qr: bool,
        verify: bool,
        default_api: bool,
        notes: usize,
    ) -> Self {
        let mut l = Self {
            height: 91,
            ..Self::default()
        };
        l.items
            .push((Item::Heading(NAV[page.nav()].1), (30, 21, w - 264, 44)));
        match page {
            Page::Overview => {
                l.button("new_event", "＋ 记日程", w - 264, 26, 111);
                l.button("new_note", "＋ 写便签", w - 140, 26, 110);
                let card = (w - 84) / 3;
                for (i, (name, key)) in [
                    ("日历屏", "calendar_link"),
                    ("触屏", "touch_link"),
                    ("便签待同步", "queued"),
                ]
                .iter()
                .enumerate()
                {
                    l.items.push((
                        Item::Card(name, key),
                        (30 + i as i32 * (card + 12), 87, card, 92),
                    ));
                }
                l.height = 202;
                l.section("新闻动态", w);
                l.info("news_status", w, 104);
                l.button("collect", "立即更新", 30, l.height, 110);
                l.button("recommend", "推荐设置", 152, l.height, 110);
                l.height += 63;
                l.section("最近便签", w);
                if notes == 0 {
                    l.hint("还没有便签，点「写便签」可以添加。", w)
                }
                for key in ["note_0", "note_1", "note_2"].into_iter().take(notes) {
                    l.button(key, "", 30, l.height, w - 60);
                    l.height += 46;
                }
            }
            Page::General => {
                l.section("桌面", w);
                l.check("calendar_autostart", "登录 Windows 后启动 DeskBuddy", w);
                l.row("calendar_theme", "外观主题", COMBO, w);
                l.row("calendar_user_name", "我的称呼", EDIT, w);
                l.height += 8;
                l.section("快捷键", w);
                l.info("shortcut", w, 26);
                l.row("capture_hotkey", "划选发送", EDIT, w);
                l.row("compose_hotkey", "写便签", EDIT, w);
                l.row("screenshot_hotkey", "截图识别", EDIT, w);
                l.check("screenshot_enabled", "启用截图识别", w);
                l.hint("启用前请在模型页验证截图接口的图片能力。", w);
                l.button("to_api", "查看模型设置", 30, l.height, 137);
                l.height += 42;
            }
            Page::Calendar | Page::Touch => {
                l.button("calendar_tab", "日历屏", w - 238, 25, 100);
                l.button("touch_tab", "触屏", w - 132, 25, 102);
                if page == Page::Calendar {
                    l.section("日历屏", w);
                    l.info("calendar_status", w, 42);
                    l.check("calendar_ble_enabled", "自动连接并同步日历屏", w);
                    l.row("calendar_rotation", "屏幕方向", COMBO, w);
                    l.height += 12;
                    l.button("forget", "重新搜索日历屏", 30, l.height, 150);
                    l.button("export", "导出日历 .ics", 192, l.height, 142);
                    l.height += 44;
                } else {
                    l.row("device_address", "蓝牙地址", EDIT, w);
                    l.hint(
                        "蓝牙地址留空时自动查找触屏。便签满额后替换最早未置顶的便签。",
                        w,
                    );
                    l.row("note_limit", "便签上限", EDIT, w);
                    l.row("screen_theme", "显示主题", COMBO, w);
                    l.row("screen_font_size", "字体大小（像素）", COMBO, w);
                    l.row("screen_line_spacing", "额外行距", EDIT, w);
                    l.check("screen_show_hints", "显示屏幕底部的操作提示", w);
                    l.items.push((Item::Preview, (30, l.height, w - 60, 148)));
                    l.height += 156;
                }
            }
            Page::Profiles | Page::Routes => {
                l.button("profiles", "接口配置", w - 248, 25, 106);
                l.button("routes", "用途分配", w - 136, 25, 106);
                if page == Page::Profiles {
                    let reserve = if default_api { 116 } else { 203 };
                    l.items.push((
                        Item::Text(if default_api {
                            "默认接口"
                        } else {
                            "当前接口"
                        }),
                        (30, 93, 115, 36),
                    ));
                    l.field(
                        "model_profile",
                        "接口",
                        COMBO,
                        (156, 93, w - 186 - reserve, 36),
                    );
                    l.button("api_add", "＋ 新增", w - 30 - reserve + 12, 93, 96);
                    if !default_api {
                        l.button("api_delete", "移除", w - 112, 93, 82);
                    }
                    l.height = 159;
                    for (key, title, kind) in [
                        ("model_name", "接口名称", EDIT),
                        ("model_base", "API 地址", EDIT),
                        ("model_key", "API 密钥", PASS),
                        ("model_id", "模型", COMBO),
                    ] {
                        let y = l.height;
                        l.items.push((Item::Text(title), (30, y, 118, 36)));
                        l.field(key, title, kind, (156, y, w - 186, 36));
                        l.height += 52;
                        if kind == PASS {
                            l.items.push((
                                Item::Info("key_status"),
                                (156, l.height - 10, w - 186, 23),
                            ));
                            l.height += 28;
                        }
                    }
                    l.height += 8;
                    l.button("refresh_models", "刷新模型列表", 156, l.height, 134);
                    l.button("verify_text", "验证文字", 302, l.height, 110);
                    l.button("verify_image", "验证图片", 424, l.height, 140);
                    l.height += 57;
                    l.items
                        .push((Item::Report("model_status"), (30, l.height, w - 60, 76)));
                    l.height += 86;
                } else {
                    l.hint(
                        "按用途选择已经配置好的接口。未单独指定的用途会跟随默认接口。",
                        w,
                    );
                    let width = (w - 194) / 2;
                    for (key, title, out) in ROUTES {
                        let y = l.height;
                        l.items.push((Item::Text(title), (30, y, 106, 36)));
                        l.field(key, title, COMBO, (144, y, width, 36));
                        l.items
                            .push((Item::Info(out), (160 + width, y + 4, width, 42)));
                        l.height += 60;
                    }
                }
            }
            Page::News => {
                l.info("news_status", w, 104);
                l.button("collect", "立即收集筛选", 30, l.height, 140);
                l.button("preferences", "查看和编辑偏好", 182, l.height, 156);
                l.height += 66;
                l.section("个性化推荐", w);
                l.check("news_personalized", "启用个性化 RSS 推荐", w);
                l.info("feed_hint", w, 25);
                l.row("news_limit", "新闻队列容量", EDIT, w);
                l.hint("满额先淘汰已读的旧新闻，置顶内容保留。", w);
                l.row("news_exploration_percent", "探索比例（%）", EDIT, w);
                l.hint("取值 10 到 60，预留给较少展示的话题。", w);
                l.row("news_learning_threshold", "偏好学习门槛", EDIT, w);
                l.hint(
                    "积累指定次数的主动反馈后学习。置顶和打开是正反馈，删除是负反馈。",
                    w,
                );
                l.section("新闻网络", w);
                l.row("news_proxy_mode", "新闻代理", COMBO, w);
                l.row("news_proxy_url", "代理地址", EDIT, w);
                l.hint("代理只用于新闻抓取，模型请求沿用系统网络设置。", w);
                l.section("兼容模式", w);
                l.hint("关闭个性化推荐后使用 Hacker News 和 GDELT。", w);
                l.row("gdelt_query", "GDELT 查询", EDIT, w);
                l.check("llm_enabled", "为 Hacker News 和 GDELT 生成中文简讯", w);
            }
            Page::Wechat => {
                l.section("ClawBot", w);
                l.hint(
                    "发送「帮我记下…」存便签、「查看日程」查日历、「未读新闻发给我」取新闻。",
                    w,
                );
                l.info("wechat_status", w, 46);
                if qr {
                    l.items.push((Item::Qr, (30, l.height, 216, 216)));
                    l.height += 230;
                }
                l.button("login", "微信扫码连接", 30, l.height, 158);
                l.button("pause", "暂停接收", 200, l.height, 122);
                l.button("unbind", "解除绑定", 334, l.height, 122);
                l.height += 52;
                if verify {
                    l.field("code", "验证码", EDIT, (30, l.height, 192, 36));
                    l.button("verify_code", "提交验证码", 234, l.height, 130);
                    l.height += 53;
                }
                l.button("rejected", "查看未导入便签", 30, l.height, 158);
                l.height += 44;
            }
        }
        l.height += 24;
        l
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn controls_fit_minimum_and_wide_windows() {
        for w in [592, 770, 1100] {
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
                let l = Layout::page(page, w, true, true, false, 3);
                for (i, c) in l.controls.iter().enumerate() {
                    let (x, y, width, height) = c.area;
                    assert!(
                        x >= 0 && width >= 80 && x + width <= w && y + height <= l.height,
                        "{}",
                        c.key
                    );
                    for other in &l.controls[..i] {
                        let (a, b, r, s) = other.area;
                        assert!(
                            x >= a + r || a >= x + width || y >= b + s || b >= y + height,
                            "{} {}",
                            c.key,
                            other.key
                        );
                    }
                }
            }
        }
    }
    #[test]
    fn default_profile_cannot_be_removed_and_code_is_conditional() {
        let keys = |page, default_api, verify| {
            Layout::page(page, 760, true, verify, default_api, 0)
                .controls
                .iter()
                .map(|c| c.key)
                .collect::<Vec<_>>()
        };
        assert!(!keys(Page::Profiles, true, false).contains(&"api_delete"));
        assert!(keys(Page::Profiles, false, false).contains(&"api_delete"));
        assert!(!keys(Page::Wechat, true, false).contains(&"code"));
        assert!(keys(Page::Wechat, true, true).contains(&"code"));
    }
}
