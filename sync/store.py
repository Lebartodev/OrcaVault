"""Отдельное локальное состояние и журнал для каждой пары клиент / хранилище."""

import json
import sqlite3
from contextlib import closing

from files import checked
from presets import require, uid

QUIET_CHECK = "Синхронизация без изменений"


def copy_bases(root, vault):
    """Ревизии в момент загрузки окна. Не создаём БД для нового подключения."""
    path = checked(root / (uid(vault) + ".sqlite"))
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path, timeout=0.25)) as db:
        row = db.execute("SELECT body FROM state WHERE id=1").fetchone()
    if not row:
        return {}
    state = json.loads(row[0])
    require(state["vault"] == vault, "Чужая база клиента")
    return {link["key"]: (pid, link) for pid, link in state["links"].items() if link["base"]}


def save_copy(root, vault, name, before, payload, session, anchor, *, normalize=False):
    """Дописать событие, не заменяя состояние очереди, которым владеет исполнитель."""
    path = checked(root / (uid(vault) + ".sqlite"))
    if not path.is_file():
        return
    with closing(sqlite3.connect(path, timeout=0.25)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        link = db.execute(
            "SELECT j.key, j.value FROM state, json_each(state.body, '$.links') j "
            "WHERE state.id=1 AND json_extract(j.value, '$.key')=?",
            (name,),
        ).fetchone()
        if not link:
            return
        pid, item = link[0], json.loads(link[1])
        op = anchor[2] if anchor and anchor[:2] == (vault, pid) else None
        record = dict(
            pid=pid,
            key=name,
            session=session,
            before=before,
            payload=payload,
            folder=item["folder"],
            origin=op,
        )
        if normalize:
            record["normalize"] = True
        db.execute("INSERT INTO copies(body) VALUES(?)", (json.dumps(record, ensure_ascii=False),))


class Store:
    def __init__(self, root, vault):
        self.vault = uid(vault)
        self.path = checked(root / (vault + ".sqlite"))
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, body TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS copies (id INTEGER PRIMARY KEY, body TEXT)")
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
        self.consumed = []
        self.saved = row[0] if row else None

    def outdated(self):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT body FROM state WHERE id=1").fetchone()
        body = row[0] if row else None
        if body == self.saved:
            return False
        if body and self.saved:
            latest = json.loads(body)
            if latest == dict(json.loads(self.saved), last_ok=latest["last_ok"]):
                self.saved = body
                self.data["last_ok"] = latest["last_ok"]
                return False
        return True

    def copies(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [
                (i, json.loads(body)) for i, body in db.execute("SELECT id,body FROM copies ORDER BY id")
            ]

    def log(self, now, event, subject="", notice=False):
        self.events.append((int(now), event, subject, int(notice)))

    def commit(self, hit):
        body = json.dumps(self.data, allow_nan=False, ensure_ascii=False)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            update = db.execute(
                "INSERT INTO state VALUES(1,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body "
                "WHERE state.body IS ?",
                (body, self.saved),
            )
            require(update.rowcount == 1, "Данные изменились. Обновите список")
            db.executemany("DELETE FROM copies WHERE id=?", self.consumed)
            for entry in self.events:
                at, event, _, _ = entry
                if event == QUIET_CHECK:
                    updated = db.execute(
                        "UPDATE log SET at=?, subject=subject+1 "
                        "WHERE rowid=(SELECT max(rowid) FROM log) AND event=?",
                        (at, event),
                    )
                    if updated.rowcount:
                        continue
                db.execute("INSERT INTO log VALUES(?,?,?,?)", entry)
            hit("sqlite_uncommitted")
        self.events.clear()
        self.saved = body
        self.consumed.clear()

    def recent(self, n=60):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT at,event,subject,notice FROM log ORDER BY rowid DESC LIMIT ?", (n,)
            ).fetchall()
