"""Изолированное окружение страницы 0.5.1. Движок берётся из соседнего sync."""

import argparse
import os
import shutil
import socket
import subprocess
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

from assets import PLUGIN, render_plugin
from presenter import service, Presence
from transport import Moon
from .fixtures import CLIENTS, prepare, fixture
from files import checked, profile_path, read, write
from presets import require, uid
from scheduler import Scheduler
from .simulator import initialize, stand

WORK = Path(__file__).resolve().parent / ".work"


class VaultMoon(Presence, Moon):
    def __init__(self, directory, vault, port, name):
        super().__init__(directory, vault, port)
        self.setup(name, lambda: read(directory / name / ".ov-stage-c")["device"])


@contextmanager
def connection(work, vault, port, name):
    with stand(work, vault, port) as (moon, _):
        yield VaultMoon(work, vault, moon.port, name)


def install(root):
    require(read(root / ".ov-stage-c")["client"] == root.name, "Нет маркера клиента")
    folder = checked(root / PLUGIN)
    folder.mkdir(parents=True, exist_ok=True)
    code = render_plugin(root, root / "user/default")
    checked(folder / "orcavault.py").write_text(code, encoding="utf-8")
    write(folder / ".install_state.json", {"enabled": True})


def ensure_closed():
    # Проверка перед любыми изменениями профилей в уже установленном стенде.
    command = """
    $ErrorActionPreference = 'Stop'
    $pkg = Get-AppxPackage -Name OrcaSlicer.OrcaSlicer
    if ($pkg.Version.ToString() -ne '2.5.4.0') { throw 'Expected MSIX 2.5.4.0' }
    foreach ($p in Get-CimInstance Win32_Process -Filter "name='orca-slicer.exe'") {
        if (!$p.CommandLine -or $p.CommandLine.Contains($env:OV_WORK,[StringComparison]::OrdinalIgnoreCase)) {
            throw 'Close test OrcaSlicer first'
        }
    }
    """
    subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
        env=dict(os.environ, OV_WORK=str(WORK)),
        check=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "demo", "run", "install", "uninstall"))
    parser.add_argument("client", nargs="?", choices=CLIENTS)
    args = parser.parse_args()
    if args.action in ("init", "demo"):
        init()
        if args.action == "demo":
            from .sample import seed

            info = read(WORK / "endpoints.json")["one"]
            with connection(WORK, info["vault"], info["port"], "A") as moon:
                seed(WORK, moon)
        return
    require(args.client, "Укажите A или B")
    root = checked(WORK / args.client)
    require(read(root / ".ov-stage-c")["client"] == root.name, "Проверьте маркер")
    with checked(WORK / ".lock").open("a+b") as lock:
        import msvcrt

        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        ensure_closed()
        if args.action == "run":
            launch(root)
        elif args.action == "install":
            install(root)
        elif args.action == "uninstall":
            for name in ("orcavault.py", ".install_state.json"):
                checked(root / PLUGIN / name).unlink(missing_ok=True)


def init():
    checked(WORK).mkdir()
    endpoints = {}
    with ExitStack() as stack:
        for slot in ("one", "two"):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            vault, port = uuid4().hex, sock.getsockname()[1]
            initialize(WORK, vault)
            endpoints[slot] = dict(vault=vault, port=port)
            print(slot, f"127.0.0.1:{port}", vault[:8])
    write(WORK / "endpoints.json", endpoints)
    for client in CLIENTS:
        root = WORK / client
        prepare(root, **endpoints["one"])
        write(root / ".ov-stage-c", read(root / ".ov-stage-b"))
        write(
            profile_path(root, "machine/OV Alt", False),
            fixture(
                "machine",
                "OV Alt",
                print_host="127.0.0.1:" + str(endpoints["two"]["port"]),
                host_type="klipper",
                z_offset="0.02",
            ),
        )
        install(root)


def launch(root):
    require(checked(root / PLUGIN / "orcavault.py").is_file(), "Сначала установите сборку")
    exe = shutil.which("orca-slicer.exe")
    require(exe and checked(root / "OrcaSlicer.conf").is_file(), "Нет Orca или папки стенда")
    endpoints = read(WORK / "endpoints.json")
    with ExitStack() as stack:
        moons = {}
        for slot in ("one", "two"):
            info = endpoints[slot]
            moons[slot] = stack.enter_context(connection(WORK, uid(info["vault"]), info["port"], root.name))
        run = uuid4().hex
        mail = checked(root / "mail")
        addresses = {k: m.address for k, m in moons.items()}
        write(root / "session.json", dict(id=run, addresses=addresses))
        router = Scheduler(root, moons, changed=lambda: any(mail.glob(run + "-*.switch")))
        if router.active:
            router.active.cycle("startup", closed=True)
        env = dict(os.environ, WEBVIEW2_USER_DATA_FOLDER=str(checked(root / "wv2")))
        process = subprocess.Popen([exe, "--datadir", str(root)], cwd=root, env=env)
        print(root.name, addresses, "PID", process.pid, flush=True)
        sweep = time.monotonic()
        while process.poll() is None:
            service(router, run)
            router.tick()
            if time.monotonic() - sweep > 60:
                # Ответы страницы краткоживущие. Очередь и журнал находятся в SQLite.
                for path in mail.glob("*.done"):
                    if time.time() - path.stat().st_mtime > 60:
                        checked(path.with_suffix(".out")).unlink(missing_ok=True)
                        checked(path).unlink(missing_ok=True)
                sweep = time.monotonic()
            time.sleep(0.10)
        service(router, run)
        if router.active:
            router.active.cycle("shutdown")
        print("Orca exit", process.returncode)


if __name__ == "__main__":
    main()
