"""Resolve a narrow, explicit date/type/title selector against stored records."""
from datetime import date
import re

from .core import occurrences
from .dates import ABSOLUTE

FLIGHT_CODE = re.compile(r'(?<![A-Z0-9])(?:[A-Z]{2}|[A-Z][0-9]|[0-9][A-Z])\s*\d{3,4}(?!\d)', re.I)
FLIGHT_WORDS = re.compile(r'航班|飞机|机票|航段')
CLOCK = re.compile(r'(?:(上午|下午|晚上|早上|中午|凌晨)\s*)?(\d{1,2})(?:[:：](\d{2})|点(?:(\d{1,2})分?)?)')


def select_targets(selector, events, anchor):
    """None means the selector needs language understanding; [] means understood
    but no match. Never infer a category from an unrelated sole event."""
    text = selector.strip()
    supplied = list(ABSOLUTE.finditer(text))
    if len(supplied) > 1:
        return None
    day = supplied[0].groups() if supplied else None
    if day:
        year, month, day_number = day
        try:
            date(int(year or anchor.year), int(month), int(day_number))
        except ValueError:
            return None
        text = ABSOLUTE.sub('', text)
    clock = list(CLOCK.finditer(text))
    if len(clock) > 1:
        return None
    at = None
    if clock:
        period, hour, minute, minute_word = clock[0].groups()
        hour, minute = int(hour), int(minute or minute_word or 0)
        if period in ('下午', '晚上', '中午') and 1 <= hour < 12:
            hour += 12
        elif period == '凌晨' and hour == 12:
            hour = 0
        if hour > 23 or minute > 59:
            return None
        at = hour, minute
        text = CLOCK.sub('', text)
    # Prefer the longest matching full title, so a generic shorter name cannot
    # consume part of another event's actual name.
    titles = sorted({e.title for e in events if e.title and e.title in text and
                     e.title not in ('航班', '飞机', '机票', '航段', '日程', '提醒', '事件', '安排')}, key=len, reverse=True)
    title = titles[0] if titles else None
    codes = {re.sub(r'\s+', '', code).upper() for code in FLIGHT_CODE.findall(text)}
    flight = not title and bool(FLIGHT_WORDS.search(text))
    if title:
        text = text.replace(title, '')
    text = FLIGHT_CODE.sub('', text)
    text = FLIGHT_WORDS.sub('', text)
    text = re.sub(r'原定|原来|当天|这条|那条|这个|那个|这一|那一|这班|那班|日程|事件|安排|提醒|的|在|于|条|班', '', text)
    text = re.sub(r'[\s「」“”"\'《》【】]', '', text)
    if text or not (day or at or codes or flight or title):
        return None

    candidates = []
    for event in events:
        if title and event.title != title:
            continue
        event_codes = {re.sub(r'\s+', '', code).upper() for code in FLIGHT_CODE.findall(event.title)}
        if codes and not codes <= event_codes:
            continue
        if flight:
            if re.search(r'会议|讨论|沟通|培训|讲座|报告|会$', event.title):
                continue
            if not (event_codes or re.search(r'航班|机票|乘机|搭乘飞机|航段', event.title)):
                continue
        if at and (not event.has_time or (event.dt.hour, event.dt.minute) != at):
            continue
        if day:
            year, month, day_number = day
            if event.recurrence == 'none':
                if (year and event.dt.year != int(year) or event.dt.month != int(month) or event.dt.day != int(day_number)):
                    continue
            else:
                target = date(int(year or anchor.year), int(month), int(day_number))
                if not occurrences(event, target, target):
                    continue
        candidates.append(event)
    return candidates


def target_question(candidates):
    if not candidates:
        return '没有找到符合该日期和描述的日程，请检查日期或补充名称。'
    labels = [f'{e.dt:%Y年%m月%d日}' + (f' {e.dt:%H:%M}' if e.has_time else ' 全天') + f' {e.title}' for e in candidates[:8]]
    return '找到多项符合的日程，请补充航班号、时间或名称：\n' + '\n'.join(labels)
