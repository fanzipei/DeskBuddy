"""Local intent rules and durable WeChat clarification; no inference API calls."""
from __future__ import annotations

import json
import re

from . import credentials
from .note_routing import note_envelope
from .news_routing import news_request

TIME = re.compile(
    r'(?<!\d)\d{4}年|(?<![\d.])(?:\d{4}[-/])?(?:1[0-2]|0?[1-9])[-/](?:3[01]|[12]\d|0?[1-9])(?![\d.]|英寸|毫米|厘米)|'
    r'(?:\d{1,2}|[一二三四五六七八九十]{1,3})月(?:\d{1,2}|[一二三四五六七八九十]{1,3})(?:日|号)?|'
    r'今天|今日|明天|明日|后天|大后天|昨天|昨日|前天|今晚|今早|今晨|明晚|明早|后晚|昨晚|'
    r'(?:本|这|下下|下|上上|上)?(?:个)?(?:周|星期|礼拜)[一二三四五六日天1-7末]|'
    r'本月|下个月|下月|月底|月末|月初|今年|明年|年底|年初|元旦|春节|除夕|'
    r'(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d(?!\d)|'
    r'(?:\d{1,2}|[零一二两三四五六七八九十]{1,3})(?:点|时)(?:钟|整|半|[一三]刻|(?:\d{1,2}|[零一二三四五六七八九十]{1,3})分?)?(?!间)|'
    r'(?:\d+|[一二两三四五六七八九十半]+)(?:个)?(?:分钟|小时|天|周|星期|个月|月|年)(?:以?后|之?前)|'
    r'每(?:天|日|周|星期|月|年)|早上|上午|中午|下午|傍晚|晚上|凌晨')
RECORD = re.compile(r'^(?:(?:请|麻烦)?(?:你)?(?:帮我|给我|替我)?(?:记下(?:来)?|记一下|记录一下|记录|记住|保存一下|保存|存一下|存下)|帮我记(?:一下|一笔)?)[：:,，\s]*')
REMIND = re.compile(r'提醒(?:我|一下|下)?|到时(?:候)?叫我|到时(?:候)?通知我|闹钟|叫醒我')
CALENDAR = re.compile(r'日历|日程|安排|排期|预约|会议|开会|行程|航班|机票|火车|高铁|截止|到期')
SHIFT = re.compile(r'(?:提前|推迟|延后|顺延|往前|往后|后移|前移|移动|改期|挪到|改到|改成).*(?:分钟|小时|天|周|星期|月|年)')
CONTINUATION = re.compile(r'^(?:把|将|第[一二三四五六七八九十\d]+条|地点|地址|标题|名称|时长|结束|开始|参加人|备注)|改成|改为|换成|调整为')
CONTROL = {'确认','确认加入','确认写入','理解并加入','确认保存','保存','加入日历','新话题','取消草稿','放弃草稿'}
NOTE_CHOICE = {'便签','放便签','存便签','记便签','记成便签','放到便签','放入便签','放进便签','记到便签','作为便签','就记个便签','还是便签','还是放便签','小伴侣','1','记下','记下来','记下吧','帮我记下它','帮我记下这个','记一下'}
CALENDAR_CHOICE = {'日历','放日历','记日历','记到日历','放到日历','加入日历','放入日历','日程','记日程','作为日程','2'}
CANCEL = {'取消','取消分发','先不记了','不记了','算了','算了不记了','放弃这条'}


def selection(text):
    compact=re.sub(r'[。！!？?\s]','',text)
    if compact in NOTE_CHOICE:return 'notes'
    if compact in CALENDAR_CHOICE:return 'calendar'
    match=re.fullmatch(r'(?:(?:请|帮我|给我|替我|把|这条|这个|它|就|那就|还是|直接|先|作为|保存为|记录为|记为|记成|放|放到|放进|放入|存|存到|存入|记到|记入|记|存成|存为|保存到|放在))*(便签|小伴侣|日历|日程)(?:吧|里|里面|中|就行|好了|就可以了)?',compact)
    return ('notes' if match[1] in ('便签','小伴侣') else 'calendar') if match else None


