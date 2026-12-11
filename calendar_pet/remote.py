"""WeChat uses the same local parser and plain-text draft workflow as the PC."""
from dataclasses import asdict
from datetime import datetime, timedelta
import base64
import json
from pathlib import Path
import re
import tempfile

from .core import DATA, TZ, Store, now, validate_event, occurrences
from .dates import ABSOLUTE, normalize_dates
from .drafts import format_draft
from .inputs import read_attachment, MAX_CHARS
from .llm import Ollama
from .wechat import ILink

CONFIRM = {'确认', '确认加入', '确认写入', '理解并加入', '确认保存', '保存', '加入日历'}
RESET = {'新话题', '取消草稿', '放弃草稿'}


def event_label(event):
    return event.title + ' · ' + event.dt.strftime('%Y-%m-%d') + (event.dt.strftime(' %H:%M') if event.has_time else ' 全天')


def describe(actions, changed, duplicates=0):
    labels = []
    for event in changed:
        action = next((action for action in actions if action.get('event_id') == event.id), None)
        verb = {'delete': '已删除', 'update': '已修改'}.get(action['kind'], '已新增') if action else '已新增'
        labels.append(verb + '：' + event_label(event))
    message = '\n'.join(labels) or '日历没有变化。'
    if duplicates: message += f'\n已跳过{duplicates}项重复日程。'
    return message


def prepare_message(message, api):
    pieces, images = [], []
    attachments = 0
    for item in message.get('item_list', []):
        kind = item.get('type')
        if kind == 1:
            pieces.append(item.get('text_item', {}).get('text', ''))
        elif kind == 3 and item.get('voice_item', {}).get('text'):
            pieces.append(item['voice_item']['text'])
        elif kind in (2, 4):
            attachments += 1
            if attachments > 4:
                raise ValueError('一次最多4个图片或文件附件，请分批发送；本次尚未写入日程。')
            data = item['image_item' if kind == 2 else 'file_item']
            raw = api.media(data)
            if kind == 2:
                images.append(base64.b64encode(raw).decode('ascii'))
            else:
                name = Path(data.get('file_name', '文件.txt').replace('\\', '/')).name
                DATA.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix='wechat-input-', dir=DATA) as folder:
                    path = Path(folder) / name; path.write_bytes(raw)
                    attached = read_attachment(path)
                    pieces.append(attached.text); images.extend(attached.images)
        else:
            raise ValueError('这条消息暂不能理解，请发送文字、图片、文件或带文字转写的语音。')
    text = '\n\n'.join(pieces).strip()
    if len(text) > MAX_CHARS:
        raise ValueError('这条文字过长，请只保留日程有关的内容后分批发送。')
    if not text and not images:
        raise ValueError('没有读到日程内容，请发送一段文字、图片或文件。')
    result = {'role': 'user', 'content': text or '请提取附件中的全部日程，加入日历。'}
    if images: result['images'] = images
    return result, bool(attachments)


def draft_reply(actions, events):
    text = format_draft(actions, events)
    return f'已整理{len(actions)}项，尚未写入：\n\n{text}\n\n回复“确认加入”后保存；也可发修改说明或修改后的完整文字。发送“新话题”放弃草稿。', text


def understand(settings, message, session, events, login=None):
    user, media = prepare_message(message, ILink(login))
    text = user['content'].strip()
    instant = (datetime.fromtimestamp(message['create_time_ms'] / 1000, TZ)
               if message.get('create_time_ms') else now())
    if text in RESET:
        return {'mode': 'reply', 'reply': '已开始新话题，未保存的草稿已放弃。', 'session': {}}
    if re.match(r'^(查看|列出|显示).*(日程|提醒)', text):
        source = normalize_dates(text, instant.date())
        date_match = ABSOLUTE.search(source)
        if date_match:
            year, month, day = date_match.groups()
            selected = datetime(int(year or instant.year), int(month), int(day)).date()
            selected_events = [entry for event in events for entry in occurrences(event, selected, selected)]
        else:
            selected_events = events
        selected_events = sorted(selected_events, key=lambda event: event.start)
        reply = '\n'.join(f'{index}. {event_label(event)}' for index, event in enumerate(selected_events[:50], 1)) or '这个范围内暂无日程。'
        if len(selected_events) > 50: reply += '\n其余事项请在PC日历查看，或发送具体日期缩小范围。'
        return {'mode': 'reply', 'reply': reply, 'session': session}
    pending = session.get('pending')
    if pending and text in CONFIRM and not media:
        return {'mode': 'commit', 'actions': pending, 'session': {}}
    llm = Ollama(settings)
    full_draft = bool(re.match(r'^(?:\d+[.、]\s*)?(?:新增|修改原日程|取消日程)', text))
    if pending and not media and not full_draft:
        if not all(action['kind'] == 'create' for action in pending):
            return {'mode': 'reply', 'reply': '请发送修改后的完整草稿，或回复“确认加入”。发送“新话题”可开始另一项指令。', 'session': session}
        # Partial edits target temporary draft records, never the saved calendar.
        temporary = Store(':memory:')
        try:
            for action in pending:
                event = validate_event(action['event'])
                temporary.db.execute('INSERT INTO events VALUES (?,?)', (event.id, json.dumps(asdict(event), ensure_ascii=False)))
            temporary.db.commit()
            response = llm.parse([{'role': 'system', 'content': '当前已有日程列表仅是一份未保存草稿，用户说第1/2条指该列表的顺序。请按用户要求修改该列表，不要重新新增全部事项。'}, user], temporary.all(), instant=instant, reviewed=True)
            if response['status'] != 'ready':
                return {'mode': 'reply', 'reply': response['message'], 'session': session}
            temporary.apply(response['actions'])
            actions = [{'kind': 'create', 'event_id': None, 'event': asdict(event)} for event in temporary.all()]
        finally:
            temporary.db.close()
        if not actions:
            return {'mode': 'reply', 'reply': '草稿中的事项已全部移除，未修改日历。', 'session': {}}
        reply, draft = draft_reply(actions, events)
        return {'mode': 'reply', 'reply': reply, 'session': {'pending': actions, 'draft_text': draft}}
    conversation = [] if pending else session.get('conversation', [])
    response = llm.parse([*conversation, user], events, instant=instant, reviewed=bool(pending), from_files=media)
    if response['status'] == 'ready':
        actions = response['actions']
        if media or response.get('needs_review') and not pending:
            if pending and all(action['kind'] == 'create' for action in [*pending, *actions]):
                actions = [*pending, *actions]
            reply, draft = draft_reply(actions, events)
            return {'mode': 'reply', 'reply': reply, 'session': {'pending': actions, 'draft_text': draft}}
        return {'mode': 'commit', 'actions': actions, 'session': {}}
    if response['status'] == 'clarify':
        safe_user = {'role': 'user', 'content': response.get('_recognized_text') or user['content']}
        history = [*conversation, safe_user, {'role': 'assistant', 'content': json.dumps(
            {key: response[key] for key in ('status', 'message', 'actions')}, ensure_ascii=False)}]
        return {'mode': 'reply', 'reply': response['message'], 'session': {'conversation': history}}
    return {'mode': 'reply', 'reply': response['message'], 'session': session}
