"""MyLLM settings shared by the calendar and touchscreen clients."""
import os

def user_environment(name):
    value = os.environ.get(name, "").strip()
    if value or os.name != "nt":
        return value
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as environment:
            return winreg.QueryValueEx(environment, name)[0].strip()
    except FileNotFoundError:
        return ""


MYLLM_URL = user_environment("MYLLM_BASE_URL").rstrip("/").removesuffix("/chat/completions")
MYLLM_MODEL = user_environment("MYLLM_MODEL")


def is_myllm(base):
    return bool(MYLLM_URL) and base.strip().rstrip("/").removesuffix("/chat/completions") == MYLLM_URL


def myllm_key():
    return user_environment("MYLLM_API_KEY")


def api_key_for(base, saved_keys):
    return myllm_key() if is_myllm(base) else saved_keys.load()
