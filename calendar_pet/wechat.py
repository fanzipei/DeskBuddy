"""Tencent iLink transport and durable inbound/outbound queue.

Protocol: github.com/Tencent/openclaw-weixin/blob/main/docs/protocol.md
Only the account that scanned the QR code can submit private commands.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import asyncio
from contextlib import contextmanager, suppress
from urllib.parse import urlparse, urlencode

import httpx
from PySide6.QtCore import QThread, Signal

from deskbuddy import database
from .core import DATA
from . import credentials, __version__
from .note_routing import note_envelope
from .auto_routing import accept_routed

BASE = 'https://ilinkai.weixin.qq.com'
VERSION = '2.4.10'


def trusted_url(url):
    parsed = urlparse(url)
    if (parsed.scheme != 'https' or not parsed.hostname or not parsed.hostname.endswith('.weixin.qq.com')
            or parsed.username or parsed.password or parsed.port not in (None, 443)):
        raise ValueError('微信服务返回了无法识别的地址，请重新扫码。')
    return url.rstrip('/')


def trusted_base(url):
    parsed = urlparse(url)
    if parsed.path not in ('', '/') or parsed.params or parsed.query or parsed.fragment:
        raise ValueError('微信返回了无效的服务地址。')
    return trusted_url(url)


class ILink:
    def __init__(self, login=None):
        self.login = login or {}
        self.base = trusted_base(self.login.get('baseurl') or BASE)

    def headers(self, authenticated=True):
        headers = {'Content-Type': 'application/json', 'iLink-App-Id': 'bot',
                   'iLink-App-ClientVersion': str((2 << 16) | (4 << 8) | 10)}
        if authenticated:
            headers.update({'AuthorizationType': 'ilink_bot_token',
                'X-WECHAT-UIN': base64.b64encode(str(secrets.randbits(32)).encode()).decode()})
            if self.login.get('bot_token'):
                headers['Authorization'] = 'Bearer ' + self.login['bot_token']
        return headers

    def call(self, path, body=None, *, get=False, timeout=12, login=False):
        with httpx.Client(trust_env=False, timeout=httpx.Timeout(timeout, connect=8)) as client:
            if get:
                response = client.get(self.base + path, headers=self.headers(False))
            else:
                body = dict(body or {})
                if not login:
                    body['base_info'] = {'channel_version': VERSION, 'bot_agent': 'DeskBuddy/' + __version__}
                response = client.post(self.base + path, json=body, headers=self.headers())
            return self.decode(response)

    @staticmethod
    def decode(response):
        response.raise_for_status()
        result = response.json()
        if result.get('ret', 0) or result.get('errcode', 0):
            code = result.get('errcode') or result.get('ret')
            if code == -14:
                raise PermissionError('微信登录已失效，请在设置中重新扫码。')
            raise ValueError(f'微信接口暂时不可用（{code}），稍后重试。')
        return result

    def qrcode(self):
        return self.call('/ilink/bot/get_bot_qrcode?bot_type=3', {'local_token_list': []}, login=True)

    def qr_status(self, value, verify=''):
        query = {'qrcode': value}
        if verify: query['verify_code'] = verify
        return self.call('/ilink/bot/get_qrcode_status?' + urlencode(query), get=True)

    async def poll_updates(self, cursor, interrupted):
        # Tencent holds an empty poll for about 35 seconds. Keep it alive while
        # still allowing app shutdown/source changes to cancel it promptly.
        async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(40, connect=8)) as client:
            task = asyncio.create_task(client.post(self.base + '/ilink/bot/getupdates', headers=self.headers(), json={
                'get_updates_buf': cursor, 'base_info': {'channel_version': VERSION, 'bot_agent': 'DeskBuddy/' + __version__}}))
            try:
                while not interrupted():
                    done, _ = await asyncio.wait({task}, timeout=0.5)
                    if done:
                        return self.decode(task.result())
                return None
            finally:
                if not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError): await task

    def reply(self, message, text, client_id):
        if message.get('from_user_id') != self.login.get('ilink_user_id') or not message.get('context_token'):
            raise ValueError('微信消息缺少已验证的会话信息，未发送回复。')
        return self.call('/ilink/bot/sendmessage', {'msg': {'from_user_id': '',
            'to_user_id': self.login['ilink_user_id'], 'client_id': client_id,
            'message_type': 2, 'message_state': 2, 'context_token': message['context_token'],
            'item_list': [{'type': 1, 'text_item': {'text': text}}]}})

    def media(self, item):
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        from cryptography.hazmat.primitives import padding
        media = item.get('media') or {}
        url = media.get('full_url') or ('https://novac2c.cdn.weixin.qq.com/c2c/download?' +
                                       urlencode({'encrypted_query_param': media.get('encrypt_query_param', '')}))
        data = bytearray()
        with httpx.Client(trust_env=False, timeout=45) as client:
            with client.stream('GET', trusted_url(url)) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes(64 * 1024):
                    data.extend(chunk)
                    if len(data) > 20_000_032:
                        raise ValueError('微信附件超过20 MB，请缩小文件后重试。')
        if item.get('aeskey'):
            key = bytes.fromhex(item['aeskey'])
        elif media.get('aes_key'):
            key = base64.b64decode(media['aes_key'])
            if len(key) == 32:
                key = bytes.fromhex(key.decode('ascii'))
        else:
            return bytes(data)
        if len(key) != 16:
            raise ValueError('微信附件加密格式无法识别。')
        decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
        raw = decryptor.update(bytes(data)) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return unpadder.update(raw) + unpadder.finalize()


class LoginWorker(QThread):
    qr = Signal(str)
    status = Signal(str)
    verified = Signal(object)
    verify_needed = Signal()

    def __init__(self):
        super().__init__()
        self.code = ''

    def run(self):
        try:
            api = ILink()
            result = api.qrcode(); value = result['qrcode']
            self.qr.emit(result['qrcode_img_content'])
            self.status.emit('请用手机微信扫码，并在微信中确认连接日历机器人。')
            started = time.monotonic()
            while not self.isInterruptionRequested() and time.monotonic() - started < 300:
                try:
                    result = api.qr_status(value, self.code)
                except httpx.ReadTimeout:
                    continue
                state = result.get('status', 'wait')
                if state == 'confirmed':
                    required = ('bot_token', 'ilink_bot_id', 'ilink_user_id')
                    if not all(result.get(key) for key in required):
                        raise ValueError('微信没有返回完整登录信息，请重新扫码。')
                    result['baseurl'] = trusted_base(result.get('baseurl') or BASE)
                    result['login_since_ms'] = int(time.time() * 1000)
                    self.verified.emit({key: result[key] for key in (*required, 'baseurl', 'login_since_ms')})
                    return
                if state in ('expired', 'verify_code_blocked', 'binded_redirect'):
                    raise ValueError('二维码已过期或不可用，请点击“微信扫码连接”重新获取。')
                if state == 'need_verifycode':
                    self.status.emit('请在微信查看验证码，填入下方验证码框。'); self.verify_needed.emit()
                if state == 'scaned': self.status.emit('已扫码，请在手机微信中确认。')
                if state == 'scaned_but_redirect' and result.get('redirect_host'):
                    host = result['redirect_host']
                    api.base = trusted_base(host if '://' in host else 'https://' + host)
                self.msleep(800)
            self.status.emit('扫码已取消或等待超时，可以重新连接。')
        except Exception as error:
            self.status.emit('微信登录未完成：' + str(error))


class WechatQueue:
    def __init__(self, path=None):
        self.path = path or DATA / 'calendar.sqlite3'
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS wechat_jobs(key TEXT PRIMARY KEY, account TEXT, payload BLOB,
                    reply TEXT, sent_parts INTEGER DEFAULT 0, delivered INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS wechat_meta(key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS wechat_sessions(account TEXT PRIMARY KEY, body TEXT);
                CREATE TABLE IF NOT EXISTS wechat_route_sessions(account TEXT PRIMARY KEY, body BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS wechat_news_parts(key TEXT NOT NULL, part INTEGER NOT NULL,
                    body BLOB NOT NULL, sent INTEGER NOT NULL DEFAULT 0, applied INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(key,part));
            ''')
            db.execute('BEGIN IMMEDIATE')
            columns = {row[1] for row in db.execute('PRAGMA table_info(wechat_jobs)')}
            if 'route' not in columns:
                db.execute("ALTER TABLE wechat_jobs ADD COLUMN route TEXT NOT NULL DEFAULT 'calendar'")
                # Reclassify only pending commands, never an already applied calendar change.
                for key, payload in db.execute('SELECT key,payload FROM wechat_jobs WHERE reply IS NULL').fetchall():
                    has_receipts = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='command_receipts'").fetchone()
                    if has_receipts and db.execute('SELECT 1 FROM command_receipts WHERE key=?', (key,)).fetchone():
                        continue
                    message = json.loads(credentials.crypt(payload, decrypt=True))
                    envelope = note_envelope({'ilink_user_id': message.get('from_user_id')}, message)
                    if envelope is not None:
                        raw = credentials.crypt(json.dumps(envelope, ensure_ascii=False).encode('utf8'))
                        db.execute("UPDATE wechat_jobs SET route='notes',payload=? WHERE key=?", (raw, key))
            db.execute('CREATE INDEX IF NOT EXISTS wechat_route_pending ON wechat_jobs(route,account,reply)')
            db.execute('INSERT OR REPLACE INTO wechat_meta VALUES (?,?)', ('router/version', '1'))

    @contextmanager
    def connect(self):
        db = database.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def activate(self, login):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO wechat_meta VALUES (?,?)', ('router/account', login['ilink_bot_id']))
            db.execute('INSERT OR REPLACE INTO wechat_meta VALUES (?,?)', ('router/owner', login['ilink_user_id']))

    def cursor(self, account):
        with self.connect() as db:
            row = db.execute('SELECT value FROM wechat_meta WHERE key=?', ('cursor/' + account,)).fetchone()
            return row[0] if row else ''

    def accept(self, login, result):
        account = login['ilink_bot_id']
        with self.connect() as db:
            if result.get('msgs'):
                db.execute('BEGIN IMMEDIATE')
            for message in result.get('msgs', []):
                if (message.get('from_user_id') != login['ilink_user_id'] or message.get('group_id')
                        or message.get('message_type') != 1 or message.get('message_state') == 1):
                    continue
                if message.get('create_time_ms', 0) < login.get('login_since_ms', 0) - 300_000:
                    continue
                identity = message.get('message_id') or message.get('client_id') or message.get('seq')
                if identity is None: continue
                key = 'wechat/' + account + '/' + str(identity)
                accept_routed(db, login, key, message)
            if result.get('get_updates_buf'):
                db.execute('INSERT OR REPLACE INTO wechat_meta VALUES (?,?)', ('cursor/' + account, result['get_updates_buf']))

    def pending(self, account, replies=False):
        with self.connect() as db:
            route_filter = "route IN ('calendar','router_reply')" if replies else "route='calendar'"
            row = db.execute('SELECT key,payload,reply,sent_parts FROM wechat_jobs WHERE account=? AND ' + route_filter + ' AND ' +
                ('reply IS NOT NULL AND delivered=0' if replies else 'reply IS NULL') + ' ORDER BY rowid LIMIT 1', (account,)).fetchone()
        if row:
            return {'key': row[0], 'message': json.loads(credentials.crypt(row[1], decrypt=True)),
                    'reply': row[2], 'sent_parts': row[3]}

    def news_preparing(self, account):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM wechat_jobs WHERE account=? AND route='news' AND reply IS NULL LIMIT 1", (account,)).fetchone() is not None

    def news_pending(self, account):
        with self.connect() as db:
            row = db.execute("""SELECT j.key,j.payload,p.part,p.body FROM wechat_jobs j
                JOIN wechat_news_parts p ON p.key=j.key WHERE j.account=? AND j.route='news'
                AND j.reply IS NOT NULL AND j.delivered=0 AND p.sent=0
                ORDER BY j.rowid,p.part LIMIT 1""", (account,)).fetchone()
        if row:
            body = json.loads(credentials.crypt(row[3], decrypt=True))
            if not isinstance(body.get('text'), str) or not body['text'] or len(body['text']) > 1800:
                raise ValueError('微信新闻回复格式无效')
            return {'key': row[0], 'message': json.loads(credentials.crypt(row[1], decrypt=True)),
                    'part': row[2], 'text': body['text'], 'sent_parts': row[2]}

    def news_sent(self, key, part):
        with self.connect() as db:
            if hasattr(db, 'engine'):
                db.engine.news_sent(key, part)
                return
            changed = db.execute('UPDATE wechat_news_parts SET sent=1 WHERE key=? AND part=? AND sent=0',
                                 (key, part)).rowcount
            if changed:
                db.execute("""UPDATE wechat_jobs SET
                    sent_parts=(SELECT count(*) FROM wechat_news_parts WHERE key=?1 AND sent=1),
                    delivered=NOT EXISTS(SELECT 1 FROM wechat_news_parts WHERE key=?1 AND sent=0)
                    WHERE key=?1 AND route='news'""", (key,))

    def finish(self, key, reply, account, session):
        body = json.dumps(session, ensure_ascii=False)
        with self.connect() as db:
            if hasattr(db, 'engine'):
                db.engine.finish_reply(key, reply, account, body)
                return
            if db.execute("""UPDATE wechat_jobs SET reply=? WHERE key=? AND account=?
                             AND route='calendar' AND reply IS NULL""", (reply, key, account)).rowcount:
                db.execute('INSERT OR REPLACE INTO wechat_sessions VALUES (?,?)', (account, body))

    def session(self, account):
        with self.connect() as db:
            row = db.execute('SELECT body FROM wechat_sessions WHERE account=?', (account,)).fetchone()
            return json.loads(row[0]) if row else {}

    def sent(self, key, parts, done):
        with self.connect() as db:
            db.execute('UPDATE wechat_jobs SET sent_parts=?,delivered=? WHERE key=?', (parts, int(done), key))


class WechatWorker(QThread):
    status = Signal(str)

    def __init__(self, login, queue):
        super().__init__(); self.login, self.queue = login, queue

    def run(self):
        api = ILink(self.login); account = self.login['ilink_bot_id']
        self.queue.activate(self.login)
        self.status.emit('微信智能分发已连接：随手记录到便签，提醒和日期时间到日历；不明确会先问你。')
        try:
            api.call('/ilink/bot/msg/notifystart', timeout=3)
        except Exception:
            pass
        while not self.isInterruptionRequested():
            reply = None
            try:
                reply = self.queue.news_pending(account)
                if reply:
                    client_id = 'calendar-news-' + hashlib.sha256((reply['key']+'/'+str(reply['part'])).encode()).hexdigest()[:40]
                    api.reply(reply['message'], reply['text'], client_id)
                    self.queue.news_sent(reply['key'], reply['part'])
                    continue
                reply = self.queue.pending(account, replies=True)
                if reply:
                    parts = [reply['reply'][index:index + 1800] for index in range(0, len(reply['reply']), 1800)]
                    for index in range(reply['sent_parts'], len(parts)):
                        if self.isInterruptionRequested(): return
                        client_id = 'calendar-' + hashlib.sha256((reply['key'] + '/' + str(index)).encode()).hexdigest()[:40]
                        api.reply(reply['message'], parts[index], client_id)
                        self.queue.sent(reply['key'], index + 1, index + 1 == len(parts))
                    continue
                result = asyncio.run(api.poll_updates(self.queue.cursor(account), self.isInterruptionRequested))
                if result is None: return
                self.queue.accept(self.login, result)
                # Give the local companion time to prepare a reply before the next
                # 35-second long poll. Bounded so an offline companion cannot block calendar commands.
                for _ in range(8):
                    if self.isInterruptionRequested(): return
                    if not self.queue.news_preparing(account): break
                    self.msleep(250)
                self.status.emit('微信智能分发已就绪：可以说“帮我记下…”或“提醒我…”。')
            except httpx.ReadTimeout:
                continue
            except PermissionError as error:
                self.status.emit(str(error)); return
            except ValueError:
                if reply:
                    self.queue.sent(reply['key'], reply['sent_parts'], -1)
                    self.status.emit('微信暂不能发送本次回复，结果保留在PC；可以发送下一条指令。')
                else:
                    self.status.emit('微信接口暂时不可用，正在重试。'); self.msleep(2000)
            except Exception:
                # Do not expose tokens, attachment URLs, or raw message contents.
                self.status.emit('微信网络暂时中断，正在重连；未完成的指令会保留。')
                self.msleep(2000)
