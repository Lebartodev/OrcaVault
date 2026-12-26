"""Матрица аварийных выходов. Каждый опыт получает чистую папку и отдельный сервер."""

import json
import multiprocessing
import os
import tempfile
import time
from pathlib import Path
from uuid import uuid4

from client import Client
from files import profile_path, scan
from .fixtures import prepare
from history import History, revision
from presets import SYSTEM, require
from .simulator import initialize, stand
from transport import Moon

F = "filament/OV ABS"
NOW = 1800000000
SCENARIOS = {
    "send": [
        "sqlite_uncommitted",
        "outbox_commit",
        "before_post",
        "post_returned",
        "read_back",
        "ack_commit",
    ],
    "merge": ["merge_commit"],
    "apply": [
        "stage_commit",
        "file_flushed",
        "file_verified",
        "file_replaced",
        "file_read_back",
        "written_commit",
        "verify_commit",
        "loaded_commit",
    ],
    "rename": ["file_replaced", "written_commit", "source_removed", "sidecar_removed", "verify_commit"],
    "delete": ["written_commit", "source_removed", "sidecar_removed", "verify_commit"],
    "limit": ["cut_marker", "purge_item"],
    "expire": ["gone_marker", "purge_item"],
}


def open_client(root, moon, hit=lambda _: None):
    c = Client(root, moon, clock=lambda: NOW, hit=hit)
    c.host(SYSTEM, loaded={k: rec["base_dir"] for k, rec in scan(root)[0].items()})
    return c


def interrupt(root, vault, port, step):
    def hit(point):
        if point == step:
            os._exit(73)

    moon = Moon(root.parent, vault, port)
    c = open_client(root, moon, hit)
    c.cycle(closed=True)
    open_client(root, moon, hit).cycle()


def experiment(name, point):
    from .test_engine import edit

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        vault = uuid4().hex
        initialize(folder, vault)
        with stand(folder, vault) as (moon, server):
            root = folder / "A"
            prepare(root, vault, moon.port)
            c = open_client(root, moon)
            c.enroll([F])
            require(c.cycle(), "Нет начальной базы")
            pid = c.by_key()[F]
            prev = c.h.latest(pid)
            if name in ("rename", "delete"):
                sidecar = profile_path(root, F, False).with_suffix(".info")
                sidecar.write_text("test-only", encoding="utf-8")
            if name in ("send", "merge"):
                edit(c, F, nozzle_temperature=["255"])
            if name in ("apply", "merge"):
                field = (
                    dict(filament_flow_ratio=["0.96"])
                    if name == "merge"
                    else dict(nozzle_temperature=["255"])
                )
                rev = revision(
                    vault, pid, "other", NOW, "save", "filament", dict(prev["payload"], **field), [prev]
                )
                moon.put(rev["op"], rev)
            elif name == "rename":
                c.rename(pid, "OV Renamed", prev["op"], True)
            elif name in ("delete", "expire"):
                rev = revision(
                    vault,
                    pid,
                    "other",
                    NOW - 31 * 86400 if name == "expire" else NOW,
                    "detach" if name == "expire" else "drop",
                    "filament",
                    None,
                    [prev],
                )
                moon.put(rev["op"], rev)
            elif name == "limit":
                c.set_limit(10, True)
                for i in range(10):
                    prev = revision(
                        vault,
                        pid,
                        "other",
                        NOW,
                        "save",
                        "filament",
                        dict(prev["payload"], nozzle_temperature=[str(246 + i)]),
                        [prev],
                    )
                    moon.put(prev["op"], prev)
            child = multiprocessing.get_context("spawn").Process(
                target=interrupt, args=(root, vault, moon.port, point)
            )
            child.start()
            child.join(20)
            if child.is_alive():
                child.terminate()
                child.join()
            require(child.exitcode == 73, f"Точка не достигнута {point}, выход {child.exitcode}")
            before = len(History(moon.inventory(), vault).rows)
            for _ in range(2):
                require(open_client(root, moon).cycle(closed=True), "Не удалось восстановить запись")
                c = open_client(root, moon)
                require(c.cycle(), "Ошибка чтения после запуска")
            h = History(moon.inventory(), vault)
            local, errors = scan(root)
            require(
                not (errors or c.queue or c.pending or h.errors or c.conflicts), "Незавершённая операция"
            )
            require(len(server.posts) == len(set(server.posts)), "Повторная публикация")
            if name in ("rename", "delete"):
                require(not sidecar.exists(), "Остался старый файл .info")
            if name == "expire":
                require(h.gone == {pid: "detach"} and not h.rows and F in local, "Ошибка очистки")
            elif name == "delete":
                require(
                    F not in local and pid not in c.links and h.latest(pid)["event"] == "drop", "Удаление"
                )
            elif name == "rename":
                require(F not in local and c.by_key()["filament/OV Renamed"] == pid, "Переименование")
            else:
                data = local[F]["payload"]
                require(
                    data == h.latest(pid)["payload"] and data["nozzle_temperature"] == ["255"], "Данные"
                )
                require(len(h.rows) == {"merge": 4, "limit": 10}.get(name, 2), "Дубликаты")
                if name == "merge":
                    require(data["filament_flow_ratio"] == ["0.96"], "Слияние")
            return dict(
                exit=child.exitcode,
                versions_on_restart=before,
                versions_final=len(h.rows),
                repeated_post=0,
                queue=0,
                pending=0,
                status="OK",
            )


def main():
    report = Path(__file__).resolve().parent / "evidence/interruptions.jsonl"
    report.parent.mkdir(exist_ok=True)
    with report.open("w", encoding="utf-8") as file:
        for name, points in SCENARIOS.items():
            for point in points:
                row = dict(scenario=name, point=point)
                try:
                    row.update(experiment(name, point))
                except Exception as exc:
                    row.update(status="FAIL", reason=type(exc).__name__)
                    print(json.dumps(row), file=file, flush=True)
                    raise
                print(json.dumps(row), file=file, flush=True)
                print(name, point, "OK", flush=True)


if __name__ == "__main__":
    main()
