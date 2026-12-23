from __future__ import annotations

import calendar
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
import json
import logging
import os
from pathlib import Path
import uuid
from zoneinfo import ZoneInfo
from deskbuddy.backend import native
from deskbuddy.database import connect

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('CALENDAR_PET_DATA', str(ROOT / 'data' / 'calendar')))
TZ = ZoneInfo('Asia/Shanghai')


def now() -> datetime:
    return datetime.now(TZ)


@dataclass
class Settings:
    ollama_url: str = 'http://127.0.0.1:11434'
    model: str = 'qwen3-vl:4b-instruct'
    user_name: str = ''
    ble_address: str = ''
    ble_enabled: bool = True
    rotation: int = 0
    theme: str = 'light'
    pet_x: int = -1
    pet_y: int = -1
    autostart: bool = False
    provider: str = 'ollama'
    myllm_model: str = ""
    shared_api_url: str = ""
    shared_api_key_ref: str | None = None
    unsloth_url: str = 'http://127.0.0.1:8888'
    unsloth_model: str = 'default'
    strata_url: str = 'http://127.0.0.1:8080'
    strata_model: str = 'strata'
    wechat_enabled: bool = False

    @classmethod
    def load(cls):
        DATA.mkdir(parents=True, exist_ok=True)
        try:
            raw = json.loads((DATA / 'settings.json').read_text('utf-8'))
            values = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
            return cls(**({'provider': 'myllm'} | values))
        except (OSError, ValueError, TypeError):
            return cls(provider='myllm')

    def save(self):
        DATA.mkdir(parents=True, exist_ok=True)
        temp = DATA / 'settings.tmp'
        temp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), 'utf-8')
        temp.replace(DATA / 'settings.json')


@dataclass
class Event:
    id: str
    title: str
    start: str
    end: str | None = None
    all_day: bool = False
    location: str = ''
    notes: str = ''
    reminder_minutes: int = 10
    recurrence: str = 'none'
    repeat_until: str | None = None
    time_specified: bool | None = None

    @property
    def dt(self):
        return datetime.fromisoformat(self.start).astimezone(TZ)

    @property
    def has_time(self):
        if self.all_day:
            return False
        if self.time_specified is not None:
            return self.time_specified
        # Legacy date-only entries used midnight as an internal placeholder.
        return bool(self.dt.hour or self.dt.minute or self.dt.second)


class Clarification(ValueError):
    pass


