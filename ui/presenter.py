"""Дополнение к снимку активного клиента. Сеть и диск остаются в исполнителе."""

import json
import time

from bridge import check_plan, view as engine_view
from files import read, scan, write, profile_path
from client import label
from history import DELETED, revision
from presets import FIELDS, SYSTEM, commands, require, uid
from rules import same
from transport import Offline, RemoteMoon


class Presence:
    """Метаданные устройств хранятся отдельно от графа ревизий."""

    def setup(self, name, device):
        self.name = name
        self.device = device
        self.devices, self.size, self.sent_at = {}, 0, 0

    def inventory(self):
        db = super().inventory()
        now = int(time.time())
        if now >= self.sent_at + 60:
            k = "device_" + uid(self.device())
            db[k] = dict(name=self.name, at=now)
            self.put(k, db[k])
            self.sent_at = now
        self.size = len(json.dumps(db, ensure_ascii=False, separators=(",", ":")).encode())
        self.devices = {uid(k[7:]): db.pop(k) for k in list(db) if k.startswith("device_")}
        require(
            all(
                isinstance(v, dict) and isinstance(v.get("name"), str) and type(v.get("at")) is int
                for v in self.devices.values()
            ),
            "Неверный ответ БД",
        )
        return db


class ConnectedMoon(Presence, RemoteMoon):
    def __init__(self, address, vault, device, **kwargs):
        super().__init__(address, vault, writable=True, **kwargs)
        self.setup(device[:8], lambda: device)


def view(c, generation, host):
    state = engine_view(c, generation)
    local, issues = scan(c.root)
    by_key = {row["key"]: row for row in state["rows"]}
    for k, row in by_key.items():
        pid = row["pid"]
        kind = k.split("/")[0]
        head = c.h.latest(row["history"]) if c.h else None
        # Не показывать ложное «Только на ПК» для спорных ветвей.
        queued = any(job["row"]["pid"] == pid for job in c.queue)
        error = c.errors.get(k) or issues.get(k)
        left, right = row["local"], row["remote"]
        status = (
            "conflict"
            if pid in c.conflicts
            else "missing"
            if row["missing"]
            else "queued"
            if queued
            else "error"
            if error
            else "pending"
            if pid in c.pending
            else "same"
            if same(left, right)
            else "different"
            if left and right
            else "local"
            if left
            else "remote"
        )
        payload = left or right or {}
        base, seen = {}, set()
        name = payload.get("inherits")
        while name and name not in seen:
            seen.add(name)
            parent = by_key.get(kind + "/" + name)
            if not parent:
                index = kind if name == SYSTEM[kind] else kind + "/" + name
                base = {**host.get("bases", {}).get(index, {}), **base}
                break
            ancestor = (parent["local"] if left else parent["remote"]) or {}
            base = {**ancestor, **base}
            name = ancestor.get("inherits")
        # Панель сравнивает только видимые поля и параметры, запрошенные у Host.
        base = {k: v for k, v in base.items() if k in payload or k in FIELDS[kind]}
        row["code"] = dict(local=list(commands(left)), remote=list(commands(right)))
        stamp = head["at"] if head else None
        if k in local:
            path = profile_path(c.root, k, local[k]["base_dir"])
            stamp = max(stamp or 0, int(path.stat().st_mtime))
        row.update(state=status, error=error, parent=base, version=head and head["depth"], at=stamp)
    state.update(
        devices=c.moon.devices,
        device=c.device,
        bytes=c.moon.size,
        address=c.moon.address,
        reviews=c.reviews,
        compact=getattr(c.moon, "can_compact", True),
        next=c.s["retry"] or (c.s["last_ok"] + 60 if c.s["last_ok"] else None),
    )
    return state


def transfer(c, req):
    """Подтверждённое направление для уже связанных копий."""
    pid = req["pid"]
    link, head = c.links[pid], c.h.latest(pid)
    k = link["key"]
    disk, bad = scan(c.root)
    require(
        head
        and head["payload"]
        and head["op"] == req["op"]
        and label(head) == k
        and k not in bad
        and k in disk
        and k not in c.errors
        and not any(j["row"]["pid"] == pid for j in c.queue)
        and c.pending.get(pid, {}).get("phase", "staged") == "staged",
        "Повторите сверку",
    )
    local = disk[k]["payload"]
    remote = c.h.effective(head)
    require(not head["dep"] or head["dep"] in c.links, "Нужен проверенный родитель")
    if req["action"] == "upload" and not same(local, remote):
        require(local.get("inherits") == remote.get("inherits"), "Нужен проверенный родитель")
        rev = revision(
            c.vault,
            pid,
            c.device,
            c.clock(),
            "save",
            head["kind"],
            local,
            [head],
            head["dep"],
            head["folder"],
        )
        c.queue_row(rev, local)
    else:
        # Не публиковать выбранную для замены локальную копию в capture().
        link.update(content=local, base=head)
    c.pending.pop(pid, None)
    c.log("Подтверждено · " + req["action"], k)
    c.commit()


