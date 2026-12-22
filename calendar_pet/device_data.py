"""Compact device-side calendar data and idempotent deletion messages."""
from datetime import datetime, time
import json
import re
import struct
import zlib

from .core import TZ
from deskbuddy.backend import native

MAX_SNAPSHOT = 128 * 1024
HEX_ID = re.compile(r'^[0-9a-f]{32}$')
ACTION_ID = re.compile(r'^[0-9a-f]{16}$')


def snapshot(events, rotation=0, theme='light'):
    if native:
        events = list(events)
        items = [(e.id, e.title, e.start, e.end, e.has_time, e.location, e.recurrence, e.repeat_until)
                 for e in events]
        raw = native.device_snapshot(items, rotation, theme)
        if raw is not None:
            return raw
    rows = []
    for event in sorted(events, key=lambda e: e.start):
        if not HEX_ID.fullmatch(event.id):
            raise ValueError('日程 ID 无效，无法同步设备提醒列表。')
        until = int(datetime.combine(datetime.fromisoformat(event.repeat_until).date(), time(23, 59, 59), TZ).timestamp()) if event.repeat_until else 0
        rows.append({'id': event.id, 'title': event.title, 's': int(event.dt.timestamp()),
                     'e': int(datetime.fromisoformat(event.end).timestamp()) if event.end else 0,
                     'a': not event.has_time, 't': event.has_time, 'loc': event.location,
                     'r': {'none': 0, 'daily': 1, 'weekly': 2, 'monthly': 3}[event.recurrence], 'u': until})
    raw = json.dumps({'v': 1, 'rotation': rotation, 'theme': theme, 'events': rows}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > MAX_SNAPSHOT:
        raise ValueError('提醒列表超过设备单次同步的 128KB 容量，现有列表已保留。')
    return raw


def snapshot_packets(raw, transfer_id, chunk=171):
    if native:
        yield from native.snapshot_packets(raw, transfer_id, chunk)
        return
    if not raw or len(raw) > MAX_SNAPSHOT:
        raise ValueError('Invalid reminder snapshot size')
    yield struct.pack('<BIII', 5, transfer_id, len(raw), zlib.crc32(raw))
    for offset in range(0, len(raw), chunk):
        yield struct.pack('<BII', 6, transfer_id, offset) + raw[offset:offset + chunk]
    yield struct.pack('<BI', 7, transfer_id)


def deletion_message(raw):
    item = json.loads(bytes(raw))
    if item == {}:
        return None
    if not isinstance(item, dict) or not ACTION_ID.fullmatch(str(item.get('a', ''))) or not HEX_ID.fullmatch(str(item.get('id', ''))):
        raise ValueError('Invalid device deletion message')
    return item['a'], item['id']


def deletion_ack(action):
    if not ACTION_ID.fullmatch(action):
        raise ValueError('Invalid device action id')
    return b'\x08' + action.encode('ascii')