def validate_event(raw: dict, event_id: str | None = None) -> Event:
    title = str(raw.get('title') or '').strip()
    if not title or len(title) > 160:
        raise Clarification('这项日程的名称是什么？请控制在 160 字以内。')
    try:
        start = datetime.fromisoformat(raw['start'])
        if start.tzinfo is None:
            raise ValueError('timezone missing')
        start = start.astimezone(TZ)
    except (ValueError, TypeError, KeyError):
        raise Clarification(f'「{title}」具体是哪一天？未说明时间时会按全天事项记录。')
    all_day = raw.get('all_day', False)
    time_specified = raw.get('time_specified')
    if not isinstance(all_day, bool) or time_specified is not None and not isinstance(time_specified, bool):
        raise Clarification(f'「{title}」的日期信息无效，请重新描述。')
    if time_specified is False or time_specified is None and not (start.hour or start.minute or start.second):
        all_day = True
    if all_day:
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        time_specified = False
    end = raw.get('end')
    if end:
        try:
            end_dt = datetime.fromisoformat(end)
            if all_day and end_dt.tzinfo is not None:
                end_dt = end_dt.astimezone(TZ)
                if end_dt.hour or end_dt.minute or end_dt.second or end_dt.microsecond:
                    end_dt = (end_dt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            if end_dt.tzinfo is None or end_dt <= start:
                raise ValueError()
            end = end_dt.astimezone(TZ).isoformat()
        except (ValueError, TypeError):
            raise Clarification(f'「{title}」的结束时间应晚于开始时间，请补充正确时间。')
    recurrence = raw.get('recurrence', 'none')
    if recurrence not in ('none', 'daily', 'weekly', 'monthly'):
        raise Clarification('目前支持每天、每周或每月重复。这个日程应该怎样重复？')
    until = raw.get('repeat_until')
    if until:
        try:
            if date.fromisoformat(until) < start.date():
                raise ValueError()
        except (TypeError, ValueError):
            raise Clarification('重复日程的截止日期是哪一天？')
    reminder = raw.get('reminder_minutes', 10)
    if isinstance(reminder, bool) or not isinstance(reminder, int) or not -1 <= reminder <= 10080:
        raise Clarification('需要提前几分钟提醒？可设为 -1 关闭提醒。')
    return Event(event_id or uuid.uuid4().hex, title, start.isoformat(), end, all_day,
                 str(raw.get('location') or '')[:300], str(raw.get('notes') or '')[:2000],
                 reminder, recurrence, until, time_specified)


def occurrences(event: Event, first: date, last: date) -> list[Event]:
    """Expand bounded occurrences; monthly dates skip months without that date."""
    origin = event.dt
    end_day = min(last, date.fromisoformat(event.repeat_until)) if event.repeat_until else last
    if first > end_day:
        return []
    if event.recurrence == 'none':
        end_date = datetime.fromisoformat(event.end).astimezone(TZ).date() if event.end else origin.date()
        if event.all_day and event.end:
            end_date = (datetime.fromisoformat(event.end) - timedelta(microseconds=1)).date()
        return [event] if origin.date() <= last and end_date >= first else []
    if native:
        days = native.occurrence_days(origin.date().toordinal(), first.toordinal(),
                                      end_day.toordinal(), event.recurrence)
    else:
        days = _python_occurrence_days(origin.date(), first, end_day, event.recurrence)
    return _expand(event, days)


def _expand(event, days):
    origin = event.dt
    result = []
    duration = datetime.fromisoformat(event.end) - origin if event.end else None
    for day in days:
        start = datetime.combine(date.fromordinal(day), origin.timetz())
        result.append(replace(event, start=start.isoformat(),
                              end=(start + duration).isoformat() if duration else None))
    return result


def _python_occurrence_days(origin, first, last, rule):
    for n in range(max(first, origin).toordinal(), last.toordinal() + 1):
        if (rule == 'daily' or
                rule == 'weekly' and (n - origin.toordinal()) % 7 == 0 or
                rule == 'monthly' and date.fromordinal(n).day == origin.day):
            yield n


def recent_events(events: list[Event], instant: datetime) -> list[Event]:
    """Keep today's all-day items, plus the nearest three other occurrences."""
    active, upcoming = [], []
    for event in sorted(events, key=lambda item: item.start):
        if not event.has_time:
            end_date = ((datetime.fromisoformat(event.end) - timedelta(microseconds=1)).date()
                        if event.end else event.dt.date())
            if event.dt.date() <= instant.date() <= end_date:
                active.append(event)
            elif event.dt.date() > instant.date():
                upcoming.append(event)
        elif instant < event.dt + timedelta(minutes=30):
            upcoming.append(event)
    return sorted([*active, *upcoming[:3]], key=lambda item: item.start)


class Store:
    def __init__(self, path: Path | None = None):
        DATA.mkdir(parents=True, exist_ok=True)
        self.path = path or DATA / 'calendar.sqlite3'
        self.db = connect(self.path)
        self._sql = getattr(self.db, "engine", None)
        if self._sql is not None:
            self._sql.calendar_setup()
            if path is None:
                logging.info("Calendar database: Rust/SQLite")
            return
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, time TEXT, before_json TEXT, after_json TEXT);
            CREATE TABLE IF NOT EXISTS reminders(key TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS device_actions(action TEXT PRIMARY KEY, event_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS command_receipts(key TEXT PRIMARY KEY, result TEXT NOT NULL);
        ''')
        self.db.commit()

    def _rows(self):
        if self._sql is not None:
            return self._sql.event_rows()
        return [row[0] for row in self.db.execute('SELECT body FROM events ORDER BY rowid')]

    def all(self) -> list[Event]:
        return [Event(**json.loads(row)) for row in self._rows()]

    def between(self, first: date, last: date):
        if native:
            rows = self._rows()
            matches = native.agenda_rows(rows, first.toordinal(), last.toordinal())
            if matches is not None:
                found = []
                for index, days in matches:
                    event = Event(**json.loads(rows[index]))
                    found.extend(_expand(event, days) if days else [event])
                return sorted(found, key=lambda e: e.start)
        return sorted((occ for event in self.all() for occ in occurrences(event, first, last)), key=lambda e: e.start)

    def delete_from_device(self, action: str, event_id: str) -> Event | None:
        """Commit deletion and replay receipt together; ACK only after commit.

        A replay after Undo must not delete the restored event again.
        """
        if self._sql is not None:
            raw = self._sql.device_delete(now().isoformat(), action, event_id)
            return Event(**json.loads(raw)) if raw is not None else None
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.db.execute('SELECT 1 FROM device_actions WHERE action=?', (action,)).fetchone():
                return None
            events = self.all()
            target = next((e for e in events if e.id == event_id), None)
            if target:
                self.db.execute('DELETE FROM events WHERE id=?', (event_id,))
                self.db.execute('INSERT INTO history(time,before_json,after_json) VALUES (?,?,?)',
                                (now().isoformat(), json.dumps([asdict(e) for e in events], ensure_ascii=False),
                                 json.dumps([asdict(e) for e in events if e.id != event_id], ensure_ascii=False)))
            self.db.execute('INSERT INTO device_actions VALUES (?,?)', (action, event_id))
        return target

    @staticmethod
    def _result(raw):
        body = json.loads(raw)
        return [Event(**event) for event in body['changed']], body['duplicates']

    def receipt(self, key):
        row = self.db.execute('SELECT result FROM command_receipts WHERE key=?', (key,)).fetchone()
        if row:
            return self._result(row[0])

    @staticmethod
    def _plan(actions, events):
        if not isinstance(actions, list) or not actions or len(actions) > 50:
            raise Clarification('请说明需要新增、修改或取消的日程。一次最多处理 50 项。')
        old = {e.id: e for e in events}
        proposed = dict(old)
        changed, duplicates = [], 0
        for action in actions:
            if not isinstance(action, dict):
                raise Clarification('模型没有返回有效的日程操作，请重新描述。')
            kind = action.get('kind')
            target = action.get('event_id')
            if kind in ('update', 'delete') and target not in proposed:
                raise Clarification('要修改或取消哪一项日程？请提供名称和日期。')
            if kind in ('update', 'delete') and action.get('_expected_event') is not None:
                if asdict(old[target]) != action['_expected_event']:
                    raise Clarification('这项日程在其他地方已变化，请重新描述要进行的修改。')
            if kind == 'delete':
                changed.append(proposed.pop(target))
            elif kind in ('create', 'update'):
                raw = action.get('event')
                if not isinstance(raw, dict):
                    raise Clarification('请补充日程的名称、日期和时间。')
                if kind == 'update':
                    raw = {**asdict(proposed[target]), **raw}
                event = validate_event(raw, target if kind == 'update' else None)
                if kind == 'create' and any(e.title == event.title and e.start == event.start for e in proposed.values()):
                    duplicates += 1
                    continue
                proposed[event.id] = event
                changed.append(event)
            else:
                raise Clarification('请说明是新增、修改还是取消日程。')
        return old, proposed, changed, duplicates

    def apply(self, actions: list[dict], *, receipt=None) -> tuple[list[Event], int]:
        if self._sql is not None:
            def plan(rows):
                events = (Event(**json.loads(row)) for row in rows)
                old, proposed, changed, duplicates = self._plan(actions, events)
                after = (json.dumps([asdict(e) for e in proposed.values()], ensure_ascii=False)
                         if proposed != old else None)
                result = {'changed': [asdict(e) for e in changed], 'duplicates': duplicates}
                return after, json.dumps(result, ensure_ascii=False)

            raw = self._sql.calendar_apply(now().isoformat(), plan, receipt or None)
            return self._result(raw)

        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if receipt:
                previous = self.receipt(receipt)
                if previous is not None:
                    return previous
            old, proposed, changed, duplicates = self._plan(actions, self.all())
            if proposed != old:
                before = json.dumps([asdict(e) for e in old.values()], ensure_ascii=False)
                after = json.dumps([asdict(e) for e in proposed.values()], ensure_ascii=False)
                self.db.execute('DELETE FROM events')
                self.db.executemany('INSERT INTO events VALUES (?, ?)',
                                    [(e.id, json.dumps(asdict(e), ensure_ascii=False)) for e in proposed.values()])
                self.db.execute('INSERT INTO history(time,before_json,after_json) VALUES (?,?,?)',
                                (now().isoformat(), before, after))
            if receipt:
                self.db.execute('INSERT INTO command_receipts VALUES (?,?)',
                    (receipt, json.dumps({'changed': [asdict(event) for event in changed], 'duplicates': duplicates}, ensure_ascii=False)))
        return changed, duplicates

    def undo(self) -> bool:
        if self._sql is not None:
            return self._sql.undo()
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            row = self.db.execute('SELECT id,before_json FROM history ORDER BY id DESC LIMIT 1').fetchone()
            if not row:
                return False
            self.db.execute('DELETE FROM events')
            self.db.executemany('INSERT INTO events VALUES (?,?)',
                                [(e['id'], json.dumps(e, ensure_ascii=False)) for e in json.loads(row[1])])
            self.db.execute('DELETE FROM history WHERE id=?', (row[0],))
        return True

    def due_reminders(self, instant: datetime) -> list[Event]:
        due = []
        for event in self.between(instant.date(), instant.date() + timedelta(days=7)):
            if not event.has_time or event.reminder_minutes < 0:
                continue
            fire = event.dt - timedelta(minutes=event.reminder_minutes)
            key = f'{event.id}/{event.start}/{event.reminder_minutes}'
            if fire <= instant <= event.dt + timedelta(minutes=5):
                due.append((key, event))
        if self._sql is not None:
            claimed = self._sql.claim_reminders([key for key, _ in due])
            return [due[index][1] for index in claimed]
        with self.db:
            return [event for key, event in due if self.db.execute(
                'INSERT OR IGNORE INTO reminders VALUES (?)', (key,)).rowcount]

    def connection_day_reminders(self, instant: datetime) -> list[Event]:
        """One persistent all-day digest per local date, on a successful connection."""
        instant = instant.astimezone(TZ)
        key = 'all-day-connection/' + instant.date().isoformat()
        with self.db:
            inserted = self.db.execute('INSERT OR IGNORE INTO reminders VALUES (?)', (key,)).rowcount
            if not inserted:
                return []
            return [event for event in self.between(instant.date(), instant.date())
                    if not event.has_time and event.reminder_minutes >= 0]

    def export_ics(self, path: Path):
        if native:
            rows = self._rows()
            try:
                content = native.export_ics(rows, int(now().timestamp()))
            except ValueError:
                # Older stores may have non-RFC3339 dates accepted by fromisoformat.
                pass
            else:
                path.write_bytes(content.encode("utf-8"))
                return

        def escape(s):
            return s.replace('\\', '\\\\').replace('\n', '\\n').replace(',', '\\,').replace(';', '\\;')
        lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//DeskBuddy//ZH', 'CALSCALE:GREGORIAN']
        for e in self.all():
            lines += ['BEGIN:VEVENT', f'UID:{e.id}@calendar-pet', 'DTSTAMP:' + now().astimezone(ZoneInfo('UTC')).strftime('%Y%m%dT%H%M%SZ'),
                      'SUMMARY:' + escape(e.title)]
            if not e.has_time:
                lines.append('DTSTART;VALUE=DATE:' + e.dt.strftime('%Y%m%d'))
                end = datetime.fromisoformat(e.end) if e.end else e.dt + timedelta(days=1)
                lines.append('DTEND;VALUE=DATE:' + end.strftime('%Y%m%d'))
            else:
                lines.append('DTSTART:' + e.dt.astimezone(ZoneInfo('UTC')).strftime('%Y%m%dT%H%M%SZ'))
                if e.end:
                    lines.append('DTEND:' + datetime.fromisoformat(e.end).astimezone(ZoneInfo('UTC')).strftime('%Y%m%dT%H%M%SZ'))
            lines += ['LOCATION:' + escape(e.location), 'DESCRIPTION:' + escape(e.notes)]
            if e.recurrence != 'none':
                rule = 'RRULE:FREQ=' + {'daily': 'DAILY', 'weekly': 'WEEKLY', 'monthly': 'MONTHLY'}[e.recurrence]
                if e.repeat_until:
                    limit = datetime.combine(date.fromisoformat(e.repeat_until), datetime.max.time(), TZ)
                    rule += ';UNTIL=' + limit.astimezone(ZoneInfo('UTC')).strftime('%Y%m%dT%H%M%SZ')
                lines.append(rule)
            lines.append('END:VEVENT')
        lines.append('END:VCALENDAR')
        # RFC 5545 folding is limited to 75 octets and must not split UTF-8.
        folded = []
        for line in lines:
            part = ''
            for char in line:
                if len((part + char).encode('utf-8')) > 75:
                    folded.append(part)
                    part = ' '
                part += char
            folded.append(part)
        path.write_bytes(('\r\n'.join(folded) + '\r\n').encode('utf-8'))
