"""Один исполнитель на клиент. Сеть и диск вызываются только за пределами Host Orca."""

import time
from http.client import HTTPException
from uuid import uuid4

from files import checked, profile_path, read, scan, write
from history import DELETED, LIMITS, History, check, cleanup, revision
from presets import (
    IDS,
    SYSTEM,
    commands,
    digest,
    key,
    private_field,
    public,
    require,
    system_parent,
)
from rules import merge, order, same
from store import QUIET_CHECK, Store
from transport import Offline

RESELECT = "Файл изменился. Выберите копию заново"
CONNECTION_CHANGED = "Подключение сменилось"


def label(row):
    return key(row["kind"], row["name"])


def renamed(kind, data, name):
    payload = dict(data, name=name)
    field = IDS[kind]
    if field in payload:
        payload[field] = [name] if isinstance(payload[field], list) else name
    return payload


def protected_parent(job, protected):
    name = job["src"]
    return name.casefold() in protected or name.split("/")[0] in protected


def dependencies(entries, systems):
    graph = {}
    for k, item in entries.items():
        kind = k.split("/")[0]
        parent = item["payload"].get("inherits", "")
        if system_parent(kind, parent, systems):
            graph[k] = []
        elif parent == SYSTEM[kind]:
            graph[k] = ["system/" + kind]
        else:
            graph[k] = [key(kind, parent)]
    return graph


