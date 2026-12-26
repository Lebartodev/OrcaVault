"""Граф ревизий каждого UUID. Ссылки наследования хранятся отдельно от parents."""

from uuid import UUID, uuid4, uuid5

from presets import SYSTEM, digest, key, require, uid, validate
from rules import ancestors, common_base, frontier, merge, same

LIMITS = (10, 25, 50, 100, 0)
DAYS30 = 30 * 86400
DELETED = {"drop", "detach"}
EVENTS = DELETED | {"save", "merge", "resolve", "rename", "restore"}


def revision(vault, pid, device, at, event, kind, payload, parents=(), dep=None, folder=False):
    refs = sorted(p["op"] for p in parents)
    name = (
        payload["name"]
        if payload
        else next((p["name"] for p in parents if "cut" not in p), parents[0]["name"])
    )
    row = dict(
        schema=2,
        vault=vault,
        pid=pid,
        kind=kind,
        name=name,
        event=event,
        device=device,
        at=int(at),
        parents=refs,
        depth=1 + max((p["depth"] for p in parents), default=0),
        payload=payload,
        dep=dep,
        folder=folder,
        orca="2.5.4",
    )
    if event == "merge" or (device == "merge" and len(refs) == 2):
        # Совпадающие решения двух клиентов дают один и тот же ключ и один и тот же JSON.
        row.update(at=max(p["at"] for p in parents), device="merge")
        row["op"] = uuid5(UUID(vault), digest(row)).hex
    else:
        row["op"] = uuid4().hex
    row["checksum"] = digest(row)
    check(row, vault, row["op"])
    return row


def check_lineage(row):
    parents = row["parents"]
    require(
        row["event"] in EVENTS
        and type(row["depth"]) is int
        and row["depth"] > 0
        and isinstance(parents, list)
        and len(parents) == len(set(parents)) <= 2
        and all(uid(p) for p in parents),
        "Схема ревизии",
    )


def check(row, vault, op):
    require(
        row["schema"] == 2
        and row["vault"] == vault
        and uid(row["op"]) == op
        and uid(row["pid"])
        and row["checksum"] == digest({k: v for k, v in row.items() if k != "checksum"}),
        "Неверная ревизия",
    )
    check_lineage(row)
    require(type(row["folder"]) is bool and type(row["at"]) is int, "Схема ревизии")
    k = key(row["kind"], row["name"])
    if row["event"] in DELETED:
        require(row["payload"] is None and row["parents"], "Повреждена запись удаления")
    else:
        require(validate(row["kind"], row["payload"]) == k, "Несовпадение имени")
        if row["dep"]:
            require(
                row["payload"].get("inherits") and row["payload"]["inherits"] != SYSTEM[row["kind"]],
                "Лишняя зависимость",
            )
            uid(row["dep"])


def cleanup_policy(vault, limit):
    """Одно общее подтверждение для хранилища. Старый числовой лимит только скрывает версии."""
    require(type(limit) is int and limit in LIMITS, "Неверный лимит истории")
    return dict(vault=vault, keep=limit, cleanup=1)


def boundary(row):
    """Вместо тела оставляем связи, необходимые для проверки отставшей копии."""
    marker = {k: row[k] for k in ("vault", "pid", "parents", "depth", "event")}
    if row["event"] in DELETED:
        marker.update(kind=row["kind"], folder=row["folder"], at=row["at"])
    marker["source"] = row["checksum"]
    marker["cut"] = digest([row["op"], marker])
    return marker


def check_boundary(marker, vault, op):
    check_lineage(marker)
    source = marker["source"]
    require(
        uid(op)
        and marker["vault"] == vault
        and isinstance(source, str)
        and len(source) == 64
        and same(marker, boundary(dict(marker, op=op, checksum=source))),
        "Неверная граница истории",
    )
    if marker["event"] in DELETED:
        require(
            marker["parents"]
            and marker["kind"] in SYSTEM
            and type(marker["folder"]) is bool
            and type(marker["at"]) is int,
            "Повреждена запись удаления",
        )


