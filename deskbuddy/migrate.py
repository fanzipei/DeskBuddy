"""Import Calendar Pet data once, retaining both original stores."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory


def import_calendar(source, target, touch_data):
    from calendar_pet.credentials import crypt
    from pc.secrets import ApiKeyStore
    from calendar_pet.wechat import trusted_base, BASE

    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".calendar-import-") as scratch:
        stage = Path(scratch) / "calendar"
        stage.mkdir()
        for name in ("settings.json", "wechat.credential", "unsloth.credential", "strata.credential"):
            if (source / name).is_file():
                shutil.copyfile(source / name, stage / name)
        settings_path = stage / "settings.json"
        settings = json.loads(settings_path.read_text("utf-8")) if settings_path.is_file() else {}
        settings.update(provider="myllm")
        database = source / "calendar.sqlite3"
        if database.is_file():
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as old:
                with closing(sqlite3.connect(stage / database.name)) as new:
                    old.backup(new)

        calendar_login = stage / "wechat.credential"
        existing_login = json.loads(crypt(calendar_login.read_bytes(), decrypt=True)) if calendar_login.is_file() else {}
        if not existing_login.get("bot_token"):
            previous = ApiKeyStore(touch_data, "wechat-session.dpapi").load()
            if previous:
                state = json.loads(previous)
                if all(state.get(name) for name in ("bot_token", "bot_id", "owner")):
                    login = {"bot_token": state["bot_token"], "ilink_bot_id": state["bot_id"],
                             "ilink_user_id": state["owner"], "baseurl": trusted_base(state.get("base_url") or BASE)}
                    calendar_login.write_bytes(crypt(json.dumps(login).encode("utf-8")))
                    settings["wechat_enabled"] = bool(state.get("enabled"))
                    with closing(sqlite3.connect(stage / database.name)) as db, db:
                        db.execute("CREATE TABLE IF NOT EXISTS wechat_meta(key TEXT PRIMARY KEY, value TEXT)")
                        db.execute("INSERT OR REPLACE INTO wechat_meta VALUES (?,?)",
                                   ("cursor/" + login["ilink_bot_id"], state.get("cursor", "")))
        settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        stage.rename(target)