def time_supplement(text, original):
    if not TIME.search(text):return False
    remainder=TIME.sub('',text)
    remainder=re.sub(r'北京时间|中国时间|本地时间|时间|日期|定在|安排在|改成|到时候|提醒我|叫我|就|是|的|[：:,，。！!？?\s]','',remainder)
    if not remainder:return True
    action=REMIND.sub('',original)
    action=RECORD.sub('',action)
    action=re.sub(r'[：:,，。！!？?\s]','',action)
    return bool(action and remainder==action)


def plain_text(message):
    items=message.get('item_list',[])
    if not items or any(not isinstance(item,dict) or item.get('type')!=1 or
        not isinstance(item.get('text_item',{}).get('text'),str) for item in items):return None
    return '\n'.join(item['text_item']['text'] for item in items).strip()


def decision(text, context=False):
    """Explicit destination > actual date/time > record intent > clarification."""
    normalized=text.strip()
    if re.match(r'^(?:日历|日程)[：:]|^/calendar\s+',normalized,re.I):return 'calendar',normalized
    if normalized in CONTROL:return 'calendar',normalized
    # Negated reminding doesn't turn a timeless note into a scheduled alarm.
    reminder=REMIND.search(re.sub(r'(?:不用|不要|无需|不必|别)(?:再)?提醒(?:我)?','',normalized))
    if TIME.search(normalized) or SHIFT.search(normalized):return 'calendar',normalized
    if reminder:return 'calendar_time',normalized
    record=RECORD.match(normalized)
    if record:
        body=normalized[record.end():].strip()
        return ('notes',body) if body else ('ask',normalized)
    if CALENDAR.search(normalized):return 'calendar',normalized
    if context and CONTINUATION.search(normalized):return 'calendar',normalized
    return 'ask',normalized


def note_from_text(login, message, text):
    # Reuse the verified explicit-envelope format; keep IDs and remove reply tokens.
    synthetic={**message,'item_list':[{'type':1,'text_item':{'text':'便签：'+text}}]}
    return note_envelope(login,synthetic)


def question(pending):
    text=plain_text(pending['message']) or ''
    preview=text[:160]+('…' if len(text)>160 else '')
    if pending['kind']=='calendar_time':
        return f'你希望什么时候安排或提醒这件事？\n「{preview}」\n请补充日期/时间，例如“明天下午三点”；也可回复“便签”改为随手记录，或“取消”。'
    destination='这条是补充当前日历草稿，还是另存便签？' if pending.get('calendar_context') else '这条内容要放便签，还是记到日历？'
    return f'{destination}\n「{preview}」\n回复“便签”或“日历”；回复“取消”则不保存。'


def _insert(db,key,account,payload,route,reply=None,delivered=0):
    encrypted=credentials.crypt(json.dumps(payload,ensure_ascii=False).encode('utf8'))
    db.execute('INSERT INTO wechat_jobs(key,account,payload,route,reply,delivered) VALUES (?,?,?,?,?,?)',
               (key,account,encrypted,route,reply,delivered))


def _load(db,account):
    row=db.execute('SELECT body FROM wechat_route_sessions WHERE account=?',(account,)).fetchone()
    return json.loads(credentials.crypt(row[0],decrypt=True)) if row else None


def _save(db,account,pending):
    if pending is None:db.execute('DELETE FROM wechat_route_sessions WHERE account=?',(account,))
    else:
        raw=credentials.crypt(json.dumps(pending,ensure_ascii=False).encode('utf8'))
        db.execute('INSERT OR REPLACE INTO wechat_route_sessions VALUES (?,?)',(account,raw))


def _with_text(message,text):
    return {**message,'item_list':[{'type':1,'text_item':{'text':text}}]}


def _resolve_time(db,login,key,message,pending,answer):
    original=pending['message']
    combined=(plain_text(original) or '')+'\n时间补充：'+(plain_text(answer) or '')
    resolved={**_with_text(original,combined),'context_token':message.get('context_token') or original.get('context_token'),
              'create_time_ms':answer.get('create_time_ms',original.get('create_time_ms',0))}
    _insert(db,pending['key']+'/resolved',login['ilink_bot_id'],resolved,'calendar')
    _save(db,login['ilink_bot_id'],None)
    _insert(db,key,login['ilink_bot_id'],message,'router_reply','时间已补充，交给日历处理。')


