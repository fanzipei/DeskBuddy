"""Windows per-user encrypted credentials; values never belong in settings/logs."""
from pc.secrets import _transform
import json
import os

from .core import DATA


def crypt(raw, decrypt=False):
    if os.name != 'nt':
        raise RuntimeError('凭据保存需要 Windows 系统加密。')
    try:
        return _transform(raw, not decrypt)
    except OSError as exc:
        raise OSError('无法读取本机加密凭据，请在设置中重新填写或登录。') from exc


def load(name):
    path = DATA / (name + '.credential')
    if not path.exists():
        return {}
    return json.loads(crypt(path.read_bytes(), decrypt=True))


def save(name, value):
    DATA.mkdir(parents=True, exist_ok=True)
    path = DATA / (name + '.credential')
    temp = path.with_suffix('.credential.tmp')
    temp.write_bytes(crypt(json.dumps(value, ensure_ascii=False).encode('utf-8')))
    temp.replace(path)
