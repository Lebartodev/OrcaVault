"""Дополнение к снимку активного клиента. Сеть и диск остаются в исполнителе."""

import csv
import time

from bridge import check_plan
from bridge import view as engine_view
from client import RESELECT, label
from files import read, scan, write
from history import revision
from presets import FIELDS, commands, require, uid
from rules import same
from transport import MAX_INVENTORY_WRITE, Offline, RemoteMoon


class Presence:
    """Метаданные устройств хранятся отдельно от графа ревизий."""

    def setup(self, name, device):
        self.name = name
        self.device = device
        self.devices, self.sent_at = {}, 0

    def fetch_inventory(self):
        return super().inventory()

    def inventory(self):
        db = self.fetch_inventory()
        now = int(time.time())
        if now >= self.sent_at + 60:
            k = "device_" + uid(self.device())
            db[k] = dict(name=self.name, at=now)
            self.put(k, db[k])
            self.sent_at = now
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
    supports_limit = True

    def __init__(self, address, vault, device, **kwargs):
        super().__init__(address, vault, writable=True, **kwargs)
        self.setup(device[:8], lambda: device)


def profile_catalog(state, host):
    """Orca определяет состав локальной библиотеки. Диагностика на диске остаётся в клиенте."""
    loaded, hidden = host.get("loaded"), set(host.get("hidden", ()))
    compatible = host.get("compatible", {})
    catalog, ignored, bases = {}, set(), {}
    for row in state["rows"]:
        k = row["key"]
        local = row["local"] is not None and (loaded is None or k in loaded)
        remote_only = row["remote"] and not row["local"] and not row["error"]
        needs_action = row["missing"] or row["plan"] or row["state"] in ("queued", "conflict")
        # Скрытая, но загруженная база нужна для проверки зависимостей перед отправкой.
        if not needs_action and not remote_only and (not local or k in hidden):
            if local and not row["error"]:
                bases[k] = row
            if not row["pid"]:
                ignored.add(k)
            continue
        if not local or loaded is None:
            row["availability"] = "unknown"
        elif k.startswith("machine/"):
            row["availability"] = "activePrinter" if k == "machine/" + host["active"] else "otherPrinter"
        else:
            row["availability"] = {True: "compatible", False: "incompatible"}.get(
                compatible.get(k), "unknown"
            )
        catalog[k] = row
    names = {k.split("/", 1)[1] for k, row in catalog.items() if row["local"]}
    state["rows"] = list(catalog.values())
    state["dependencies"] = bases
    state["offers"] = {i: name for i, name in state["offers"].items() if name in names}
    state["errors"] = {k: v for k, v in state["errors"].items() if k not in ignored}
    state["log"] = [entry for entry in state["log"] if entry[2] not in ignored]
    return catalog | bases


def printer_limits(settings):
    """Orca сериализует списки через ; и заключает имена с пробелами в кавычки."""
    names = settings.get("compatible_printers") or []
    if isinstance(names, str):
        try:
            names = next(csv.reader([names], delimiter=";", escapechar="\\", strict=True))
        except csv.Error:
            return set(), "checkInOrca"
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return set(), "checkInOrca"
    targets = set(names) - {""}
    if not targets and settings.get("compatible_printers_condition"):
        return targets, "checkInOrca"
    if settings.get("compatible_prints") or settings.get("compatible_prints_condition"):
        return targets, "dependsOnPrint"
    return targets, "compatible"


def describe_profiles(state, host):
    by_key = profile_catalog(state, host)
    limits = {}
    for k, row in by_key.items():
        kind = k.split("/")[0]
        left, right = row["local"], row["remote"]
        payload = left or right or {}
        base, seen = {}, set()
        name = payload.get("inherits")
        while name and name not in seen:
            seen.add(name)
            parent = by_key.get(kind + "/" + name)
            if not parent:
                index = kind + "/" + name
                base = {**host.get("bases", {}).get(index, {}), **base}
                break
            ancestor = (parent["local"] if left else parent["remote"]) or {}
            base = {**ancestor, **base}
            name = ancestor.get("inherits")
        if kind != "machine" and left and k not in state["dependencies"]:
            limits[k] = printer_limits({**base, **host.get("criteria", {}).get(k, {}), **left})
        # Панель сравнивает только видимые поля и параметры, запрошенные у Host.
        base = {k: v for k, v in base.items() if k in payload or k in FIELDS[kind]}
        row["code"] = dict(local=list(commands(left)), remote=list(commands(right)))
        row["parent"] = base
    # Ветка другого принтера содержит только ссылки на локальные строки, без данных хранилища.
    state["previews"] = {}
    for row in state["rows"]:
        if row["availability"] == "otherPrinter":
            machine = row["local"]
            names = {machine["name"], machine.get("inherits")}
            state["previews"][row["key"]] = {
                k: status for k, (targets, status) in limits.items() if not targets or targets & names
            }


def local_view(root, host):
    """Просмотр без подключения. Копии, очередь и история предыдущего принтера сюда не попадают."""
    files, issues = scan(root, host["loaded"])
    rows = [
        dict(
            key=k,
            local=f["payload"],
            remote=None,
            error=None,
            pid=None,
            state="local",
            missing=False,
            plan=None,
        )
        for k, f in files.items()
        if k not in issues
    ]
    state = dict(rows=rows, offers={}, errors={}, log=[])
    describe_profiles(state, host)
    return state