class History:
    def __init__(self, items, vault):
        self.vault = vault
        policy = items.get("limit", 25)
        self.cleanup_enabled = isinstance(policy, dict)
        if self.cleanup_enabled:
            self.limit = policy.get("keep")
            require(same(policy, cleanup_policy(vault, self.limit)), "Неверный лимит истории")
        else:
            self.limit = policy
        require(type(self.limit) is int and self.limit in LIMITS, "Неверный лимит истории")
        self.rows, self.graph, self.tips, self.errors, self.gone = {}, {}, {}, {}, {}
        self.cut, self.restorations, self.names = {}, {}, {}
        self._read(items)
        self._build_graph()
        self._index_names()

    def _read(self, items):
        for op, row in items.items():
            if op in ("meta", "limit"):
                continue
            require(isinstance(row, dict), "Повреждена запись БД")
            pid = uid(row["pid"])
            if op == "gone_" + pid:
                require(
                    not self.cleanup_enabled and row["mode"] in DELETED and row["vault"] == self.vault,
                    "Неверный маркер",
                )
                self.gone[pid] = row["mode"]
                continue
            try:
                if "cut" in row:
                    require(self.cleanup_enabled, "Неверная граница истории")
                    check_boundary(row, self.vault, op)
                    self.cut[op] = row
                elif op.startswith("cut_"):
                    ref = uid(op[4:])
                    require(
                        not self.cleanup_enabled
                        and row["vault"] == self.vault
                        and type(row["depth"]) is int
                        and all(uid(p) for p in row["parents"]),
                        "Неверная граница истории",
                    )
                    self.cut[ref] = row
                else:
                    check(row, self.vault, op)
                    self.rows[op] = row
            except (TypeError, KeyError, ValueError, AttributeError):
                self.errors[pid] = "Повреждена серверная ревизия"

    def _build_graph(self):
        combined = {**self.rows, **self.cut}
        for op, row in combined.items():
            pid = row["pid"]
            if pid in self.gone:
                continue
            parents = row["parents"]
            if row.get("event") == "restore" and any(
                combined.get(ref, {}).get("event") == "detach" for ref in parents
            ):
                self.restorations.setdefault(pid, set()).add(op)
            if any(
                p not in combined or combined[p]["pid"] != pid or combined[p]["depth"] >= row["depth"]
                for p in parents
            ):
                self.errors[pid] = "Нарушена цепочка предков"
            self.graph.setdefault(pid, {})[op] = parents
        for op in self.cut:
            self.rows.pop(op, None)
        for pid, graph in self.graph.items():
            refs = frontier(graph)
            for ref in refs:
                if ref not in self.cut:
                    continue
                marker = self.cut[ref]
                if marker.get("event") not in DELETED or "cut" not in marker:
                    self.errors[pid] = "Нет полной последней ревизии"
                    break
                # Удаление остаётся вершиной для поздней правки. Имени и данных профиля уже нет.
                self.rows[ref] = dict(
                    marker, op=ref, name=pid, payload=None, dep=None, checksum=marker["cut"]
                )
            if not refs:
                self.errors[pid] = "Нет полной последней ревизии"
            if pid not in self.errors:
                self.tips[pid] = refs

    def _index_names(self):
        for pid, refs in self.tips.items():
            for ref in refs:
                row = self.rows[ref]
                if row["event"] in DELETED:
                    continue
                k = key(row["kind"], row["name"]).casefold()
                other = self.names.setdefault(k, pid)
                if other != pid:
                    self.errors[pid] = self.errors[other] = "Два UUID с одним именем"

    def latest(self, pid):
        refs = self.tips.get(pid, [])
        if len(refs) == 1 and pid not in self.errors:
            return self.rows[refs[0]]

    def versions(self, pid):
        return sorted(
            (self.rows[op] for op in self.graph.get(pid, {}) if op not in self.cut),
            key=lambda r: (r["depth"], r["at"], r["op"]),
            reverse=True,
        )

    def confirms(self, row):
        op = row["op"]
        if op in self.cut:
            check(row, self.vault, op)
            return same(self.cut[op], boundary(row))
        return same(self.rows.get(op), row)

    def expired(self, head, now):
        return head["event"] in DELETED and (head["op"] in self.cut or now - head["at"] >= DAYS30)

    def obsolete(self, now):
        """Не трогаем спорные ветви и корзину до истечения срока. Сначала старые предки."""
        if not self.cleanup_enabled or self.errors:
            return
        for pid in self.tips:
            head = self.latest(pid)
            if not head:
                continue
            if self.expired(head, now):
                yield from reversed(self.versions(pid))
            elif self.limit and head["event"] not in DELETED:
                yield from reversed(self.versions(pid)[self.limit :])

    def visible_versions(self, pid, now):
        """До завершения очистки лимит уже действует для просмотра и восстановления."""
        head = self.latest(pid)
        if not head:
            return self.versions(pid)
        if self.expired(head, now):
            return []
        deleted = head["event"] in DELETED
        rows = self.versions(pid)
        # Пока запись в корзине, показываем и само удаление, и историю до него.
        return rows[: self.limit + int(deleted)] if self.limit else rows

    def restore_source(self, pid, op, expected, now):
        head = self.latest(pid)
        if head and head["op"] == expected and op != expected:
            return next((r for r in self.visible_versions(pid, now) if r["op"] == op and r["payload"]), None)

    def detached_since(self, pid, base):
        """Восстановление из корзины не возобновляет обмен на отключённом ПК."""
        head = self.latest(pid)
        if head and head["event"] == "detach":
            return True
        if pid not in self.restorations:
            return False
        # Спорное отключение в одной ветке решает пользователь.
        graph = self.graph[pid]
        known = ancestors(graph, base["op"]) if base else set()
        restored = self.restorations[pid] - known
        for tip in self.tips[pid]:
            if not restored:
                return False
            restored &= ancestors(graph, tip)
        return bool(restored)

    def continues_rename(self, row):
        """Разрешить завершение записи, если новая версия продолжает то же переименование."""
        pid = row["pid"]
        head = self.latest(pid)
        return bool(
            head
            and head["payload"]
            and head["name"] == row["name"]
            and head["kind"] == row["kind"]
            and head["folder"] == row["folder"]
            and row["op"] in ancestors(self.graph[pid], head["op"])
        )

    def _parent(self, row):
        parent = self.latest(row["dep"])
        require(
            parent and parent["payload"] and parent["kind"] == row["kind"] and parent["folder"],
            "Проверьте родителя и папку base",
        )
        return parent

    def check_inheritance(self, row):
        """Прежний родитель мог стать потомком восстанавливаемого профиля."""
        seen = {row["pid"]}
        while row["dep"]:
            require(row["dep"] not in seen, "Цикл наследования")
            seen.add(row["dep"])
            row = self._parent(row)

    def effective(self, row):
        if not row["payload"]:
            return None
        payload = dict(row["payload"])
        if row["dep"]:
            payload["inherits"] = self._parent(row)["name"]
        return payload

    def combine(self, pid, choices=None):
        refs = self.tips[pid]
        # При трёх и более ветках сводим попарно, не отбрасывая остальные.
        a, b = [self.rows[ref] for ref in refs[:2]]
        common = common_base(self.graph[pid], a["op"], b["op"])
        base = self.rows.get(common)

        def data(row):
            if row is None:
                return None
            if row["event"] in DELETED:
                return {"deleted": row["event"]}
            payload = row["payload"].copy()
            if "inherits" in payload:
                # Имя и UUID родителя выбираются вместе, даже если изменилось только имя.
                payload["inherits"] = [payload["inherits"], row["dep"]]
            return payload

        old, left, right = map(data, (base, a, b))
        if left != right and any(v and "deleted" in v for v in (old, left, right)):
            old = None
        payload, conflicts = merge(old, left, right, choices)
        if conflicts:
            if "*" in conflicts and base:
                conflicts["*"]["base"] = dict(present=True, value=data(base))
            return None, dict(refs=refs, fields=conflicts, base=common)
        if "deleted" in payload:
            return revision(
                self.vault,
                pid,
                "merge",
                max(a["at"], b["at"]),
                payload["deleted"],
                a["kind"],
                None,
                [a, b],
                folder=a["folder"],
            ), None
        dep = None
        if "inherits" in payload:
            payload["inherits"], dep = payload["inherits"]
        return revision(
            self.vault, pid, "merge", 0, "merge", a["kind"], payload, [a, b], dep, a["folder"]
        ), None