class Client:
    def __init__(self, root, moon, clock=time.time, hit=lambda _: None, current=lambda: True):
        self.root, self.moon = root, moon
        self.vault, self.clock, self.hit, self.current = moon.vault, clock, hit, current
        marker = "installation.json" if root.name == ".orcavault" else ".ov-stage-b"
        self.device = read(root / marker)["device"]
        self.store = Store(root, self.vault)
        self.s = self.store.data
        self.links, self.queue, self.pending = self.s["links"], self.s["queue"], self.s["pending"]
        self._upgrade_downloads()
        self.h = None
        self.errors, self.conflicts, self.missing = {}, {}, {}
        self.reviews = {}
        self.protected = set()
        self.approved = self.s.setdefault("approved_code", {})
        self.drop_checks = self.s.setdefault("drop_checks", {})
        self.dirty = False
        self.loaded = None
        self.online = False

    def _upgrade_downloads(self):
        """В 0.5.1 локальная копия до принудительной замены хранилась как общая база."""
        for pid, job in self.pending.items():
            link = self.links[pid]
            if job["phase"] != "staged" or not job["data"] or not job["before"] or "replace" in link:
                continue
            if same(link["base"], job["row"]) and not same(link["content"], job["data"]):
                link["replace"] = job["before"]

    def host(self, systems, dirty=False, loaded=None):
        self.s["systems"] = list(systems)
        self.dirty, self.loaded = dirty, loaded
        if self.root.name == ".orcavault" and loaded is not None:
            self.s["last_loaded"] = loaded.copy()

    def log(self, event, subject="", notice=False):
        self._logged = True
        self.store.log(self.clock(), event, subject, notice)

    def commit(self, step=None):
        self.store.commit(self.hit)
        if step:
            self.hit(step)

    def issue(self, subject, message, *, repeat=False):
        self.errors[subject] = message
        if repeat or self.s["problems"].get(subject) != message:
            self.log("Ошибка · " + message, subject, True)

    def inventory(self):
        require(self.current(), CONNECTION_CHANGED)
        db = self.moon.inventory()
        require(self.current(), CONNECTION_CHANGED)
        return self.history(db)

    def history(self, db):
        h = History(db, self.vault)
        if not self.moon.can_compact:
            for pid, link in self.links.items():
                base = link["base"]
                if base and (not h.confirms(base) or pid in h.gone):
                    h.errors[pid] = "Сервер не подтвердил общую ревизию"
        return h

    def by_key(self):
        return {v["key"]: pid for pid, v in self.links.items()}

    def offer(self, event_id, name):
        if event_id in self.s["seen"]:
            return
        self.s["seen"].append(event_id)
        self.s["offers"][event_id] = name
        self.log("Добавить новый профиль?", name, True)
        self.commit()

    def clear_offer(self, k):
        for event_id, name in list(self.s["offers"].items()):
            if k.split("/")[1] == name:
                del self.s["offers"][event_id]

    def queue_row(self, row, saved=None, *, source=None):
        job = dict(row=row, saved=saved, attempts=0, status="waiting")
        if source:
            job["source"] = source
        self.queue.append(job)
        self.log("В очереди · " + row["event"], label(row))

    @staticmethod
    def _entries(h, local, choices):
        """Подставить выбранные серверные копии до расчёта зависимостей."""
        entries = local.copy()
        for pid in h.tips:
            row = h.latest(pid)
            if not row or not row["payload"]:
                continue
            name = label(row)
            if name in local and choices.get(name) != "remote":
                continue
            try:
                entries[name] = dict(payload=h.effective(row))
            except ValueError:
                continue
        return entries

    def _new_link(self, h, k, disk, choice, parents):
        pid = h.names.get(k.casefold()) or uuid4().hex
        require(pid not in self.links and pid not in h.errors, "Конфликт имён или UUID")
        row = h.latest(pid)
        if pid in h.tips:
            require(row and label(row) == k, "Сначала разрешите неоднозначность на другом клиенте")
        if row and not disk:
            require(not row["dep"] or parents, "Нужен проверенный родитель")
        effective = h.effective(row) if row else None
        if row and disk and not same(disk["payload"], effective):
            require(choice in ("local", "remote"), "Выберите копию на ПК или сервере")
        if row and disk:
            require(row["folder"] == disk["base_dir"], "Различаются каталоги профилей")
        folder = disk["base_dir"] if disk else row["folder"]
        link = dict(key=k, base=row, content=effective, folder=folder, fresh=not disk)
        if row and disk and choice == "remote":
            link["replace"] = disk["original"]
        return pid, link

    def enroll(self, keys, choices=None, *, verify=None, detach=None):
        """Проверить весь выбор по одному снимку до изменения связей и очереди."""
        h = self.inventory()
        local, bad = scan(self.root)
        if verify:
            verify(h, local, bad)
        choices = choices or {}
        entries = self._entries(h, local, choices)
        graph = dependencies(entries, self.s["systems"])
        seq, errors = order(graph, keys)
        require(not errors and (seq or detach), "Проверьте родителей и системные базы")
        ids = self.by_key()
        if detach:
            require(verify and isinstance(detach, dict), "Нужно подтверждение")
            require(not any(ids.get(k) in detach for k in seq), "Отключение нужного родителя запрещено")
        planned = {}
        for k in seq:
            require(k not in bad, "Проверьте файл и его загрузку в Orca")
            if self.root.name == ".orcavault" and k in local:
                require(
                    self.loaded is not None and self.loaded.get(k) == local[k]["base_dir"],
                    "Проверьте файл и его загрузку в Orca",
                )
            if k in ids:
                continue
            pid, link = self._new_link(h, k, local.get(k), choices.get(k), graph[k])
            require(pid not in planned, "Конфликт имён или UUID")
            planned[pid] = link
        if detach:
            self._prepare_removal(h, local, bad, list(detach), "detach", detach)
        for pid, link in planned.items():
            self.links[pid] = link
            if pid in self.s["hidden"]:
                self.s["hidden"].remove(pid)
            self.clear_offer(link["key"])
            self.log("Включён обмен", link["key"])
        self.commit("outbox_commit" if detach else None)

    def _parent_id(self, name, local, ids):
        # Родитель может лежать и рядом с потомком. Проверяем его привязку и исходный каталог.
        pid = ids.get(name)
        if not pid or name not in local or name in self.errors:
            return None
        return pid if local[name]["base_dir"] == self.links[pid]["folder"] else None

    def _capture_one(self, k, parent, local, ids, latest):
        pid = ids[k]
        link = self.links[pid]
        disk = local[k]
        if link["fresh"]:
            if pid not in self.pending:
                self.issue(k, "Локальная копия появилась до установки")
            return
        # Явное скачивание не превращает отвергнутую копию в новую общую базу.
        if "replace" in link:
            return
        before = latest["saved"] if latest and latest["saved"] else link["content"]
        if same(before, disk["payload"]):
            return
        dep = self._parent_id(parent, local, ids) if parent else None
        if parent and not dep:
            self.issue(k, "Нужен проверенный родитель")
            return
        if latest and not latest["saved"]:
            self.issue(k, "Изменение во время подтверждения")
            return
        self.pending.pop(pid, None)
        old = latest["row"] if latest else link["base"]
        row = revision(
            self.vault,
            pid,
            self.device,
            self.clock(),
            "save",
            k.split("/")[0],
            disk["payload"],
            [old] if old else [],
            dep,
            disk["base_dir"],
        )
        self.queue_row(row, disk["payload"])

    def _capture_windows(self, ids, local, last):
        captured = set()
        for number, item in self.store.copies():
            k, pid = item["key"], item["pid"]
            if ids.get(k) != pid:
                continue
            link = self.links[pid]
            if item.get("normalize"):
                # Подтверждение Host относится только к одной версии и одному файлу.
                # Не публикуем локальную копию поверх более свежей серверной.
                if (
                    link.get("other_window")
                    and link["base"] and link["base"]["op"] == item["origin"]
                    and pid not in last
                    and pid not in self.pending
                    and "replace" not in link
                    and item["folder"] == local.get(k, {}).get("base_dir")
                    and same(link["content"], item["before"])
                    and same(local.get(k, {}).get("payload"), item["payload"])
                ):
                    link["content"] = item["payload"]
                    link.pop("other_window")
                    captured.add(k)
                self.store.consumed.append((number,))
                continue
            captured.add(k)
            if item["payload"] is None:
                link["other_window"] = True
                self.store.consumed.append((number,))
                continue
            latest = last.get(pid)
            if k in self.errors or "replace" in link or link["fresh"] or (latest and not latest["saved"]):
                self.issue(k, "Проверьте локальные изменения")
                continue
            kind = k.split("/")[0]
            payload = public(kind, item["payload"])
            before = public(kind, item["before"])
            require(payload["name"] == before["name"] == k.split("/")[1], "Проверьте локальные изменения")
            parent = payload.get("inherits", "")
            dep = None
            if not system_parent(kind, parent, self.s["systems"]):
                dep = self._parent_id(key(kind, parent), local, ids)
                if not dep:
                    self.issue(k, "Нужен проверенный родитель")
                    continue
            old = latest["row"] if latest else link["base"]
            if not old or old["folder"] != item["folder"]:
                self.issue(k, "Проверьте локальные изменения")
                continue
            if not same(old["payload"], payload):
                row = revision(
                    self.vault,
                    pid,
                    self.device,
                    self.clock(),
                    "save",
                    kind,
                    payload,
                    [old],
                    dep,
                    item["folder"],
                )
                self.queue_row(row, payload)
                last[pid] = self.queue[-1]
                last[pid].update(before=before, session=item["session"], origin=item.get("origin"))
                self.pending.pop(pid, None)
            if same(local.get(k, {}).get("payload"), payload):
                link.pop("other_window", None)
            else:
                # Не считать чужой JSON следующим сохранением при очередной сверке.
                link["other_window"] = True
            self.store.consumed.append((number,))
        return captured

    def capture(self):
        """Сначала записываем снимок и предка локально. Здесь нет сети."""
        loaded = self.s.get("last_loaded", {}) if self.root.name == ".orcavault" else None
        self.protected.clear()
        local, errors = scan(self.root, loaded, protected=self.protected)
        for k, message in errors.items():
            self.issue(k, message)
        ids = {
            k: pid
            for k, pid in self.by_key().items()
            if self.pending.get(pid, {}).get("phase") not in ("written", "verify")
        }
        graph = dependencies(local, self.s["systems"])
        seq, blocked = order(graph, [k for k in ids if k in local])
        self.missing = {}
        for k, pid in ids.items():
            link = self.links[pid]
            if k in blocked:
                self.issue(k, blocked[k])
            elif k not in local and k not in errors and not link["fresh"]:
                self.missing[pid] = k
                self.issue(k, "Профиль исчез. Требуется решение")
        last = {j["row"]["pid"]: j for j in self.queue}
        captured = self._capture_windows(ids, local, last)
        shared = self.root.name == ".orcavault" and len(list(self.root.glob("session-*.lock"))) > 1
        for k in seq:
            if k not in ids or k in self.errors:
                continue
            pid = ids[k]
            latest = last.get(pid)
            link = self.links[pid]
            if link.get("other_window") and not latest:
                if same(local[k]["payload"], link["content"]):
                    link.pop("other_window")
                else:
                    self.issue(k, "Не удалось сверить копию профиля")
                continue
            if k in captured or (latest and "before" in latest):
                continue
            if shared and link["base"] and not latest:
                # Содержимое общего JSON ещё не указывает, в каком окне его сохранили.
                continue
            parent = graph[k][0] if graph[k] else None
            self._capture_one(k, parent, local, ids, last.get(pid))
        self.commit("outbox_commit" if self.queue else None)
        return local

    def _post(self, job):
        """Зафиксировать попытку до POST и проверить ответ до снятия с очереди."""
        row = job["row"]
        op = row["op"]
        job["attempts"] += 1
        job["status"] = "sending"
        self.commit("before_post")
        require(self.current(), CONNECTION_CHANGED)
        self.moon.request("POST", op, row)
        self.hit("post_returned")
        require(self.current(), CONNECTION_CHANGED)
        require(same(self.moon.request("GET", op), row), "Не совпала ревизия")
        self.hit("read_back")

    def _validate_post(self, row, history):
        pid = row["pid"]
        require(all(p in history.graph.get(pid, {}) for p in row["parents"]), "Отсутствует предок")
        if row["dep"]:
            parent = history.latest(row["dep"])
            require(parent and parent["payload"], "Родитель пока недоступен")
        require(history.names.get(label(row).casefold(), pid) == pid, "Совпадение имени без общей базы")
        if row["event"] in DELETED:
            require(not self.dependents(pid, history), "Родитель ещё используется")
        require(self.moon.reserve_revision(row), "Не хватает места для новой версии")

    @staticmethod
    def _stale(job, history):
        if "before" not in job:
            return False
        row = job["row"]
        head = history.latest(row["pid"])
        return (
            not head
            or row["parents"] != [head["op"]]
            or job.get("origin") not in (None, head["op"])
            or not same(job["before"], history.effective(head))
        )

    def _publish_one(self, job, db):
        row = job["row"]
        pid, op = row["pid"], row["op"]
        history = self.history(db)
        if pid in history.errors:
            self.issue(label(row), history.errors[pid])
            return
        try:
            check(row, self.vault, op)
        except (ValueError, KeyError, TypeError):
            self.issue(label(row), "Проверьте сохранённую операцию")
            return

        link = self.links.get(pid)
        detached = link and history.detached_since(pid, link["base"])
        if pid in history.gone or (detached and row["event"] != "restore"):
            self.issue(label(row), "Обмен прекращён. Изменения остались на ПК")
            self.unlink(pid)
            self.commit()
            return
        if op in history.cut and history.cleanup_enabled:
            require(history.confirms(row), "Содержимое операции изменилось")
        elif op in db:
            # Ответ мог потеряться. Новые локальные ошибки не отменяют уже принятый POST.
            require(same(db[op], row), "Содержимое операции изменилось")
        elif op in history.cut:
            self.issue(label(row), "Операция уже вышла за лимит истории")
            self.queue.remove(job)
            self.commit()
            return
        else:
            if self._stale(job, history):
                return
            if row["event"] == "restore":
                # После подтверждения могли измениться срок, доступные версии или предки.
                try:
                    expected = row["parents"][0] if len(row["parents"]) == 1 else None
                    source = history.restore_source(pid, job.get("source"), expected, self.clock())
                    require(
                        source
                        and all(same(source[k], row[k]) for k in ("kind", "folder", "payload", "dep")),
                        "Проверьте версию и подтвердите",
                    )
                    history.check_inheritance(row)
                except ValueError as exc:
                    self.issue(label(row), str(exc))
                    self.queue.remove(job)
                    self.commit()
                    return
            if link and link["key"] in self.errors and pid not in self.missing:
                return
            try:
                self._validate_post(row, history)
            except ValueError as exc:
                self.issue(label(row), str(exc))
                return
            self._post(job)
            db[op] = row

        self.queue.remove(job)
        if job["saved"] and link:
            link.update(base=row, content=job["saved"])
        self.log("Записано · " + row["event"], label(row))
        self.commit("ack_commit")

    def publish(self):
        if not self.queue:
            return
        with self.moon.guard():
            db = self.moon.inventory()
            waiting = set()
            for job in self.queue.copy():
                require(self.current(), CONNECTION_CHANGED)
                pid = job["row"]["pid"]
                if job in self.queue and pid not in waiting:
                    self._publish_one(job, db)
                    if job in self.queue:
                        waiting.add(pid)

    def unlink(self, pid):
        self.queue[:] = [job for job in self.queue if job["row"]["pid"] != pid]
        self.drop_checks.pop(pid, None)
        self.approved.pop(pid, None)
        self.reviews.pop(pid, None)
        self.links.pop(pid, None)
        self.pending.pop(pid, None)
        self.missing.pop(pid, None)
        if pid not in self.s["hidden"]:
            self.s["hidden"].append(pid)

    def dependents(self, pid, h):
        return {other for other, refs in h.tips.items() if any(h.rows[ref]["dep"] == pid for ref in refs)}

    def decide_remove(self, pids, action, confirmed=False, expected=None):
        require(confirmed and action in {"detach", "keep", "drop"} and pids, "Нужно подтверждение")
        h = self.inventory()
        local, bad = scan(self.root)
        self._prepare_removal(h, local, bad, pids, action, expected)
        self.commit("outbox_commit" if action != "keep" else None)

    def _prepare_removal(self, h, local, bad, pids, action, expected):
        rows = []
        for pid in pids:
            link, row = self.links[pid], h.latest(pid)
            k = link["key"]
            require(
                not self.dirty and k not in bad and not any(j["row"]["pid"] == pid for j in self.queue),
                "Есть правки или незавершённая отправка",
            )
            if action != "detach":
                require(k not in local, "Профиль всё ещё на ПК")
            if action != "keep":
                require(
                    row
                    and row["payload"]
                    and link["base"]
                    and row["op"] == link["base"]["op"]
                    and (expected is None or expected.get(pid) == row["op"]),
                    "Повторите сверку",
                )
                require(not (self.dependents(pid, h) - set(pids)), "Отключение нужного родителя запрещено")
                rows.append(row)
        if action == "keep":
            for pid in pids:
                self.log("Оставлено на сервере", self.links[pid]["key"])
                self.unlink(pid)
        else:
            selected = {row["pid"]: row for row in rows}
            seq, blocked = order(
                {p: [r["dep"]] if r["dep"] in selected else [] for p, r in selected.items()}, list(selected)
            )
            require(not blocked, "Цикл наследования")
            for p in reversed(seq):
                row = selected[p]
                self.queue_row(
                    revision(
                        self.vault,
                        row["pid"],
                        self.device,
                        self.clock(),
                        action,
                        row["kind"],
                        None,
                        [row],
                        folder=row["folder"],
                    )
                )

    def rename_targets(self, local, bad):
        """Только однозначные пары обычных профилей с неизменными параметрами."""
        h = self.h
        if not self.missing or not self.online or not h or h.errors or self.queue or not self.loaded:
            return {}

        def signature(kind, payload):
            return kind, digest(renamed(kind, payload, ""))

        occupied = h.names.keys() | {k.casefold() for k in self.by_key()}
        copies, sources = {}, {}
        for k, item in local.items():
            if k in bad or k.casefold() in occupied or item["base_dir"] or self.loaded.get(k) is not False:
                continue
            kind = k.split("/")[0]
            copies.setdefault(signature(kind, item["payload"]), []).append(k)
        for pid, k in self.missing.items():
            head = h.latest(pid)
            link = self.links[pid]
            if (
                k in local
                or k in bad
                or k in self.loaded
                or pid in self.pending
                or not head
                or not head["payload"]
                or head["folder"]
                or "replace" in link
                or not same(head, link["base"])
                or not same(head["payload"], link["content"])
                or self.dependents(pid, h)
            ):
                continue
            sources.setdefault(signature(head["kind"], head["payload"]), []).append(pid)
        return {
            ids[0]: copies[sig][0]
            for sig, ids in sources.items()
            if len(ids) == 1 and len(copies.get(sig, [])) == 1
        }

    def link_rename(self, pid, target, expected, local, bad):
        """Подтверждённое переименование в Orca. Сам локальный файл уже на месте."""
        require(
            pid in self.missing and target and self.rename_targets(local, bad).get(pid) == target,
            "Обновите список перед переименованием",
        )
        head = self.h.latest(pid)
        require(head["op"] == expected, "Обновите список перед переименованием")
        payload = local[target]["payload"]
        row = revision(
            self.vault, pid, self.device, self.clock(), "rename", head["kind"], payload, [head], head["dep"]
        )
        self.links[pid]["key"] = target
        self.clear_offer(target)
        self.queue_row(row, payload)
        self.commit("outbox_commit")

    def rename(self, pid, name, expected, confirmed=False):
        require(confirmed and not self.dirty, "Подтвердите переименование")
        h = self.inventory()
        row = h.latest(pid)
        link = self.links[pid]
        require(
            row and row["op"] == expected == link["base"]["op"] and not self.queue,
            "Обновите список перед переименованием",
        )
        kind = row["kind"]
        new = key(kind, name)
        local, bad = scan(self.root)
        require(
            new.casefold() not in h.names and new.casefold() not in {k.casefold() for k in local | bad},
            "Это имя занято",
        )
        require(
            same(local.get(link["key"], {}).get("payload"), link["content"])
            and all(
                k in self.by_key()
                for k, rec in local.items()
                if k.startswith(kind + "/") and rec["payload"].get("inherits") == row["name"]
            ),
            "Проверьте зависимые профили и локальные правки",
        )
        payload = renamed(kind, row["payload"], name)
        self.queue_row(
            revision(
                self.vault,
                pid,
                self.device,
                self.clock(),
                "rename",
                kind,
                payload,
                [row],
                row["dep"],
                row["folder"],
            )
        )
        self.commit("outbox_commit")

    def _window_review(self, job, h):
        pid = job["row"]["pid"]
        head = h.latest(pid)
        if not head or not head["payload"] or label(head) != label(job["row"]):
            self.issue(label(job["row"]), "Ветки изменились. Сравните снова")
            return
        before, ours, theirs = job["before"], job["row"]["payload"], h.effective(head)
        result, fields = merge(before, ours, theirs)
        self.conflicts[pid] = dict(
            refs=[job["row"]["op"], head["op"]],
            fields=fields,
            before=before,
            ours=ours,
            theirs=theirs,
            result=result,
            session=job["session"],
        )

    def resolve(self, pid, refs, choices):
        h = self.inventory()
        job = next((j for j in self.queue if j["row"]["pid"] == pid), None)
        if job and "before" in job:
            old, head = job["row"], h.latest(pid)
            require(
                head and head["payload"] and label(head) == label(old) and refs == [old["op"], head["op"]],
                "Ветки изменились. Сравните снова",
            )
            theirs = h.effective(head)
            payload, fields = merge(job["before"], old["payload"], theirs, choices)
            require(not fields and not self.dirty, "Выберите каждое спорное поле")
            require(
                payload.get("inherits") == theirs.get("inherits") and old["dep"] == head["dep"],
                "Нужен проверенный родитель",
            )
            row = revision(
                self.vault,
                pid,
                self.device,
                self.clock(),
                "save",
                old["kind"],
                payload,
                [head],
                head["dep"],
                head["folder"],
            )
            job.update(row=row, before=theirs, origin=head["op"], attempts=0, status="waiting")
            self.commit("outbox_commit")
            return
        require(h.tips.get(pid) == refs and len(refs) >= 2, "Ветки изменились. Сравните снова")
        row, conflict = h.combine(pid, choices)
        require(not conflict and not self.dirty, "Выберите каждое спорное поле")
        if pid in self.missing and row["payload"]:
            self.links[pid]["fresh"] = True
        self.queue_row(row)
        self.commit("outbox_commit")

    def restore(self, pid, op, expected, confirmed=False):
        h = self.inventory()
        source = h.restore_source(pid, op, expected, self.clock())
        require(
            confirmed and not self.dirty and source and pid not in self.reviews,
            "Проверьте версию и подтвердите",
        )
        k = label(source)
        require(
            h.names.get(k.casefold(), pid) == pid and self.by_key().get(k, pid) == pid, "Это имя занято"
        )
        h.check_inheritance(source)
        self.queue_row(
            revision(
                self.vault,
                pid,
                self.device,
                self.clock(),
                "restore",
                source["kind"],
                source["payload"],
                [h.latest(pid)],
                source["dep"],
                source["folder"],
            ),
            source=op,
        )
        self.commit("outbox_commit")

    def set_limit(self, limit, confirmed=False, *, cleanup=False):
        require(confirmed and type(limit) is int and limit in LIMITS, "Подтвердите лимит")
        require(self.moon.supports_limit, "Очистка отключена")
        with self.moon.guard():
            h = self.inventory()
            if (cleanup or h.cleanup_enabled) and not self.moon.can_compact:
                self.moon.put_limit(limit, cleanup=True)
            else:
                self.moon.put_limit(limit)
        self.log("Лимит истории", str(limit))
        self.commit()

    def reconcile(self):
        for _ in range(16):
            h = self.inventory()
            self.h = h
            self.conflicts.clear()
            for pid, reason in h.errors.items():
                self.issue(self.links.get(pid, {}).get("key", pid), reason)
            merged = False
            for pid, refs in h.tips.items():
                if len(refs) < 2 or pid not in self.links or pid in h.errors:
                    continue
                if any(job["row"]["pid"] == pid for job in self.queue):
                    continue
                try:
                    row, conflict = h.combine(pid)
                    if conflict:
                        self.conflicts[pid] = conflict
                        self.issue(self.links[pid]["key"], "Нужно разрешить конфликт")
                    else:
                        self.queue_row(row)
                        merged = True
                except ValueError:
                    self.issue(self.links[pid]["key"], "Проверьте поля после слияния")
            if not merged:
                seen = set()
                for job in self.queue:
                    pid = job["row"]["pid"]
                    if pid not in seen and pid not in h.errors and self._stale(job, h):
                        self._window_review(job, h)
                    seen.add(pid)
                return
            self.commit("merge_commit")
            self.publish()
            if self.queue:
                return
        raise ValueError("Слишком много одновременных ветвей")

    def code_review(self, row, local, h):
        """Сравнить команды с учётом переопределений от базы до листа."""
        disk = local.get(self.links[row["pid"]]["key"])
        before, after, seen, refs = {}, {}, set(), []
        record, old_base = disk, ""
        while record:
            refs.append(record["original"])
            payload = record["payload"]
            before = {**commands(payload), **before}
            old_base = payload.get("inherits", "")
            if system_parent(row["kind"], old_base, self.s["systems"]):
                break
            require(old_base not in seen, "Цикл наследования")
            seen.add(old_base)
            record = local.get(key(row["kind"], old_base))
            require(record, "Нужен проверенный родитель")
        current = row
        seen.clear()
        while True:
            require(
                current and current["payload"] and current["pid"] not in seen, "Нужен проверенный родитель"
            )
            seen.add(current["pid"])
            refs.append(current["checksum"])
            after = {**commands(current["payload"]), **after}
            if not current["dep"]:
                break
            current = h.latest(current["dep"])
        new_base = current["payload"].get("inherits", "")
        if disk and old_base != new_base:
            before["inherits"], after["inherits"] = old_base, new_base
        if same(before, after):
            return None
        token = digest([self.vault, refs])
        return dict(token=token, before=before, after=after, name=row["name"], op=row["op"])

    def approve_code(self, pid, token, confirmed=False):
        require(
            confirmed and not self.dirty and pid in self.links and pid in self.reviews,
            "Нужно подтверждение",
        )
        h = self.inventory()
        row = h.latest(pid)
        local, bad = scan(self.root)
        k = self.links[pid]["key"]
        review = self.code_review(row, local, h) if row and row["payload"] else None
        require(
            review and k not in bad and review == self.reviews[pid] and review["token"] == token,
            "Данные изменились. Обновите список",
        )
        self.approved[pid] = token
        self.log("G-code проверен", k)
        self.commit()

    def _deletions(self, local, previous):
        """Отключить обмен или запланировать удаление только неизменённого файла."""
        h = self.h
        deleting = set()
        for pid, link in list(self.links.items()):
            if pid in h.errors:
                continue
            row = h.latest(pid)
            mode = h.gone.get(pid) or (row or {}).get("event")
            if h.detached_since(pid, link["base"]):
                mode = "detach"
            if mode not in DELETED:
                if row:
                    self.drop_checks.pop(pid, None)
                continue
            k = link["key"]
            if mode == "detach" or (k not in local and k not in self.errors) or pid in self.missing:
                self.log("Обмен отключён", k, True)
                self.unlink(pid)
            elif k in local and same(local[k]["payload"], link["content"]) and k not in self.errors:
                previous_drop = previous.get(pid)
                original = local[k]["original"]
                expected = (
                    previous_drop["before"] if previous_drop and not previous_drop["data"] else original
                )
                if self.drop_checks.setdefault(pid, expected) == original:
                    deleting.add(pid)
                else:
                    self.issue(k, "Локальные поля изменились после планирования удаления")
            else:
                self.issue(k, "Есть правки при удалении")
        return deleting

    def _incoming_order(self):
        graph = {}
        for pid in self.links:
            row = self.h.latest(pid)
            if not row or not row["payload"]:
                continue
            parent = row["payload"].get("inherits", "")
            if row["dep"]:
                graph[pid] = [row["dep"]]
            elif system_parent(row["kind"], parent, self.s["systems"]):
                graph[pid] = []
            else:
                graph[pid] = ["system/" + row["kind"]]
        ordered, blocked = order(graph, graph)
        for pid, reason in blocked.items():
            if pid in self.links:
                self.issue(self.links[pid]["key"], reason)
        return ordered

    def _accept(self, row, data):
        pid = row["pid"]
        link = self.links[pid]
        link.update(key=label(row), content=data, base=row, fresh=False)
        link.pop("replace", None)
        self.approved.pop(pid, None)

    def _incoming(self, row, local):
        pid = row["pid"]
        link = self.links[pid]
        src, dest = link["key"], label(row)
        disk = local.get(src)
        if row["dep"]:
            parent = self.links[row["dep"]]["key"]
            require(parent not in self.errors, "Сначала проверьте родителя")
        data = self.h.effective(row)
        if disk and same(disk["payload"], data) and dest == src:
            self._accept(row, data)
            return None
        require(dest == src or dest not in local, "Новое имя занято")
        if "replace" in link:
            require(disk and disk["original"] == link["replace"], RESELECT)
        elif disk:
            require(same(disk["payload"], link["content"]), "Проверьте локальные изменения")
        else:
            require(link["fresh"], "Проверьте локальные изменения")
        review = self.code_review(row, local, self.h)
        if review and self.approved.get(pid) != review["token"]:
            self.reviews[pid] = review
            raise ValueError("Проверьте изменения G-code")
        return data

    def stage(self, local):
        """Заново проверить каждый план, кроме уже записанных на диск изменений."""
        self.reviews.clear()
        previous = self.pending.copy()
        for pid, job in previous.items():
            if job["phase"] == "staged":
                del self.pending[pid]
        deleting = self._deletions(local, previous)
        ordered = self._incoming_order()
        queued = {job["row"]["pid"] for job in self.queue}
        for pid in ordered + sorted(deleting, key=lambda p: self.links[p]["folder"]):
            link = self.links[pid]
            src = link["key"]
            if pid in self.pending or pid in queued or src in self.errors:
                continue
            row = self.h.latest(pid)
            data, dest = None, src
            try:
                if pid not in deleting:
                    data = self._incoming(row, local)
                    if data is None:
                        continue
                    dest = label(row)
                require(not self.dirty, "Есть правки. Сохраните или отмените их")
            except ValueError as exc:
                self.issue(src, str(exc))
                continue
            before = local.get(src, {}).get("original")
            self.pending[pid] = dict(
                phase="staged", src=src, dest=dest, before=before, data=data, row=row, folder=link["folder"]
            )
            if previous.get(pid) != self.pending[pid]:
                self.log("Ожидает перезапуска", src, True)
        self.protect_dependencies(local)

    def protect_dependencies(self, local):
        """Откладываем всю затронутую цепочку, если хотя бы одна ссылка останется старой."""
        ids = self.by_key()
        graph = dependencies(local, self.s["systems"])
        while True:
            retiring = {
                job["src"]: pid
                for pid, job in self.pending.items()
                if job["phase"] == "staged" and (not job["data"] or job["src"] != job["dest"])
            }
            blocked = {
                pid: "Сначала проверьте локальных потомков"
                for pid in retiring.values()
                if protected_parent(self.pending[pid], self.protected)
            }
            for child, parents in graph.items():
                if not parents or parents[0] not in retiring:
                    continue
                job = self.pending.get(ids.get(child))
                if not job or (job["data"] and job["data"].get("inherits") == parents[0].split("/")[1]):
                    blocked[retiring[parents[0]]] = "Сначала проверьте локальных потомков"
            for pid, job in self.pending.items():
                dep = job["row"]["dep"] if job["phase"] == "staged" and job["data"] else None
                if dep and self.links[dep]["key"] in self.errors:
                    blocked[pid] = "Сначала проверьте родителя"
            if not blocked:
                return
            for pid, reason in blocked.items():
                self.issue(self.pending.pop(pid)["src"], reason)

    def retire_file(self, k, folder, before):
        path = profile_path(self.root, k, folder)
        self.hit("before_retire")
        if path.exists():
            require(digest(read(path)) == before, "Исходный файл изменился")
            path.unlink()
            self.hit("source_removed")
        checked(path.with_suffix(".info")).unlink(missing_ok=True)
        self.hit("sidecar_removed")

    def apply_closed(self):
        """Вызывать только из запускающего процесса с блокировкой клиента до старта Orca."""
        require(not self.dirty and self.current(), "Нельзя применить изменения")
        failed = set()
        # Один снимок до замены первого родителя, иначе меняется и база потомков.
        original = scan(self.root)[0]
        for pid, job in list(self.pending.items()):
            if job["phase"] != "staged":
                continue
            src, dest, folder = job["src"], job["dest"], job["folder"]
            row, data = job["row"], job["data"]
            try:
                require(not row or row["dep"] not in failed, "Ошибка родителя")
                if data:
                    old_path = profile_path(self.root, src, folder)
                    path = profile_path(self.root, dest, folder)
                    old = read(old_path) if old_path.exists() else None
                    if src != dest or not (path.exists() and same(public(row["kind"], read(path)), data)):
                        require((digest(old) if old else None) == job["before"], "Копия изменилась")
                        review = self.code_review(row, original, self.h)
                        if review:
                            require(self.approved.get(pid) == review["token"], "Проверьте изменения G-code")
                        private = {k: v for k, v in (old or {}).items() if private_field(k)}
                        complete = dict(data, **private)
                        if src != dest:
                            job["after"] = digest(complete)
                            self.commit()
                        write(
                            path,
                            complete,
                            create=src != dest or old is None,
                            hit=self.hit,
                            expected=job["before"],
                        )
                    require(same(public(row["kind"], read(path)), data), "Запись не подтверждена")
                    self.hit("file_read_back")
                job["phase"] = "written"
                self.commit("written_commit")
            except (OSError, ValueError):
                failed.add(pid)
                self.issue(src, "Файл изменился или недоступен")
        if not failed:
            self.finish_written()

    def _rename_ready(self, job, recovering):
        """Проверить новую копию до удаления старого имени."""
        dest = profile_path(self.root, job["dest"], job["folder"])
        if not dest.is_file():
            job["phase"] = "staged"
            return False
        if digest(read(dest)) != job.get("after"):
            self.issue(job["src"], "Новая копия изменилась. Исходный профиль сохранён")
            return False
        if not profile_path(self.root, job["src"], job["folder"]).exists():
            return True
        if recovering:
            return False
        if not self.h.continues_rename(job["row"]):
            self.issue(job["src"], "План устарел")
            return False
        return True

    def finish_written(self, *, recovering=False):
        jobs = [job for job in self.pending.values() if job["phase"] == "written"]
        if not jobs:
            return
        protected = set()
        local, _ = scan(self.root, protected=protected)
        graph = dependencies(local, self.s["systems"])
        seq, _ = order(graph, list(graph))
        priority = {k: i for i, k in enumerate(seq)}
        for job in sorted(jobs, key=lambda item: priority.get(item["src"], -1), reverse=True):
            if job["data"] and job["src"] != job["dest"] and not self._rename_ready(job, recovering):
                continue
            if not job["data"] or job["src"] != job["dest"]:
                src = job["src"]
                if protected_parent(job, protected) or any(src in parents for parents in graph.values()):
                    self.issue(job["src"], "Сначала проверьте локальных потомков")
                    continue
                try:
                    self.retire_file(job["src"], job["folder"], job["before"])
                    graph.pop(job["src"], None)
                except (ValueError, OSError):
                    self.issue(job["src"], "Исходный файл изменился")
                    continue
            job["phase"] = "verify"
            self.commit("verify_commit")

    def recover(self, closed):
        """Между атомарной заменой файла и фиксацией SQLite мог прерваться процесс."""
        for job in self.pending.values():
            path = profile_path(self.root, job["dest"], job["folder"])
            if job["phase"] == "written" and (
                (not job["data"] and path.exists()) or (job["src"] != job["dest"] and not path.exists())
            ):
                # Удаление не завершено или новая копия исчезла. Повторно сверяем план.
                job["phase"] = "staged"
            if job["phase"] == "staged" and job["data"] and path.exists():
                try:
                    target = read(path)
                    # При запуске можно распознать записанный файл до capture.
                    # Удалять прежнее имя разрешено только после закрытия Orca.
                    if job["src"] != job["dest"]:
                        if digest(target) == job.get("after"):
                            job["phase"] = "written"
                    elif same(public(job["row"]["kind"], target), job["data"]):
                        job["phase"] = "verify"
                except (ValueError, OSError):
                    pass
        if closed:
            self.finish_written(recovering=True)
        self._verify_applied(closed)

    def _verify_applied(self, closed):
        for pid, job in list(self.pending.items()):
            if job["phase"] != "verify":
                continue
            k, data = job["dest"], job["data"]
            path = profile_path(self.root, k, job["folder"])
            if not data:
                if not path.exists():
                    self.unlink(pid)
                    self.log("Удаление применено", k)
                else:
                    self.issue(k, "Снова существует после удаления")
                continue
            if closed or self.loaded is None:
                continue
            if self.loaded.get(k) != job["folder"] or not path.is_file():
                self.issue(k, "Orca не подтвердила профиль")
                continue
            # Если сразу после запуска профиль уже сохранён, capture сравнит его с этой базой.
            self._accept(job["row"], data)
            del self.pending[pid]
            self.log("Получение подтверждено", k)
            self.commit("loaded_commit")

    def compact_remote(self):
        if not self.current() or self.h.errors:
            return 0
        now = int(self.clock())
        if not self.moon.supports_limit or not next(self.h.obsolete(now), None):
            return 0

        # Сверяем заново перед короткой пачкой. Параллельные версии имеют собственные UUID.
        fresh = self.inventory()
        if fresh.limit != self.h.limit:
            return 0
        count = 0
        deadline = time.monotonic() + 2
        for row in fresh.obsolete(now):
            if not self.current() or count >= 16 or time.monotonic() >= deadline:
                break
            pid = row["pid"]
            if fresh.tips[pid] != self.h.tips.get(pid):
                continue
            self.moon.compact_revision(row, fresh.limit)
            count += 1
            self.hit("compact_revision")
        return count

    def _log_result(self, reason, previous):
        # За цикл бывает несколько commit. Подробные записи уже отражают выполненные действия.
        if self._logged or self.errors or self.conflicts:
            return
        if previous and (previous.tips != self.h.tips or previous.gone != self.h.gone):
            self.log("Обновлён список профилей")
        elif reason in ("connect", "startup", "switch"):
            self.log("Проверка · " + reason)
        else:
            self.log(QUIET_CHECK, "1")

    def cycle(self, reason="manual", closed=False):
        if not self.current():
            return False
        self.errors = {}
        self._logged = False
        previous = self.h
        try:
            self.recover(closed)
            local = self.capture()
            self.publish()
            self.reconcile()
            if not self.moon.can_compact and (removed := self.compact_remote()):
                self.log("Очистка истории", str(removed))
                # За время очистки могли прийти новые ветви. Проверяем их до планирования замены.
                self.reconcile()
            require(self.current(), CONNECTION_CHANGED)
            self.stage(local)
            self.commit("stage_commit")
            if closed and not self.dirty and self.pending:
                with self.moon.guard():
                    fresh = self.inventory()
                    require(
                        fresh.tips == self.h.tips
                        and fresh.gone == self.h.gone
                        and fresh.errors == self.h.errors,
                        "План устарел",
                    )
                    self.apply_closed()
            if self.moon.can_compact and self.current() and not self.h.errors:
                removed = cleanup(self.moon, int(self.clock()), self.hit, self.current)
                if removed:
                    self.log("Очистка истории", str(removed))
                    self.h = self.inventory()
            if self.s["attempt"]:
                self.log("Связь восстановлена", notice=True)
            self._log_result(reason, previous)
            self.online = True
            self.s.update(attempt=0, retry=0, last_ok=int(self.clock()))
        except (Offline, HTTPException, TimeoutError):
            self.online = False
            n = self.s["attempt"]
            delay = (10, 30, 60)[min(n, 2)]
            self.s.update(attempt=n + 1, retry=int(self.clock()) + delay)
            message = "Нет связи. Изменения сохранены в очереди" if self.queue else "Нет связи с Moonraker"
            self.issue("HTTP", message, repeat=True)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            if str(exc) == CONNECTION_CHANGED and not self.current():
                # Новый снимок Host отменил старый цикл. Очередь уже записана до POST.
                return False
            self.online = False
            self.s["retry"] = int(self.clock()) + 60
            message = str(exc) if type(exc) is ValueError else "Проверьте диск и схему ответа"
            self.issue("Сверка", message, repeat=True)
        self.s["problems"] = self.errors.copy()
        self.commit()
        return self.online

    def due(self):
        return self.clock() >= (self.s["retry"] or self.s["last_ok"] + 60)
