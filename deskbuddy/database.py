"""DeskBuddy's shared SQLite entry points, with a source-only fallback."""
from contextlib import closing
from pathlib import Path

from .backend import native


class _Rows:
    """Only the cursor operations used by the WeChat router and calendar."""

    def __init__(self, rows, count):
        self._rows = iter(rows)
        self.rowcount = count

    def __iter__(self):
        return self._rows

    def fetchone(self):
        return next(self._rows, None)

    def fetchall(self):
        return list(self._rows)


class _Connection:
    def __init__(self, path, create, timeout):
        self.engine = native.Database(path, create, int(timeout * 1000))

    def execute(self, sql, args=()):
        return _Rows(*self.engine.query(sql, tuple(args)))

    def executescript(self, sql):
        self.engine.script(sql)

    def commit(self):
        self.engine.finish(True)

    def rollback(self):
        self.engine.finish(False)

    def close(self):
        self.engine.close()

    def __enter__(self):
        return self

    def __exit__(self, error, *_):
        self.engine.finish(error is None)


def connect(path, *, create=True, timeout=5):
    if hasattr(native, "Database"):
        return _Connection(path, create, timeout)
    import sqlite3
    if not create:
        return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True, timeout=timeout)
    return sqlite3.connect(path, timeout=timeout)


def backup(source, target):
    """Copy an existing calendar into the staging directory, including its WAL."""
    if hasattr(native, "backup_database"):
        native.backup_database(source, target)
        return
    import sqlite3
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as old:
        with closing(sqlite3.connect(target)) as new:
            old.backup(new)
