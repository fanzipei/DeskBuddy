"""Deterministic relative rescheduling after the model identifies the target."""
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal
import re

from .core import Clarification, validate_event
from .dates import ABSOLUTE
from .targeting import select_targets, target_question

NUMBER = r'[0-9零〇一二两三四五六七八九十百半点.]+'
SHIFT = re.compile(r'(提前|往前|前移|延后|推迟|顺延|往后|后移)\s*((?:' + NUMBER + r'\s*(?:个)?(?:小时|钟头|分钟|星期|周|天|日)\s*半?\s*)+)')
PART = re.compile('(' + NUMBER + r')\s*(?:个)?(小时|钟头|分钟|星期|周|天|日)\s*(半?)')


def number(value):
    if value == '半':
        return Decimal('0.5')
    if re.fullmatch(r'\d+(?:\.\d+)?', value):
        return Decimal(value)
    digits = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
    if '点' in value:
        a, b = value.split('点', 1)
        return number(a) + Decimal('0.' + ''.join(str(digits[char]) for char in b))
    result, current = 0, 0
    for char in value:
        if char in digits:
            current = digits[char]
        elif char in ('十', '百'):
            result += (current or 1) * (10 if char == '十' else 100); current = 0
        else:
            raise Clarification('请给出明确的移动数量，例如提前2天或延后3小时。')
    return Decimal(result + current)


def shift_minutes(quote):
    match = SHIFT.fullmatch(quote.strip())
    if not match:
        raise Clarification('请说明提前或延后多少天、小时或分钟。')
    minutes = Decimal(0)
    for amount, unit, half in PART.findall(match[2]):
        scale = {'天': 1440, '日': 1440, '小时': 60, '钟头': 60, '分钟': 1, '周': 10080, '星期': 10080}[unit]
        minutes += (number(amount) + (Decimal('0.5') if half else 0)) * scale
    if not minutes or minutes != int(minutes) or minutes > 10 * 366 * 1440:
        raise Clarification('请给出以整分钟计的有效移动量。')
    return int(minutes) * (-1 if match[1] in ('提前', '往前', '前移') else 1)


def promote_relative_updates(plan, source_text):
    """If the model used update for an unambiguous relative instruction, keep
    the same exact arithmetic path rather than trusting a generated new date."""
    if plan.get('status') != 'ready':
        return plan
    if len(plan['actions']) != 1 or re.search(r'备注|地点|标题|名称|改名|提醒|参与人', source_text):
        return plan
    quotes = []
    for match in SHIFT.finditer(source_text):
        before, after = source_text[max(0, match.start() - 8):match.start()], source_text[match.end():]
        if '提醒' in before or re.match(r'\s*提醒', after):
            continue
        quotes.append(match[0].strip())
    if len(quotes) == 1 and not re.search(r'比.+(?:提前|延后)|相对于', source_text):
        for action in plan['actions']:
            if action.get('kind') == 'update':
                action.update(kind='shift', offset_text=quotes[0], event=None)
    return plan


