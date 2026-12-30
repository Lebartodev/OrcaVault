"""Синтетические данные для витрины. Вызывать только в новом пустом стенде."""

import time

from client import Client
from files import profile_path, read, write
from presets import require
from scheduler import Scheduler

from .fixtures import SYSTEM_KEYS, fixture


def seed(work, moon):
    root, other = work / "A", work / "B"
    require(not (root / "route.json").exists() and set(moon.inventory()) == {"meta"}, "Нужен новый стенд")
    name = "OV Высокая детализация для тонкостенных деталей"
    write(
        profile_path(root, "process/" + name, False),
        fixture("process", name, layer_height="0.12", wall_loops="4"),
    )
    write(
        profile_path(root, "filament/OV PETG", False),
        fixture("filament", "OV PETG", nozzle_temperature=["240"], filament_flow_ratio=["0.99"]),
    )
    past = int(time.time()) - 4200
    router = Scheduler(root, {"one": moon}, clock=lambda: past)
    router.select("one", "OV Machine")
    a = router.active
    a.host(SYSTEM_KEYS)
    a.enroll(["machine/OV Machine", "process/OV Child", "filament/OV ABS", "process/OV Spare"])
    require(a.cycle("enable"), "Ошибка подготовки профилей")
    past += 1200
    path = profile_path(root, "filament/OV ABS", False)
    write(path, dict(read(path), nozzle_temperature=["255"], pressure_advance=["0.040"]))
    require(a.cycle("save"), "Ошибка первой правки")
    past += 1200
    a.decide_remove([a.by_key()["process/OV Spare"]], "detach", True)
    require(a.cycle("detach"), "Ошибка подготовки корзины")
    past += 600
    bmoon = type(moon)(work, moon.vault, moon.port, "B")
    b = Client(other, bmoon, clock=lambda: past)
    b.host(SYSTEM_KEYS)
    write(
        profile_path(other, "process/OV Draft", False),
        fixture("process", "OV Draft", layer_height="0.28", wall_loops="2"),
    )
    b.enroll(["process/OV Draft"])
    require(b.cycle("enable"), "Ошибка клиента B")
    past += 600
    payload = dict(read(path), filament_flow_ratio=["0.96"], filament_colour=["#293D52"])
    del payload["pressure_advance"]
    write(path, payload)
    require(a.cycle("save") and not a.errors, "Ошибка второй правки")
    write(root / "appearance.json", {"theme": "auto", "lang": "ru"})
