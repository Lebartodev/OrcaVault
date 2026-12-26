"""Команды страницы. Решения проверяются относительно снимка, показанного пользователю."""

from files import scan
from client import label
from history import DELETED
from presets import digest, require
from rules import same


def view(c, generation, snapshot=None):
    h, local, issues = snapshot if snapshot is not None else (c.h, *scan(c.root))
    issues = issues.copy()
    ids = c.by_key()
    remote, versions, trash, locked = {}, {}, [], set()
    if h:
        for pid in h.tips:
            row = h.latest(pid)
            versions[pid] = h.versions(pid)
            if not row:
                continue
            if row["event"] in DELETED:
                trash.append(row)
                continue
            if row["dep"]:
                locked.add(row["dep"])
            k = c.links.get(pid, {}).get("key", label(row))
            try:
                remote[k] = dict(row, payload=h.effective(row))
            except ValueError as exc:
                issues[k] = str(exc)
    rows = []
    for k in sorted(local.keys() | issues.keys() | ids.keys() | remote.keys()):
        row, pid = remote.get(k), ids.get(k)
        left = local.get(k, {}).get("payload")
        right = row and row["payload"]
        status = (
            "Совпадают"
            if same(left, right)
            else "Различаются"
            if left and right
            else ("Только на ПК" if left else "Только на сервере")
        )
        if pid in c.pending:
            status = "Ожидает перезапуска"
        if any(j["row"]["pid"] == pid for j in c.queue):
            status = "В очереди"
        rows.append(
            dict(
                key=k,
                pid=pid,
                local=left,
                remote=right,
                locked=pid in locked,
                status=c.errors.get(k, issues.get(k, status)),
                ref=row and row["op"],
                history=pid or (row and row["pid"]),
                missing=pid in c.missing,
            )
        )
    stamp = digest([generation, c.vault, rows, c.conflicts, trash, h.limit if h else None])
    return dict(
        bound=True,
        online=c.online,
        vault=c.vault[:8],
        generation=generation,
        stamp=stamp,
        dirty=c.dirty,
        rows=rows,
        offers=c.s["offers"],
        conflicts=c.conflicts,
        limit=h.limit if h else 25,
        versions=versions,
        trash=trash,
        log=[list(r) for r in c.store.recent()],
        errors=c.errors,
        pending=len(c.pending),
        queued=len(c.queue),
        retry=c.s["retry"],
        last=c.s["last_ok"],
    )


def check_plan(c, generation, stamp):
    def verify(history, local, issues):
        require(
            stamp == view(c, generation, (history, local, issues))["stamp"],
            "Данные изменились. Обновите список",
        )

    return verify