def _mark_expired(moon, h, now, hit, current):
    for pid, refs in h.tips.items():
        if not current():
            return
        if len(refs) != 1:
            continue
        latest = h.latest(pid)
        if latest["event"] in DELETED:
            if now - latest["at"] >= DAYS30:
                marker = dict(vault=moon.vault, pid=pid, mode=latest["event"])
                moon.put("gone_" + pid, marker)
                hit("gone_marker")
                h.gone[pid] = latest["event"]
            continue
        if h.limit:
            for row in h.versions(pid)[h.limit :]:
                if not current():
                    return
                op = row["op"]
                marker = {k: row[k] for k in ("vault", "pid", "parents", "depth", "event")}
                moon.put("cut_" + op, marker)
                hit("cut_marker")
                h.cut[op] = marker


def cleanup(moon, now, hit, current=lambda: True):
    """Только при исключённой публикации. Сначала долговечный маркер, затем DELETE."""
    with moon.guard():
        db = moon.inventory()
        h = History(db, moon.vault)
        if h.errors:
            return 0
        count = 0
        _mark_expired(moon, h, now, hit, current)
        for op, row in db.items():
            if not current():
                return count
            if op in ("meta", "limit") or op.startswith("gone_"):
                continue
            if row["pid"] in h.gone or op in h.cut:
                moon.remove(op)
                hit("purge_item")
                count += 1
        return count
