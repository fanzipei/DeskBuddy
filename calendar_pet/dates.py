"""Ground relative weekdays in an explicit Monday-to-Sunday calendar week."""
from datetime import date, timedelta
import re

from deskbuddy.backend import native

WEEKDAY = re.compile(r'^(上上|下下|上|下|本|这)?(?:个)?(?:周|星期|礼拜)([一二三四五六日天1-7])$')
RELATIVE = re.compile(r'(?:上上|下下|上|下|本|这)(?:个)?(?:周|星期|礼拜)[一二三四五六日天1-7]|大后天|后天|明天|明日|今天|今日|昨天|昨日|前天')
ABSOLUTE = re.compile(r'(?:(\d{4})[年/.-])?(\d{1,2})[月/.-](\d{1,2})(?:日|号)?')


def relative_day(expression: str, anchor: date):
    if native:
        day = native.relative_day(expression, anchor.toordinal())
        return date.fromordinal(day) if day is not None else None
    expression = re.sub(r'\s+', '', expression)
    offset = {'今天': 0, '今日': 0, '明天': 1, '明日': 1, '后天': 2, '大后天': 3,
              '昨天': -1, '昨日': -1, '前天': -2}.get(expression)
    if offset is not None:
        return anchor + timedelta(days=offset)
    match = WEEKDAY.fullmatch(expression)
    if not match:
        return None
    prefix, weekday = match.groups()
    week = {'上上': -2, '上': -1, '本': 0, '这': 0, '下': 1, '下下': 2, None: 0}[prefix]
    index = '一二三四五六日'.find('日' if weekday == '天' else weekday)
    if weekday.isdigit():
        index = int(weekday) - 1
    return anchor - timedelta(days=anchor.weekday()) + timedelta(days=7 * week + index)


def week_context(anchor: date):
    if native:
        return native.week_context(anchor.toordinal())
    lines = []
    monday = anchor - timedelta(days=anchor.weekday())
    for name, offset in [('上周', -1), ('本周', 0), ('下周', 1), ('下下周', 2)]:
        lines.append(name + '：' + '；'.join(f'{name}{day}={(monday + timedelta(days=7 * offset + i)).isoformat()}'
                                               for i, day in enumerate('一二三四五六日')))
    return '\n'.join(lines)


def sent_day(label: str, today: date):
    """Resolve only copied message labels; a clock alone cannot be a date."""
    if native and not any(c.isdecimal() and not c.isascii() for c in label):
        day = native.sent_day(label, today.toordinal())
        return date.fromordinal(day) if day is not None else None
    match = ABSOLUTE.search(label)
    if match:
        year, month, day = match.groups()
        try:
            result = date(int(year or today.year), int(month), int(day))
            if not year and result > today:
                result = result.replace(year=result.year - 1)
            return result
        except ValueError:
            return None
    for word in ('今天', '昨天', '前天'):
        if word in label:
            return relative_day(word, today)
    match = re.search(r'(?:星期|周)([一二三四五六日天])', label)
    if match:
        index = '一二三四五六日'.index('日' if match[1] == '天' else match[1])
        return today - timedelta(days=(today.weekday() - index) % 7)
    return None


def normalize_dates(text: str, anchor: date | None):
    if native and not any(c.isdecimal() and not c.isascii() for c in text):
        return native.normalize_dates(text, anchor.toordinal() if anchor else None)
    matches = list(RELATIVE.finditer(text))
    if not matches:
        return text
    if anchor is None:
        raise ValueError('这条消息是哪天发送的？请补充日期，或说明以今天为准。')
    # Check an absolute date written immediately beside a weekday expression.
    for match in matches:
        target = relative_day(match[0], anchor)
        if '周' in match[0] or '星期' in match[0] or '礼拜' in match[0]:
            for absolute in ABSOLUTE.finditer(text):
                between = text[min(absolute.end(), match.end()):max(absolute.start(), match.start())]
                if len(between) > 8 or re.search(r'[。；;\n]', between):
                    continue
                year, month, day = absolute.groups()
                if (int(month), int(day)) != (target.month, target.day) or year and int(year) != target.year:
                    raise ValueError(f'消息里的“{absolute[0]}”与“{match[0]}”不一致。请说明应采用哪一天。')
    return RELATIVE.sub(lambda m: relative_day(m[0], anchor).strftime('%Y年%m月%d日'), text)
