"""Применение свежего плана после закрытия окна Orca под блокировкой исполнителя."""

from copy import deepcopy

from files import read, scan
from rules import same
from store import Store


def _fresh_session(client):
    return (
        client.online
        and client.h is not None
        and client.h.vault == client.vault == client.moon.vault
        and not client.dirty
        and client.loaded is not None
        and client.current()
        and 0 <= client.clock() - client.s["last_ok"] < 60
    )


def finish_pending(client):
    """Без сети. Завершение Orca и остановку фонового обмена подтверждает вызывающий код."""
    if not client.pending or not _fresh_session(client):
        return 0

    # Повторить планирование на отдельном экземпляре, сохраняя исходные подтверждения.
    # Изменившиеся файлы не должны стать новым «исходным» снимком перед заменой.
    marker = "installation.json" if client.root.name == ".orcavault" else ".ov-stage-b"
    if read(client.root / marker)["device"] != client.device:
        return 0
    stored = Store(client.root, client.vault)
    if stored.copies() or not same(stored.data, client.s):
        return 0
    probe = deepcopy(client, {id(client.h): client.h, id(client.moon): client.moon})
    disk, bad = scan(client.root, client.loaded, protected=probe.protected)
    # После прерывания родитель уже может быть записан под новым именем.
    # До переноса ссылок потомков проверяем обе копии и актуальность переименования.
    for job in probe.pending.values():
        src, dest = job["src"], job["dest"]
        if job["phase"] == "written" and src != dest:
            if src in bad or dest in bad or (src in disk and disk[src]["original"] != job["before"]):
                return 0
            if not probe._rename_ready(job, recovering=False):
                return 0
    probe.errors = {**client.errors, **bad}
    probe.stage(disk)
    if not same(probe.pending, client.pending) or not same(probe.links, client.links):
        return 0
    if not _fresh_session(client):
        return 0

    waiting = {pid for pid, job in client.pending.items() if job["phase"] != "verify"}
    if not waiting:
        return 0
    client.apply_closed()
    return sum(client.pending[pid]["phase"] == "verify" for pid in waiting)