def accept_routed(db,login,key,message):
    """Called inside the inbox/cursor transaction. Duplicate input is a no-op."""
    if db.execute('SELECT 1 FROM wechat_jobs WHERE key=?',(key,)).fetchone():return
    account=login['ilink_bot_id'];text=plain_text(message)
    if text is None:
        _insert(db,key,account,message,'calendar');return
    explicit=note_envelope(login,message)
    if explicit is not None:
        _insert(db,key,account,explicit,'notes');return
    if news_request(text) is not None:
        _insert(db,key,account,message,'news');return
    compact=re.sub(r'[。！!？?\s]','',text)
    session_row=db.execute('SELECT body FROM wechat_sessions WHERE account=?',(account,)).fetchone()
    session=json.loads(session_row[0]) if session_row else {}
    calendar_context=bool(session.get('pending') or session.get('conversation'))
    pending=_load(db,account)
    if pending and pending['message'].get('from_user_id')!=login['ilink_user_id']:
        pending=None;_save(db,account,None)
    if text=='新话题':
        _save(db,account,None);_insert(db,key,account,message,'calendar');return
    if text in ('取消草稿','放弃草稿','确认加入','确认写入','确认保存','理解并加入') or text=='确认草稿':
        payload=_with_text(message,'确认加入') if text=='确认草稿' else message
        _insert(db,key,account,payload,'calendar');return
    if text in ('确认','保存','加入日历'):
        if pending and (calendar_context or text!='加入日历'):
            reply='你是要确认日历草稿，还是处理上条待分发内容？回复“确认草稿”，或明确回复“这条放便签/这条放日历”。' if calendar_context else question(pending)
            _insert(db,key,account,message,'router_reply',reply);return
        if pending is None:
            _insert(db,key,account,message,'calendar');return
    if pending is not None:
        if compact in CANCEL:
            _save(db,account,None)
            _insert(db,key,account,message,'router_reply','已取消这条待分发内容，未写入便签或日历。');return
        candidate=pending.get('time_candidate')
        if candidate and compact in ('上条','上一条','上条提醒','刚才的提醒','原来的提醒'):
            _resolve_time(db,login,key,message,pending,candidate);return
        if candidate and compact in ('日历草稿','当前草稿','正在编辑的日程'):
            derived={**candidate,'context_token':message.get('context_token') or candidate.get('context_token')}
            _insert(db,key+'/calendar-context',account,derived,'calendar')
            pending.pop('time_candidate',None);_save(db,account,pending)
            _insert(db,key,account,message,'router_reply','已把时间补充给日历草稿，上条待分发内容保留。');return
        selected=selection(text)
        if selected=='notes':
            original=pending['message'];body=plain_text(original)
            record=RECORD.match(body)
            if record:body=body[record.end():].strip()
            _insert(db,pending['key']+'/resolved',account,note_from_text(login,original,body),'notes')
            _save(db,account,None)
            _insert(db,key,account,message,'router_reply','已转交便签队列。');return
        if selected=='calendar':
            original=pending['message']
            if TIME.search(plain_text(original)) or (pending.get('calendar_context') and calendar_context):
                resolved={**original,'context_token':message.get('context_token') or original.get('context_token')}
                _insert(db,pending['key']+'/resolved',account,resolved,'calendar')
                _save(db,account,None)
                _insert(db,key,account,message,'router_reply','已交给日历处理。');return
            pending['kind']='calendar_time';_save(db,account,pending)
            _insert(db,key,account,message,'router_reply',question(pending));return
        if time_supplement(text,plain_text(pending['message']) or ''):
            if calendar_context:
                pending['time_candidate']=message;_save(db,account,pending)
                _insert(db,key,account,message,'router_reply','这个时间是补充给上条待分发的内容，还是当前日历草稿？请回复“上条”或“日历草稿”。');return
            _resolve_time(db,login,key,message,pending,message);return
    route,body=decision(text,calendar_context)
    if route=='notes':
        _insert(db,key,account,note_from_text(login,message,body),'notes');return
    if route=='calendar':
        _insert(db,key,account,message,'calendar');return
    if pending is None:
        pending={'key':key,'kind':'calendar_time' if route=='calendar_time' else 'destination','message':message,
                 'calendar_context':calendar_context and route=='ask'}
    else:
        # Keep both pieces while asking; a new unclear message must not erase the first.
        original=pending['message']
        combined=(plain_text(original) or '')+'\n补充：'+text
        pending['message']=_with_text(original,combined)
    _save(db,account,pending)
    _insert(db,key,account,message,'router_reply',question(pending))
