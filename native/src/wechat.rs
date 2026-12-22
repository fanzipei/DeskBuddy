//! Offline intent and paged WeChat news replies. Only the last page carries a receipt.
use pyo3::prelude::*;
use regex::Regex;
use std::sync::LazyLock;
static RULES: LazyLock<[Regex; 6]> = LazyLock::new(|| {
    [
    r"新闻|简讯|资讯|(?:未读|已读|推送)的?(?:信息|消息)",
    r"便签[：:]|提醒|闹钟|记下|记住|记一下|记一笔|帮我记|记录|写下|存下|存一下|保存|安排|预约|会议|日历",
    r"发给|发我|给我|推送|未读|看看|看一看|看下|看一下|阅读|列出|查看|最近|最新",
    r"([0-9]{1,3})\s*(?:条|篇|则)",
    r"(?:包括|含|所有|全部).*已读|(?:全部|所有)的?新闻|已读的?新闻",
    r"只.*标题|仅.*标题",
].map(|s|Regex::new(s).unwrap())
});
#[pyfunction]
pub fn news_request(text: &str) -> Option<(bool, u32, bool)> {
    let text = text.trim();
    let [topic, exclude, action, number, all, titles] = &*RULES;
    if !topic.is_match(text) || exclude.is_match(text) || !action.is_match(text) {
        return None;
    }
    let limit = number
        .captures(text)
        .and_then(|p| p[1].parse::<u32>().ok())
        .unwrap_or(50)
        .clamp(1, 50);
    Some((
        text.contains("未读") || !all.is_match(text),
        limit,
        titles.is_match(text),
    ))
}
type Brief = (String, String, String, String);
#[pyfunction]
pub fn news_pages(items: Vec<Brief>, remaining: usize) -> Vec<(String, Option<usize>)> {
    if items.is_empty() {
        return vec![(
            "当前没有未读新闻。队列会在下一轮采集后继续更新；已读新闻可用“看看全部新闻”查看。"
                .into(),
            None,
        )];
    }
    let total = items.len();
    let mut pages = vec![];
    for (i, (title, source, body, url)) in items.into_iter().enumerate() {
        let mut message = format!("【新闻 {}/{total}】{title}\n来源：{source}", i + 1);
        if !body.trim().is_empty() {
            message.push_str("\n\n");
            message.push_str(body.trim())
        }
        if !url.is_empty() {
            message.push_str("\n\n原文：");
            message.push_str(&url)
        }
        if i + 1 == total && remaining != 0 {
            message.push_str(&format!(
                "\n\n另有 {remaining} 条未读，可再说“未读新闻发给我”。"
            ))
        }
        let count = message.chars().count().div_ceil(1600);
        let mut chars = message.chars();
        for n in 1..=count {
            let mut page = if n == 1 {
                String::new()
            } else {
                format!("【本条续 {n}/{count}】\n")
            };
            page.extend(chars.by_ref().take(1600));
            pages.push((page, (n == count).then_some(i)));
        }
    }
    pages
}
#[test]
fn distinguish_notes() {
    assert_eq!(news_request("帮我记下最新新闻"), None);
    assert_eq!(
        news_request("看看全部新闻，只发我3条标题"),
        Some((false, 3, true))
    );
    let parts = news_pages(
        vec![("甲".into(), "乙".into(), "中".repeat(1700), String::new())],
        0,
    );
    assert_eq!(parts[0].1, None);
    assert_eq!(parts[1].1, Some(0));
}
