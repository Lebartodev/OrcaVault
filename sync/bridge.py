"""Снимок страницы и проверка подтверждённых действий."""

from client import RESELECT, label
from files import scan
from history import DELETED
from presets import digest, require
from rules import same


def plan_stamp(client, generation, history, local, issues):
    """Связать выбор с конкретными файлами и ревизиями, исключив часы, лог и статистику."""
    files = {k: (item["original"], item["base_dir"]) for k, item in local.items()}
    server = None
    if history:
        heads = {pid: [history.rows[ref]["checksum"] for ref in refs] for pid, refs in history.tips.items()}
        server = [heads, history.errors, history.gone, history.limit, history.cleanup_enabled]
    return digest(
        [
            generation,
            client.vault,
            files,
            issues,
            server,
            client.by_key(),
            client.errors,
            client.conflicts,
            client.missing,
            sorted(client.pending),
            [job["row"]["op"] for job in client.queue],
        ]
    )


def check_plan(client, generation, stamp):
    def verify(history, local, issues):
        current = plan_stamp(client, generation, history, local, issues)
        require(stamp == current, "Данные изменились. Обновите список")

    return verify


def row_state(client, pid, queued, error, local, remote):
    if pid in client.conflicts:
        return "conflict"
    if pid in client.missing:
        return "missing"
    if pid in queued:
        return "queued"
    if error and error != RESELECT:
        return "error"
    if pid in client.pending:
        return "pending"
    if client.h is None:
        return "unverified"
    if local and remote:
        return "same" if same(local, remote) else "different"
    return "local" if local else "remote"


def pending_action(job):
    if not job:
        return None
    if job["phase"] == "verify":
        return "planVerify"
    if job["phase"] == "written":
        return "planFinish"
    if job["data"] is None:
        return "planRemove"
    if job["dest"] != job["src"]:
        return "planRename"
    return "planUpdate" if job["before"] else "planNew"


def view(c, generation):
    history = c.h
    mismatches = {}
    local, issues = scan(c.root, mismatches=mismatches)
    stamp = plan_stamp(c, generation, history, local, issues)
    ids = c.by_key()
    queued = {job["row"]["pid"] for job in c.queue}
    remote, versions, trash, locked = {}, {}, [], set()
    if history:
        now = c.clock()
        for pid in history.tips:
            row = history.latest(pid)
            if pid in c.reviews or pid in c.conflicts:
                visible = history.versions(pid)
            else:
                visible = history.visible_versions(pid, now)
            if not visible:
                continue
            versions[pid] = visible
            if not row:
                continue
            if row["event"] in DELETED:
                trash.append(row)
                continue
            if row["dep"]:
                locked.add(row["dep"])
            k = c.links.get(pid, {}).get("key", label(row))
            try:
                remote[k] = (row, history.effective(row))
            except ValueError as exc:
                issues[k] = str(exc)

    targets = c.rename_targets(local, issues)
    rows = []
    for k in sorted(local.keys() | issues.keys() | ids.keys() | remote.keys()):
        pid = ids.get(k)
        disk = local.get(k, {})
        job = c.pending.get(pid)
        left = disk.get("payload")
        head, right = remote.get(k, ({}, None))
        error = c.errors.get(k) or issues.get(k)
        rows.append(
            dict(
                key=k,
                pid=pid,
                local=left,
                remote=right,
                locked=pid in locked,
                state=row_state(c, pid, queued, error, left, right),
                error=error,
                ref=head.get("op"),
                history=pid or head.get("pid"),
                missing=pid in c.missing,
                renameTarget=targets.get(pid),
                plan=pending_action(job),
                destination=job["dest"] if job and job["dest"] != k else None,
                at=max(head.get("at", 0), disk.get("modified", 0)) or None,
                version=head.get("depth"),
                **mismatches.get(k, {}),
            )
        )
    return dict(
        bound=True,
        online=c.online,
        hasInventory=history is not None,
        vault=c.vault[:8],
        generation=generation,
        stamp=stamp,
        dirty=c.dirty,
        rows=rows,
        offers=c.s["offers"],
        conflicts=c.conflicts,
        limit=history.limit if history else 25,
        supportsLimit=c.moon.supports_limit,
        versions=versions,
        trash=trash,
        log=[list(r) for r in c.store.recent()],
        errors=c.errors,
        pending=len(c.pending),
        queued=len(c.queue),
        retry=c.s["retry"],
        last=c.s["last_ok"],
    )