def direct_change(source_text, events, anchor):
    """Only simple, fully consumed imperative selectors bypass generated IDs.
    Narrative, conditions, multiple operations and field edits stay with the LLM."""
    text = source_text.strip()
    text = re.sub(r'^(?:麻烦帮我|请帮我|请您|麻烦|帮我|请)\s*', '', text)
    text = re.sub(r'[。！!\s]+$', '', text)
    text = re.sub(r'[，,]\s*(?:其他信息保持原样|其他保持不变|其他不变|其余不变)$', '', text)
    if re.search(r'如果|假如|要是|可能|也许|据说|他说|她说|备注|地点|标题|名称|改名|提醒|参与人|[\n；;，,？?]', text):
        return None
    delete = re.fullmatch(r'(?:删除|取消|去掉)\s*(.+?)(?:吧)?', text)
    absolute = re.fullmatch(r'(?:把|将)?\s*(.+?)(?:改到|改为|移到|调整到)\s*(.+?)(?:吧)?', text)
    destination = ABSOLUTE.fullmatch(absolute[2]) if absolute else None
    quotes = list(SHIFT.finditer(text))
    if delete:
        kind, selector, quote = 'delete', delete[1], None
    elif destination:
        kind, selector, quote = 'update', absolute[1], None
    elif len(quotes) == 1 and re.fullmatch(r'\s*(?:吧|即可)?', text[quotes[0].end():]):
        kind, selector, quote = 'shift', re.sub(r'^(?:把|将)\s*', '', text[:quotes[0].start()]), quotes[0][0].strip()
    else:
        return None
    candidates = select_targets(selector, events, anchor)
    if candidates is None:
        return None
    if len(candidates) != 1:
        return {'status': 'clarify', 'message': target_question(candidates), 'actions': []}
    original = candidates[0]
    if original.recurrence != 'none':
        return {'status': 'clarify', 'message': '这是一项重复日程。需要修改或删除整个系列吗？也可以在日历中双击它，打开系列编辑表单。', 'actions': []}
    plan = {'status': 'ready', 'message': '', 'actions': [{'kind': kind, 'event_id': original.id,
        'event': None, 'offset_text': quote, 'source_ref': 0}]}
    if destination:
        year, month, day = destination.groups()
        try:
            # A yearless replacement stays near the stored event, rather than
            # guessing from today's year (important for future travel records).
            if year:
                target_day = date(int(year), int(month), int(day))
            else:
                options = []
                for candidate_year in (original.dt.year - 1, original.dt.year, original.dt.year + 1):
                    try: options.append(date(candidate_year, int(month), int(day)))
                    except ValueError: pass
                if not options: raise ValueError()
                distances = sorted(options, key=lambda day: abs((day - original.dt.date()).days))
                if len(distances) > 1 and abs((distances[0] - original.dt.date()).days) == abs((distances[1] - original.dt.date()).days):
                    return {'status': 'clarify', 'message': '目标日期是哪一年？请补充年份。', 'actions': []}
                target_day = distances[0]
            delta = target_day - original.dt.date()
            raw = asdict(original); raw['start'] = (original.dt + delta).isoformat()
            if original.end: raw['end'] = (datetime.fromisoformat(original.end) + delta).isoformat()
            plan['actions'][0]['event'] = asdict(validate_event(raw, original.id))
        except (ValueError, OverflowError):
            return {'status': 'clarify', 'message': '目标日期无效，请检查年月日。', 'actions': []}
    # The selector has already been uniquely checked, including time/flight code.
    plan = resolve_changes(plan, [original], source_text)
    if plan['status'] == 'ready':
        action = plan['actions'][0]
        action['_expected_event'] = asdict(original)
        if kind == 'delete':
            plan['message'] = '已删除：' + original.title
        else:
            changed = validate_event(action['event'], original.id)
            clock = changed.dt.strftime('%H:%M') if changed.has_time else '全天'
            movement = quote or '改期'
            plan['message'] = f'已将「{original.title}」{movement}，调整为 {changed.dt:%Y年%m月%d日} {clock}。'
    return plan


def resolve_changes(plan, events, source_text):
    if plan['status'] != 'ready':
        return plan
    existing = {event.id: event for event in events}
    try:
        for action in plan['actions']:
            if action['kind'] not in ('update', 'delete', 'shift'):
                continue
            target = existing.get(action.get('event_id'))
            if not target:
                raise Clarification('要修改或删除哪一项日程？请补充名称和日期。')
            duplicates = [event for event in events if event.title == target.title]
            if len(duplicates) > 1 and target.title in source_text:
                supplied = [match.groups() for match in ABSOLUTE.finditer(source_text)]
                labels = [event for event in duplicates if any(
                    (not year or int(year) == event.dt.year) and int(month) == event.dt.month and int(day) == event.dt.day
                    for year, month, day in supplied)]
                if len(labels) != 1 or labels[0].id != target.id:
                    raise Clarification('有多项同名日程，请补充要操作的日期：' + '、'.join(event.start[:10] for event in duplicates[:8]))
            if action['kind'] != 'shift':
                continue
            quote = action.get('offset_text') or ''
            if re.sub(r'\s+', '', quote) not in re.sub(r'\s+', '', source_text):
                raise Clarification('移动量需要来自你的原话，请说明提前或延后多少。')
            minutes = shift_minutes(quote)
            if not target.has_time and minutes % 1440:
                raise Clarification('这项是全天事项。请给出目标日期，或指定调整后的具体开始时间。')
            delta = timedelta(minutes=minutes)
            raw = asdict(target)
            raw['start'] = (target.dt + delta).isoformat()
            if target.end:
                raw['end'] = (datetime.fromisoformat(target.end) + delta).isoformat()
            changed = validate_event(raw, target.id)
            action.update(kind='update', event=asdict(changed))
        return plan
    except (Clarification, ValueError, OverflowError) as error:
        return {'status': 'clarify', 'message': str(error), 'actions': []}
