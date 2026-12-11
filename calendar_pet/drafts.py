"""Editable natural-language drafts, kept in the original composer."""
from datetime import datetime

from .core import validate_event


def format_draft(actions, events=()):
    existing = {event.id: event for event in events}
    paragraphs = []
    for index, action in enumerate(actions, 1):
        kind = action['kind']
        previous = existing.get(action.get('event_id'))
        if kind == 'delete':
            if previous is None:
                raise ValueError('要取消的日程已经变化，请重新描述。')
            paragraphs.append(f'{index}. 取消日程「{previous.title}」，原开始日期 {previous.start[:10]}。')
            continue
        event = validate_event(action['event'], action.get('event_id'))
        verb = '新增' if kind == 'create' else f'修改原日程「{previous.title if previous else event.title}」为'
        when = event.dt.strftime('%Y年%m月%d日')
        when += ' 全天' if event.all_day else event.dt.strftime(' %H:%M') if event.has_time else '（时间未定，只记日期）'
        text = f'{index}. {verb}「{event.title}」\n{when}'
        if event.end:
            text += '，结束 ' + datetime.fromisoformat(event.end).strftime('%Y年%m月%d日 %H:%M')
        if event.location:
            text += '\n地点：' + event.location
        if event.notes:
            text += '\n备注：' + event.notes
        if event.recurrence != 'none':
            text += '\n' + {'daily': '每天重复', 'weekly': '每周重复', 'monthly': '每月重复'}[event.recurrence]
            if event.repeat_until:
                text += '，截至 ' + event.repeat_until
        text += ('\n不提醒' if event.reminder_minutes < 0 else '\n当天首次连接日历屏时提醒'
                 if not event.has_time else f'\n提前 {event.reminder_minutes} 分钟提醒')
        paragraphs.append(text)
    return '\n\n'.join(paragraphs)