def view(c, generation, host):
    state = engine_view(c, generation)
    state["conflicts"] = {
        pid: dict(item, mine=item.get("session") == host.get("session")) if "session" in item else item
        for pid, item in c.conflicts.items()
    }
    describe_profiles(state, host)
    state.update(
        devices=c.moon.devices,
        device=c.device,
        bytes=c.moon.inventory_bytes,
        writeLimit=MAX_INVENTORY_WRITE if isinstance(c.moon, RemoteMoon) else None,
        address=c.moon.address,
        reviews=c.reviews,
        compact=c.moon.can_compact or bool(c.h and c.h.cleanup_enabled),
        next=c.s["retry"] or (c.s["last_ok"] + 60 if c.s["last_ok"] else None),
    )
    return state


def transfer(c, req, disk, bad):
    """Подтверждённое направление для уже связанных копий."""
    pid = req["pid"]
    link, head = c.links[pid], c.h.latest(pid)
    k = link["key"]
    require(
        head
        and head["payload"]
        and head["op"] == req["op"]
        and (label(head) == k or (req["action"] == "download" and head["kind"] == k.split("/")[0]))
        and k not in bad
        and k in disk
        and c.errors.get(k) in (None, RESELECT)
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
        link.pop("replace", None)
    else:
        link["replace"] = disk[k]["original"]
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


def connect(router, req, host):
    """Проверить привязку до первой синхронизации с выбранным принтером."""
    slot = req["slot"]
    mode = req.get("mode", "orca")
    require(
        slot in router.moons and (slot == host["slot"] or (mode == "manual" and not host["slot"])),
        "Адрес не совпадает с активным принтером",
    )
    if not isinstance(router.moons[slot], RemoteMoon):
        require(
            FIELDS.keys() <= {k.partition("/")[0] for k in host["systems"]},
            "Не подтверждены системные базы стенда",
        )
    router.select(slot, host["active"], mode=mode, detected=host.get("address", ""))
    client = router.active
    client.host(host["systems"], host["dirty"], host["loaded"])
    router.host(host)
    client.cycle("connect")
    return client


def change_profile(c, req, local, issues):
    """Исполнить одну команду по проверенному снимку."""
    match req["action"]:
        case "review_code":
            c.approve_code(req["pid"], req["token"], True)
        case "upload" | "download":
            transfer(c, req, local, issues)
        case "remove_remote":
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
        case "drop" | "detach" | "keep":
            c.decide_remove(req["pids"], req["action"], True, req["expected"])
        case "link_rename":
            c.link_rename(req["pid"], req["target"], req["op"], local, issues)
        case "rename":
            c.rename(req["pid"], req["name"], req["op"], True)
        case "resolve":
            c.resolve(req["pid"], req["refs"], req["choices"])
        case "restore":
            c.restore(req["pid"], req["op"], req["expected"], True)
        case "limit":
            c.set_limit(req["limit"], True, cleanup=req.get("cleanup") is True)
        case _:
            raise ValueError("Неизвестная команда")


def apply_request(client, generation, req):
    action = req["action"]
    require(client.current() and req["generation"] == generation, "Сменился принтер")
    if action == "dismiss":
        client.s["offers"].pop(req["id"], None)
        client.commit()
        return
    require(
        client.online and req.get("confirmed") and not client.dirty,
        "Проверьте связь, правки и подтверждение",
    )
    verify = check_plan(client, generation, req["stamp"])
    if action in ("enable", "selection"):
        detach = req["detach"] if action == "selection" else None
        client.enroll(req["keys"], req.get("choices"), verify=verify, detach=detach)
    else:
        history = client.inventory()
        local, issues = scan(client.root)
        verify(history, local, issues)
        client.h = history
        change_profile(client, req, local, issues)
    client.cycle(action)


def execute(router, req, host):
    action = req["action"]
    if host.get("mismatch"):
        router.select(None, host["active"])
        require(action != "connect", "Адрес не привязан или не совпадает с принтером")
    info = dict(
        prefs=preferences(router.root, req),
        language=host["language"],
        active=host["active"],
        slot=host["slot"],
    )
    if action == "connect":
        client = connect(router, req, host)
    else:
        router.host(host)
        client = router.active
        if not client:
            if host.get("accounts") and host.get("loaded"):
                info.update(local_view(router.root, host))
            return dict(bound=False, **info)
        if action == "manual":
            client.cycle()
        elif action not in ("status", "prefs"):
            apply_request(client, router.generation, req)
    require(client and client.current(), "Подключение сменилось")
    return dict(view(client, router.generation, host), **info)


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
                reply = dict(error=str(exc) if type(exc) is ValueError else "Проверьте связь и данные стенда")
            try:
                # История и обе копии профиля могут вместе превышать лимит одного файла.
                write(marker.with_suffix(".out"), reply, max_bytes=64 * 1024 * 1024)
            except (ValueError, RecursionError):
                write(marker.with_suffix(".out"), dict(error="Слишком большой или повреждённый снимок"))
            marker.with_suffix(".done").touch()
        marker.unlink()
        marker.with_suffix(".in").unlink(missing_ok=True)
