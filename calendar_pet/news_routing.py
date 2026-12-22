"""Local news query intent; no model or network calls."""
import re
from deskbuddy.backend import native


def news_request(text):
    """Conservative local query intent; recording/reminding keeps its old route."""
    if native and not any(c.isdecimal() and not c.isascii() for c in text):
        result = native.news_request(text)
        if result is None:
            return None
        return dict(zip(("unread_only", "limit", "headlines_only"), result))
    text = text.strip()
    if not (re.search(r'新闻|简讯|资讯', text) or
            re.search(r'(?:未读|已读|推送)(?:的)?(?:信息|消息)', text)):
        return None
    if re.search(r'便签[：:]|提醒|闹钟|记下|记住|记一下|记一笔|帮我记|记录|写下|存下|存一下|保存|安排|预约|会议|日历', text):
        return None
    if not re.search(r'发给|发我|给我|推送|未读|看看|看一看|看下|看一下|阅读|列出|查看|最近|最新', text):
        return None
    count = re.search(r'(\d{1,3})\s*(?:条|篇|则)', text)
    return {'unread_only': '未读' in text or not bool(re.search(r'(?:包括|含|所有|全部).*已读|(?:全部|所有)(?:的)?新闻|已读(?:的)?新闻', text)),
            'limit': max(1, min(50, int(count[1]))) if count else 50,
            'headlines_only': bool(re.search(r'只.*标题|仅.*标题', text))}

