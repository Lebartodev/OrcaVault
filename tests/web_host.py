"""Временный тестовый Host для браузерного теста. Собственный транспорт через stdin/stdout."""

import json
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from assets import page
from files import read, write
from presenter import execute
from scheduler import Scheduler

from .fixtures import fixture, prepare
from .sample import seed
from .simulator import initialize, stand
from .stand import VaultMoon
from .test_ui import host


def main():
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        work = Path(tmp).resolve()
        moons, servers = {}, {}
        for slot in ("one", "two"):
            v = uuid4().hex
            initialize(work, v)
            moon, servers[slot] = stack.enter_context(stand(work, v))
            moons[slot] = VaultMoon(work, v, moon.port, "A")
        for name in "AB":
            prepare(work / name, moons["one"].vault, moons["one"].port)
            write(work / name / ".ov-stage-c", read(work / name / ".ov-stage-b"))
        seed(work, moons["one"])
        root = work / "A"
        write(root / "user/default/machine/OV Alt.json", fixture("machine", "OV Alt", inherits="OV Machine"))
        router = Scheduler(root, moons)
        info = host(root)
        extra = "process/OV Высокая детализация для тонкостенных деталей"
        info["criteria"] = {
            extra: {"compatible_printers": ["OV Alt"]},
            "filament/OV ABS": {"compatible_printers": ["OV Alt"]},
            "process/OV Spare": {"compatible_printers": ["OV Machine"]},
        }
        info["compatible"] = {
            "process/OV Child": True,
            "process/OV Parent": True,
            "process/OV Spare": True,
            "filament/OV ABS": False,
            "filament/OV PETG": True,
        }
        write(root / "user/default/process/Фигурки.json", fixture("process", "Фигурки", inherits="Missing"))
        print(json.dumps(page()), flush=True)
        for line in sys.stdin:
            req = json.loads(line)
            try:
                if req["action"] == "hello":
                    result = dict(hello=True, addresses={k: m.address for k, m in moons.items()}, **info)
                else:
                    if req["action"] == "switch_test":
                        slot = req["slot"]
                        info.update(slot=slot, active="OV Alt" if slot == "two" else "OV Machine")
                        info["compatible"]["filament/OV ABS"] = slot == "two"
                        info["compatible"][extra] = slot == "two"
                        req["action"] = "connect"
                    if req["action"] == "network_test":
                        req["slot"] = info["slot"]
                        servers[req["slot"]].offline = req["offline"]
                        req["action"] = "connect" if req.get("restart") else "manual"
                    result = execute(router, req, info)
            except ValueError as ex:
                result = dict(error=str(ex))
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
