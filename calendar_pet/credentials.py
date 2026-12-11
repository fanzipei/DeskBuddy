"""Windows per-user encrypted credentials; values never belong in settings/logs."""
import ctypes
from ctypes import wintypes
import json
import os

from .core import DATA


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def crypt(raw, decrypt=False):
    if os.name != 'nt':
        raise RuntimeError('凭据保存需要 Windows 系统加密。')
    buffer = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    if decrypt:
        ok = ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
    else:
        ok = ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source), 'CalendarPet', None, None, None, 1, ctypes.byref(target))
    if not ok:
        raise OSError('无法读取本机加密凭据，请在设置中重新填写或登录。')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(target.data)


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
