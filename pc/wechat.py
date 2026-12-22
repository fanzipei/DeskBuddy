# Copyright 2026 fanzipei. SPDX-License-Identifier: Apache-2.0
"""Relay notes and news from the single DeskBuddy WeChat inbox."""
import hashlib
import json
import threading

from .core import MAX_NOTE_BYTES
from .secrets import ApiKeyStore

def inbound_text(message, owner):
    if (not isinstance(message,dict) or message.get('from_user_id')!=owner or
        message.get('message_type')!=1 or message.get('message_state',2) not in (0,2) or
        message.get('group_id') or message.get('delete_time_ms')):
        return None
    parts=[item['text_item']['text'] for item in message.get('item_list',[]) if isinstance(item,dict) and
           item.get('type')==1 and isinstance(item.get('text_item'),dict) and isinstance(item['text_item'].get('text'),str)]
    text='\n'.join(parts).strip()
    if not text:return None
    if text.startswith('/便签 '):text=text[4:].strip()
    identifier=message.get('message_id') or message.get('client_id')
    if not identifier:
        if message.get('seq') is None:return None
        identifier='seq:'+str(message['seq'])
    receipt=hashlib.sha256(json.dumps([owner,str(identifier)],ensure_ascii=False).encode()).hexdigest()
    return receipt,text


class WechatNotes:
    def __init__(self, repository, events, wake, *, calendar_db, store=None):
        self.repository, self.events, self.wake = repository, events, wake
        self.calendar_db = calendar_db
        self.store = store or ApiKeyStore(repository.directory, 'deskbuddy-wechat-relay.dpapi')
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.changed = threading.Event()
        self.generation = 0
        self.enabled = False
        self.thread = threading.Thread(target=self.run, name='wechat-notes', daemon=True)
        self.state = self.load_history()

    def load_history(self):
        # Carry over review history, never the old client's credentials or cursor.
        for store in (self.store, ApiKeyStore(self.repository.directory, 'wechat-session.dpapi')):
            try:
                previous = json.loads(store.load() or '{}')
            except (ValueError, OSError):
                continue
            if isinstance(previous, dict) and previous:
                return {'received': previous.get('received', 0), 'rejected': previous.get('rejected', [])}
        return {'received': 0, 'rejected': []}

    def start(self):
        self.thread.start()

    def set_calendar_enabled(self, enabled):
        with self.lock:
            if self.enabled == enabled:
                return
            self.enabled = enabled
            self.generation += 1
        self.changed.set()

    def rejected(self):
        with self.lock:
            return list(self.state['rejected'])

    def import_text(self, receipt, text):
        if not text.strip() or len(text.encode('utf8'))>MAX_NOTE_BYTES:
            rejected=self.state.setdefault('rejected',[])
            if not any(item['receipt']==receipt for item in rejected):
                reason='便签内容为空。' if not text.strip() else '超过单条便签 3072 字节，请拆分后重新发送。'
                rejected.append({'receipt':receipt,'text':text,'reason':reason})
                self.state['rejected']=rejected[-50:]
            return
        # The receipt and note operation are persisted together before source acknowledgement.
        note=self.repository.enqueue_note(text,receipt=receipt)
        if note is not None:
            self.state['received']=self.state.get('received',0)+1
            self.events.put(('wechat_note',None));self.wake()

    def shared_step(self):
        from .wechat_shared import CalendarInbox
        from .wechat_news import NewsRelay

        with self.lock:
            if not self.enabled or self.stopping.is_set():
                return
            generation = self.generation
        inbox = CalendarInbox(self.calendar_db)
        item = inbox.head()
        with self.lock:
            if self.stopping.is_set() or generation != self.generation:
                return
            if NewsRelay(inbox, self.repository).step():
                self.events.put(('changed', None))
                self.wake()
            if item is not None:
                self.import_text(item['receipt'], item['text'])
                self.store.save(json.dumps(self.state, ensure_ascii=False))
                inbox.acknowledge(item['key'])

    def run(self):
        while not self.stopping.is_set():
            delay = 1
            try:
                self.shared_step()
            except Exception as exc:
                # Retry without acknowledging the job or logging the message body.
                self.events.put(('error', f'微信队列处理失败，将自动重试（{type(exc).__name__}）。'))
                delay = 5
            self.changed.wait(delay)
            self.changed.clear()

    def stop(self):
        self.stopping.set()
        self.changed.set()
