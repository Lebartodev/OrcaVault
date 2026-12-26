"""Нагрузочные сценарии только для локального запуска. Адрес сервера не настраивается."""

import argparse
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Barrier, Thread
from time import perf_counter
from uuid import uuid4

from client import Client
from files import profile_path, read, scan, write
from presets import SYSTEM
from transport import RemoteMoon

from .fixtures import fixture
from .simulator import Handler, initialize


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def open_client(root, moon):
    c = Client(root, moon)
    records, bad = scan(root)
    check(not bad, bad)
    c.host(SYSTEM, loaded={k: v["base_dir"] for k, v in records.items()})
    return c


def restart(c):
    return open_client(c.root, RemoteMoon(c.moon.address, c.vault, writable=True))


class LoadServer(ThreadingHTTPServer):
    """Штатный обработчик имитатора с отдельным потоком на каждое соединение."""

    request_queue_size = 32
    daemon_threads = False


@contextmanager
def stand(base, vault):
    with LoadServer(("127.0.0.1", 0), Handler) as server:
        server.path = base / (vault + ".db")
        server.namespace, server.auth, server.posts = "orcavault", None, []
        server.offline = server.denied = server.lose_reply = False
        worker = Thread(target=server.serve_forever, args=(0.04,), daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


@contextmanager
def laboratory(count):
    with tempfile.TemporaryDirectory(prefix="ov-load-") as tmp:
        base = Path(tmp).resolve()
        vault = uuid4().hex
        initialize(base, vault)
        with stand(base, vault) as server:
            address = f"http://127.0.0.1:{server.server_port}"
            clients = []
            for i in range(count):
                root = base / str(i)
                write(root / ".ov-stage-b", {"device": uuid4().hex})
                clients.append(open_client(root, RemoteMoon(address, vault, writable=True)))
            yield clients, server


def sync(c, closed=False):
    check(c.cycle("load", closed=closed), c.errors)
    check(not (c.errors or c.queue or c.conflicts), (c.errors, len(c.queue), len(c.conflicts)))


def apply_and_reopen(c):
    sync(c, closed=True)
    reopened = restart(c)
    sync(reopened)
    check(not reopened.pending, "Не подтверждена загрузка")
    return reopened


def elapsed(start):
    return round(perf_counter() - start, 3)


def bulk(count):
    check(3 <= count <= 500, "Допустимо от 3 до 500 профилей")
    started = perf_counter()
    with laboratory(2) as ((a, b), server):
        expected = {}
        fields = {
            "machine": {"nozzle_diameter": ["0.4"], "printable_height": "300"},
            "process": {"layer_height": "0.18", "wall_loops": "4"},
            "filament": {"nozzle_temperature": ["250"], "filament_flow_ratio": ["0.98"]},
        }
        for i in range(count):
            kind = tuple(fields)[i % 3]
            name = f"Профиль {i:04d} (Ω)"
            k = f"{kind}/{name}"
            expected[k] = fixture(kind, name, **fields[kind], notes="Первый обмен " + str(i))
            write(profile_path(a.root, k, False), expected[k])
        a = restart(a)
        keys = list(expected)
        start = perf_counter()
        a.enroll(keys)
        sync(a)
        upload = elapsed(start)
        check(len(server.posts) == count, "Неверное количество первых записей")
        start = perf_counter()
        b.enroll(keys)
        b = apply_and_reopen(b)
        pull = elapsed(start)
        check(a.by_key() == b.by_key(), "Идентификаторы загрузки")
        for k in keys:
            check(read(profile_path(b.root, k, False)) == expected[k], "Первый обмен " + k)
        start = perf_counter()
        for k in keys[::10]:
            expected[k] = dict(expected[k], notes="Обратный обмен")
            write(profile_path(b.root, k, False), expected[k])
        sync(b)
        a = apply_and_reopen(a)
        back = elapsed(start)
        start = perf_counter()
        for c in (a, b):
            sync(c)
            for k, payload in expected.items():
                check(read(profile_path(c.root, k, False)) == payload, "Несовпадение " + k)
                check(c.h.latest(c.by_key()[k])["payload"] == payload, "Несовпадение в БД " + k)
        idle = elapsed(start)
        edits = len(keys[::10])
        check(len(a.h.rows) == count + edits == len(server.posts) == len(set(server.posts)), "Дублирование")
        return dict(
            case="bulk",
            profiles=count,
            edits=edits,
            versions=len(a.h.rows),
            repeated_posts=0,
            queues=0,
            pending=0,
            upload_s=upload,
            pull_s=pull,
            return_s=back,
            verify_s=idle,
            total_s=elapsed(started),
            result="OK",
        )


def simultaneous(clients, method):
    barrier = Barrier(len(clients), timeout=30)

    def run(c):
        barrier.wait()
        return method(c)

    with ThreadPoolExecutor(max_workers=len(clients)) as pool:
        return list(pool.map(run, clients))


def concurrent_clients(count):
    check(3 <= count <= 10, "Допустимо от 3 до 10 клиентов")
    started = perf_counter()
    with laboratory(count) as (clients, server):
        k = "process/Общий"
        original = fixture("process", "Общий", layer_height="0.20")

        def path(c):
            return profile_path(c.root, k, False)

        for i, c in enumerate(clients):
            write(path(c), original)
            c = clients[i] = restart(c)
            c.enroll([k])
            sync(c)
        pid = clients[0].by_key()[k]
        check(all(c.by_key()[k] == pid for c in clients), "Нет общей базы")
        check(len(server.posts) == 1, "Повтор начальной публикации")
        expected = {f"option_{i}": str(i) for i in range(count)}
        server.offline = True
        for i, c in enumerate(clients):
            write(path(c), dict(original, **{f"option_{i}": str(i)}))
            check(not c.cycle("save") and len(c.queue) == 1, "Сбой очереди")
        clients = [restart(c) for c in clients]
        check(all(len(c.queue) == 1 for c in clients), "Потеря очереди при перезапуске")
        server.offline = False
        # Один барьер перед отправкой. У каждого клиента свой файл SQLite и HTTP-подключение.
        # После публикации всех веток слияние выполняет один клиент.
        simultaneous(clients, lambda c: c.publish())
        lead = clients[0]
        check(len(lead.inventory().tips[pid]) == count, "Пропала независимая ветка")
        sync(lead)
        check(len(lead.h.tips[pid]) == 1, "Нет общей вершины")
        merged = dict(original, **expected)
        check(lead.h.latest(pid)["payload"] == merged, "Неполное автоматическое слияние")
        clients = simultaneous(clients, apply_and_reopen)
        check(all(read(path(c)) == merged for c in clients), "Расхождение после слияния")
        for i, c in enumerate(clients):
            write(path(c), dict(merged, layer_height=f"0.{10 + i}"))
            c.capture()
        simultaneous(clients, lambda c: c.publish())
        lead = clients[0]
        h = lead.inventory()
        refs = h.tips[pid]
        check(len(refs) == count, "Потеря конфликтующей ветки")
        check(
            {h.rows[r]["payload"]["layer_height"] for r in refs} == {f"0.{10 + i}" for i in range(count)},
            "Не все значения в истории",
        )
        # Детерминированная имитация ручного выбора из двух показанных версий.
        for _ in range(count - 1):
            check(lead.cycle("load") and pid in lead.conflicts, "Пропущен конфликт")
            conflict = lead.conflicts[pid]
            check(set(conflict["fields"]) == {"layer_height"}, "Лишние спорные поля")
            pair = conflict["refs"][:2]
            left, right = [lead.h.rows[r]["payload"]["layer_height"] for r in pair]
            lead.resolve(pid, conflict["refs"], {"layer_height": "left" if left > right else "right"})
        sync(lead)
        clients = simultaneous(clients, apply_and_reopen)
        wanted = dict(merged, layer_height=f"0.{9 + count}")
        for c in clients:
            check(read(path(c)) == wanted and c.h.latest(pid)["payload"] == wanted, "Расхождение копий")
        versions = len(lead.inventory().versions(pid))
        check(
            versions == 4 * count - 1 == len(server.posts) == len(set(server.posts)),
            "Повтор или пропуск записи",
        )
        return dict(
            case="clients",
            clients=count,
            restored_queues=count,
            conflict_tips=len(refs),
            choices=count - 1,
            versions=versions,
            repeated_posts=0,
            queues=0,
            pending=0,
            total_s=elapsed(started),
            result="OK",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("bulk", "clients", "all"))
    parser.add_argument("--profiles", type=int, default=240)
    parser.add_argument("--clients", type=int, nargs="+", default=range(3, 11))
    args = parser.parse_args()
    if args.case in ("bulk", "all"):
        print(json.dumps(bulk(args.profiles)), flush=True)
    if args.case in ("clients", "all"):
        for n in args.clients:
            print(json.dumps(concurrent_clients(n)), flush=True)


if __name__ == "__main__":
    main()
