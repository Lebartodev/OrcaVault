"""Один исполнитель на клиент. Сеть и диск вызываются только за пределами Host Orca."""

import time
from http.client import HTTPException
from uuid import uuid4

from files import checked, profile_path, read, scan, write
from history import DELETED, LIMITS, History, check, cleanup, revision
from presets import IDS, SYSTEM, commands, digest, key, private_field, public, require, system_parent
from rules import order, same
from store import Store
from transport import Offline


def label(row):
    return key(row["kind"], row["name"])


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
        self.device = read(root / ("installation.json" if root.name == ".orcavault" else ".ov-stage-b"))[
            "device"
        ]
        self.store = Store(root, self.vault)
        self.s = self.store.data
        self.links, self.queue, self.pending = self.s["links"], self.s["queue"], self.s["pending"]
        self.h = None
        self.errors, self.conflicts, self.missing = {}, {}, {}
        self.reviews = {}
        self.approved = self.s.setdefault("approved_code", {})
        self.drop_checks = self.s.setdefault("drop_checks", {})
        self.dirty = False
        self.loaded = None
        self.online = False

    def host(self, systems, dirty=False, loaded=None):
        self.s["systems"] = list(systems)
        self.dirty, self.loaded = dirty, loaded
        if self.root.name == ".orcavault" and loaded is not None:
            self.s["last_loaded"] = loaded.copy()

    def log(self, event, subject="", notice=False):
        self.store.log(self.clock(), event, subject, notice)

    def commit(self, step=None):
        self.store.commit(self.hit)
        if step:
            self.hit(step)

    def issue(self, subject, message):
        self.errors[subject] = message
        if self.s["problems"].get(subject) != message:
            self.log(message, subject, True)

    def inventory(self):
        require(self.current(), "Клиент приостановлен")
        db = self.moon.inventory()
        require(self.current(), "Подключение сменилось")
        return self.history(db)

    def history(self, db):
        h = History(db, self.vault)
        if not getattr(self.moon, "can_compact", True):
            for pid, link in self.links.items():
                base = link["base"]
                if base and (not same(h.rows.get(base["op"]), base) or pid in h.gone):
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

    def queue_row(self, row, saved=None):
        self.queue.append(dict(row=row, saved=saved, attempts=0, status="waiting"))
        self.log("В очереди · " + row["event"], label(row))

    def enroll(self, keys, choices=None, *, verify=None):
        """Явное первичное включение. Сначала валидируем весь выбранный набор."""
        h = self.inventory()
        local, bad = scan(self.root)
        if verify:
            verify(h, local, bad)
        choices = choices or {}
        entries = dict(local)
        for pid in h.tips:
            row = h.latest(pid)
            if row and row["payload"]:
                try:
                    payload = h.effective(row)
                except ValueError:
                    continue
                if label(row) not in local or choices.get(label(row)) == "remote":
                    entries[label(row)] = dict(payload=payload, base_dir=row["folder"])
        graph = dependencies(entries, self.s["systems"])
        seq, errors = order(graph, keys)
        require(not errors and seq, "Проверьте родителей и системные базы")
        ids = self.by_key()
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
            pid = h.names.get(k.casefold()) or uuid4().hex
            require(pid not in self.links and pid not in h.errors, "Конфликт имён или UUID")
            row, disk = h.latest(pid), local.get(k)
            if pid in h.tips:
                require(row and label(row) == k, "Сначала разрешите неоднозначность на другом клиенте")
            if graph[k]:
                require(entries[graph[k][0]]["base_dir"], "Проверьте родителя и папку base")
            elif row and not disk:
                require(not row["dep"], "Нужен проверенный родитель")
            effective = h.effective(row) if row else None
            if row and disk and not same(disk["payload"], effective):
                require(choices.get(k) in ("local", "remote"), "Выберите копию на ПК или сервере")
            if row and disk:
                require(row["folder"] == disk["base_dir"], "Различаются каталоги профилей")
            ids[k] = pid
            # При выборе сервера текущий файл служит только защитой от подмены до установки.
            planned[pid] = dict(
                key=k,
                base=row,
                content=disk["payload"] if disk and choices.get(k) == "remote" else effective,
                folder=entries[k]["base_dir"],
                fresh=not disk,
            )
        for pid, link in planned.items():
            self.links[pid] = link
            if pid in self.s["hidden"]:
                self.s["hidden"].remove(pid)
            for event_id, name in list(self.s["offers"].items()):
                if link["key"].split("/")[1] == name:
                    del self.s["offers"][event_id]
            self.log("Включён обмен", link["key"])
        self.commit()

    def capture(self):
        """Сначала записываем снимок и предка локально. Здесь нет сети."""
        local, errors = scan(
            self.root, self.s.get("last_loaded", {}) if self.root.name == ".orcavault" else None
        )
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
        for k in seq:
            if k not in ids or k in self.errors:
                continue
            pid = ids[k]
            link = self.links[pid]
            disk = local[k]
            if link["fresh"]:
                if pid not in self.pending:
                    self.issue(k, "Локальная копия появилась до установки")
                continue
            latest = last.get(pid)
            before = latest["saved"] if latest and latest["saved"] else link["content"]
            if same(before, disk["payload"]):
                continue
            if graph[k] and (
                graph[k][0] not in ids or graph[k][0] in self.errors or not local[graph[k][0]]["base_dir"]
            ):
                self.issue(k, "Нужен проверенный родитель")
                continue
            if latest and not latest["saved"]:
                self.issue(k, "Изменение во время подтверждения")
                continue
            self.pending.pop(pid, None)
            old = latest["row"] if latest else link["base"]
            dep = ids[graph[k][0]] if graph[k] else None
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
        self.commit("outbox_commit" if self.queue else None)
        return local

    def publish(self):
        if not self.queue:
            return
        with self.moon.guard():
            db = self.moon.inventory()
            for job in list(self.queue):
                require(self.current(), "Подключение сменилось")
                row = job["row"]
                pid, op = row["pid"], row["op"]
                h = self.history(db)
                if pid in h.errors:
                    self.issue(label(row), h.errors[pid])
                    continue
                try:
                    check(row, self.vault, op)
                except (ValueError, KeyError, TypeError):
                    self.issue(label(row), "Проверьте сохранённую операцию")
                    continue
                detached = (h.latest(pid) or {}).get("event") == "detach"
                if pid in h.gone or (detached and row["event"] != "restore" and op not in db):
                    self.issue(label(row), "Обмен прекращён. Изменения остались на ПК")
                    self.queue.remove(job)
                    self.unlink(pid)
                    self.commit()
                    continue
                if pid in self.links and self.links[pid]["key"] in self.errors and pid not in self.missing:
                    continue
                if op in db:
                    require(same(db[op], row), "Содержимое операции изменилось")
                elif op in h.cut:
                    self.issue(label(row), "Операция уже вышла за лимит истории")
                    self.queue.remove(job)
                    self.commit()
                    continue
                else:
                    if any(p not in h.graph.get(pid, {}) for p in row["parents"]):
                        self.issue(label(row), "Отсутствует предок")
                        continue
                    if row["dep"] and not (h.latest(row["dep"]) or {}).get("payload"):
                        self.issue(label(row), "Родитель пока недоступен")
                        continue
                    if h.names.get(label(row).casefold(), pid) != pid:
                        self.issue(label(row), "Совпадение имени без общей базы")
                        continue
                    if row["event"] in DELETED and self.dependents(pid, h):
                        self.issue(label(row), "Родитель ещё используется")
                        continue
                    job["attempts"] += 1
                    job["status"] = "sending"
                    self.commit("before_post")
                    require(self.current(), "Подключение сменилось")
                    self.moon.request("POST", op, row)
                    self.hit("post_returned")
                    require(self.current(), "Подключение сменилось")
                    require(same(self.moon.request("GET", op), row), "Не совпала ревизия")
                    self.hit("read_back")
                    db[op] = row
                self.queue.remove(job)
                if job["saved"] and pid in self.links:
                    self.links[pid].update(base=row, content=job["saved"])
                self.log("Записано · " + row["event"], label(row))
                self.commit("ack_commit")

    def unlink(self, pid):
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
        self.commit("outbox_commit" if rows else None)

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
        payload = dict(row["payload"], name=name)
        if IDS[kind] in payload:
            payload[IDS[kind]] = [name] if isinstance(payload[IDS[kind]], list) else name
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

    def resolve(self, pid, refs, choices):
        h = self.inventory()
        require(h.tips.get(pid) == refs and len(refs) >= 2, "Ветки изменились. Сравните снова")
        row, conflict = h.combine(pid, choices)
        require(not conflict and not self.dirty, "Выберите каждое спорное поле")
        if pid in self.missing and row["payload"]:
            self.links[pid]["fresh"] = True
        self.queue_row(row)
        self.commit("outbox_commit")

    def restore(self, pid, op, expected, confirmed=False):
        h = self.inventory()
        head = h.latest(pid)
        source = h.rows.get(op)
        require(
            confirmed
            and head
            and head["op"] == expected
            and not self.dirty
            and source
            and source["pid"] == pid
            and source["payload"],
            "Проверьте версию и подтвердите",
        )
        self.queue_row(
            revision(
                self.vault,
                pid,
                self.device,
                self.clock(),
                "restore",
                source["kind"],
                source["payload"],
                [head],
                source["dep"],
                source["folder"],
            )
        )
        self.commit("outbox_commit")

    def set_limit(self, limit, confirmed=False):
        require(confirmed and type(limit) is int and limit in LIMITS, "Подтвердите лимит")
        with self.moon.guard():
            self.inventory()
            self.moon.put("limit", limit)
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

    def stage(self, local):
        h = self.h
        self.reviews.clear()
        graph = {}
        for pid in self.links:
            row = h.latest(pid)
            if row and row["payload"]:
                graph[pid] = (
                    [row["dep"]]
                    if row["dep"]
                    else []
                    if system_parent(row["kind"], row["payload"].get("inherits", ""), self.s["systems"])
                    else ["system/" + row["kind"]]
                )
        seq, blocked = order(graph, list(graph))
        for pid in blocked:
            if pid in self.links:
                self.issue(self.links[pid]["key"], blocked[pid])
        # Нужен свежий снимок при каждом запуске, включая повтор после отказа.
        previous = dict(self.pending)
        for pid in list(self.pending):
            if self.pending[pid]["phase"] == "staged":
                del self.pending[pid]
        deleting = []
        for pid, link in list(self.links.items()):
            if pid in h.errors:
                continue
            row = h.latest(pid)
            mode = h.gone.get(pid) or (row or {}).get("event")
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
                    deleting.append(pid)
                else:
                    self.issue(k, "Локальные поля изменились после планирования удаления")
            else:
                self.issue(k, "Есть правки при удалении")
        for pid in seq + sorted(deleting, key=lambda p: self.links[p]["folder"]):
            if pid not in self.links or pid in self.pending:
                continue
            link = self.links[pid]
            k = link["key"]
            row = h.latest(pid)
            disk = local.get(k)
            if k in self.errors or any(j["row"]["pid"] == pid for j in self.queue):
                continue
            try:
                remove = pid in deleting
                if remove:
                    data, dest = None, k
                else:
                    if row["dep"]:
                        parent = self.links[row["dep"]]["key"]
                        require(parent not in self.errors, "Сначала проверьте родителя")
                    data, dest = h.effective(row), label(row)
                    if disk and same(disk["payload"], data) and dest == k:
                        self.approved.pop(pid, None)
                        link.update(base=row, content=data, fresh=False)
                        continue
                    require(dest == k or dest not in local, "Новое имя занято")
                    require(
                        (not disk and link["fresh"]) or (disk and same(disk["payload"], link["content"])),
                        "Проверьте локальные изменения",
                    )
                    review = self.code_review(row, local, h)
                    if review and self.approved.get(pid) != review["token"]:
                        self.reviews[pid] = review
                        self.issue(k, "Проверьте изменения G-code")
                        continue
                if self.dirty:
                    self.issue(k, "Есть правки. Сохраните или отмените их")
                    continue
                self.pending[pid] = dict(
                    phase="staged",
                    src=k,
                    dest=dest,
                    before=(disk or {}).get("original"),
                    data=data,
                    row=row,
                    folder=link["folder"],
                )
                if previous.get(pid) != self.pending[pid]:
                    self.log("Ожидает перезапуска", k, True)
            except ValueError as exc:
                self.issue(k, str(exc))
        self.protect_dependencies(local)

    def protect_dependencies(self, local):
        """Откладываем всю затронутую цепочку, если хотя бы одна ссылка останется старой."""
        ids = self.by_key()
        graph = dependencies(local, self.s["systems"])
        while True:
            blocked = {}
            retiring = {
                job["src"]: pid
                for pid, job in self.pending.items()
                if job["phase"] == "staged" and (not job["data"] or job["src"] != job["dest"])
            }
            for child, parents in graph.items():
                if not parents or parents[0] not in retiring:
                    continue
                job = self.pending.get(ids.get(child))
                if not job or (job["data"] and job["data"].get("inherits") == parents[0].split("/")[1]):
                    blocked[retiring[parents[0]]] = "Сначала проверьте локальных потомков"
            for pid, job in self.pending.items():
                if job["phase"] == "staged" and job["data"] and job["row"]["dep"]:
                    if self.links[job["row"]["dep"]]["key"] in self.errors:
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

    def finish_written(self, *, recovering=False):
        jobs = {p: j for p, j in self.pending.items() if j["phase"] == "written"}
        if not jobs:
            return
        local = scan(self.root)[0]
        graph = dependencies(local, self.s["systems"])
        seq, _ = order(graph, list(graph))
        priority = {k: i for i, k in enumerate(seq)}
        for pid, job in sorted(jobs.items(), key=lambda item: -priority.get(item[1]["src"], -1)):
            if job["data"] and job["src"] != job["dest"]:
                dest = profile_path(self.root, job["dest"], job["folder"])
                if not dest.is_file():
                    # После сбоя отсутствует новая копия. Снова проверить обе стороны.
                    job["phase"] = "staged"
                    continue
                if digest(read(dest)) != job.get("after"):
                    self.issue(job["src"], "Новая копия изменилась. Исходный профиль сохранён")
                    continue
                if profile_path(self.root, job["src"], job["folder"]).exists():
                    if recovering:
                        continue
                    if not same(self.h.latest(pid), job["row"]):
                        self.issue(job["src"], "План устарел")
                        continue
            if not job["data"] or job["src"] != job["dest"]:
                if any(job["src"] in parents for parents in graph.values()):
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
        for pid, job in list(self.pending.items()):
            path = profile_path(self.root, job["dest"], job["folder"])
            if job["phase"] == "written" and not job["data"] and path.exists():
                # Файл ещё не удалён. План нужно сверить с сервером и диском заново.
                job["phase"] = "staged"
            if closed and job["phase"] == "staged" and job["data"] and path.exists():
                try:
                    target = read(path)
                    if (
                        digest(target) == job.get("after")
                        if job["src"] != job["dest"]
                        else same(public(job["row"]["kind"], target), job["data"])
                    ):
                        job["phase"] = "written"
                except (ValueError, OSError):
                    pass
        if closed:
            self.finish_written(recovering=True)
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
            self.links[pid].update(key=k, content=data, base=job["row"], fresh=False)
            self.approved.pop(pid, None)
            del self.pending[pid]
            self.log("Получение подтверждено", k)
            self.commit("loaded_commit")

    def cycle(self, reason="manual", closed=False):
        if not self.current():
            return False
        self.errors = {}
        self.log("Проверка · " + reason)
        try:
            self.recover(closed)
            local = self.capture()
            self.publish()
            self.reconcile()
            require(self.current(), "Подключение сменилось")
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
            if self.current() and not self.h.errors and getattr(self.moon, "can_compact", True):
                removed = cleanup(self.moon, int(self.clock()), self.hit, self.current)
                if removed:
                    self.log("Очистка истории", str(removed))
                    self.h = self.inventory()
            if self.s["attempt"]:
                self.log("Связь восстановлена", notice=True)
            self.online = True
            self.s.update(attempt=0, retry=0, last_ok=int(self.clock()))
        except (Offline, HTTPException, TimeoutError):
            self.online = False
            n = self.s["attempt"]
            delay = (10, 30, 60)[min(n, 2)]
            self.s.update(attempt=n + 1, retry=int(self.clock()) + delay)
            self.issue("HTTP", "Нет связи. Изменения сохранены в очереди")
        except (ValueError, KeyError, TypeError, OSError) as exc:
            self.online = False
            self.s["retry"] = int(self.clock()) + 60
            self.issue("Сверка", str(exc) if type(exc) is ValueError else "Проверьте диск и схему ответа")
        self.s["problems"] = self.errors.copy()
        self.commit()
        return self.online

    def due(self):
        return self.clock() >= (self.s["retry"] or self.s["last_ok"] + 60)
