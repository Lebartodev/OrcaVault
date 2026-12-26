"""Отдельное локальное состояние и журнал для каждой пары клиент / хранилище."""

import json
import sqlite3
from contextlib import closing

from files import checked
from presets import require, uid


class Store:
    def __init__(self, root, vault):
        self.vault = uid(vault)
        self.path = checked(root / (vault + ".sqlite"))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, body TEXT)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS log (at INTEGER, event TEXT, subject TEXT, notice INTEGER)"
            )
            row = db.execute("SELECT body FROM state WHERE id=1").fetchone()
        self.data = (
            json.loads(row[0])
            if row
            else dict(
                vault=vault,
                links={},
                queue=[],
                pending={},
                hidden=[],
                offers={},
                seen=[],
                problems={},
                attempt=0,
                retry=0,
                last_ok=0,
                systems=[],
                active=None,
            )
        )
        require(self.data["vault"] == vault, "Чужая база клиента")
        self.events = []

    def log(self, now, event, subject="", notice=False):
        self.events.append((int(now), event, subject, int(notice)))

    def commit(self, hit):
        body = json.dumps(self.data, allow_nan=False, ensure_ascii=False)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("INSERT OR REPLACE INTO state VALUES(1,?)", (body,))
            db.executemany("INSERT INTO log VALUES(?,?,?,?)", self.events)
            hit("sqlite_uncommitted")
        self.events.clear()

    def recent(self, n=60):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT at,event,subject,notice FROM log ORDER BY rowid DESC LIMIT ?", (n,)
            ).fetchall()