def preferences(root, req):
    path = root / "appearance.json"
    if req["action"] == "prefs":
        require(
            req["lang"] in ("auto", "ru", "en") and req["theme"] in ("auto", "light", "dark"),
            "Проверьте язык и тему",
        )
        write(path, dict(lang=req["lang"], theme=req["theme"]))
    return read(path) if path.exists() else dict(lang="auto", theme="auto")


def execute(router, req, host):
    action = req["action"]
    if host.get("mismatch"):
        router.select(None, host["active"])
        if action == "connect":
            raise ValueError("Адрес не привязан или не совпадает с принтером")
    info = dict(
        prefs=preferences(router.root, req),
        language=host["language"],
        active=host["active"],
        slot=host["slot"],
    )
    if action == "connect":
        slot = req["slot"]
        require(
            slot in router.moons and (host["slot"] is None or slot == host["slot"]),
            "Адрес не совпадает с активным принтером",
        )
        if not isinstance(router.moons[slot], RemoteMoon):
            require(set(SYSTEM).issubset(host["systems"]), "Не подтверждены системные базы стенда")
        router.select(slot, host["active"])
        c = router.active
        c.host(host["systems"], host["dirty"], host["loaded"])
        router.host(host)
        c.cycle("connect")
    else:
        router.host(host)
        c = router.active
        if not c:
            return dict(bound=False, **info)
        if action == "manual":
            c.cycle()
        elif action not in ("status", "prefs"):
            require(c.current() and req["generation"] == router.generation, "Сменился принтер")
            if action != "dismiss":
                require(
                    c.online and req.get("confirmed") and not c.dirty,
                    "Проверьте связь, правки и подтверждение",
                )
                c.h = c.inventory()
                require(
                    req["stamp"] == engine_view(c, router.generation)["stamp"],
                    "Данные изменились. Обновите список",
                )
            if action == "enable":
                c.enroll(
                    req["keys"], req.get("choices"), verify=check_plan(c, router.generation, req["stamp"])
                )
            elif action == "review_code":
                c.approve_code(req["pid"], req["token"], True)
            elif action in ("upload", "download"):
                transfer(c, req)
            elif action == "remove_remote":
                pid = req["pid"]
                head = c.h.latest(pid)
                require(
                    pid not in c.links
                    and head
                    and head["payload"]
                    and head["op"] == req["op"]
                    and not c.dependents(pid, c.h),
                    "Отключение нужного родителя запрещено",
                )
                c.queue_row(
                    revision(
                        c.vault,
                        pid,
                        c.device,
                        c.clock(),
                        "detach",
                        head["kind"],
                        None,
                        [head],
                        folder=head["folder"],
                    )
                )
                c.commit()
            elif action in ("drop", "detach", "keep"):
                c.decide_remove(req["pids"], action, True, req["expected"])
            elif action == "rename":
                c.rename(req["pid"], req["name"], req["op"], True)
            elif action == "resolve":
                c.resolve(req["pid"], req["refs"], req["choices"])
            elif action == "restore":
                source = c.h.rows[req["op"]]
                k = label(source)
                require(
                    c.h.names.get(k.casefold(), req["pid"]) == req["pid"]
                    and c.by_key().get(k, req["pid"]) == req["pid"],
                    "Это имя занято",
                )
                c.h.effective(source)
                c.restore(req["pid"], req["op"], req["expected"], True)
            elif action == "limit":
                require(getattr(c.moon, "can_compact", True), "Очистка отключена")
                c.set_limit(req["limit"], True)
            elif action == "dismiss":
                c.s["offers"].pop(req["id"], None)
                c.commit()
            else:
                raise ValueError("Неизвестная команда")
            if action != "dismiss":
                c.cycle(action)
    require(c.current(), "Подключение сменилось")
    return dict(view(c, router.generation, host), **info)


def service(router, run):
    mail = router.root / "mail"
    for marker in sorted(mail.glob(run + "-*.ready")):
        envelope = read(marker.with_suffix(".in"))
        if "event" in envelope:
            if "active" in envelope:
                router.observed_event(marker.stem, envelope)
                marker.with_suffix(".switch").unlink(missing_ok=True)
            else:
                marker.with_suffix(".switch").unlink(missing_ok=True)
                router.event(marker.stem, envelope["event"], envelope["name"], envelope["mode"])
        else:
            try:
                reply = execute(router, envelope["request"], envelope["host"])
            except (ValueError, KeyError, TypeError, OSError, Offline) as exc:
                reply = dict(
                    error=str(exc) if type(exc) is ValueError else "Проверьте связь и данные стенда"
                )
            try:
                write(marker.with_suffix(".out"), reply)
            except (ValueError, RecursionError):
                write(marker.with_suffix(".out"), dict(error="Слишком большой или повреждённый снимок"))
            marker.with_suffix(".done").touch()
        marker.unlink()
        marker.with_suffix(".in").unlink(missing_ok=True)
