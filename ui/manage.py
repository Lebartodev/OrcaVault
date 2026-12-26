"""OrcaVault для Windows. Выберите конкретный каталог данных OrcaSlicer."""

import argparse
import getpass
import hashlib
import msvcrt
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sync"))

from assets import PLUGIN, VERSION, render_plugin
from files import checked, profile_dir, read, write
from presenter import ConnectedMoon, service
from presets import key, require, uid
from scheduler import Scheduler
from transport import MissingItem, Offline, RemoteMoon

AUTH = ("trusted", "api-key", "jwt")


def ensure_closed():
    command = """
    $ErrorActionPreference = 'Stop'
    if ((Get-AppxPackage -Name OrcaSlicer.OrcaSlicer).Version.ToString() -ne '2.5.4.0') {exit 2}
    if (Get-CimInstance Win32_Process -Filter "name='orca-slicer.exe'") {exit 3}
    """
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command], capture_output=True, timeout=20
    )
    require(result.returncode == 0, "Закройте все окна OrcaSlicer и проверьте MSIX 2.5.4.0")


def directory(data):
    require(
        checked(data).is_dir() and checked(data / "OrcaSlicer.conf").is_file(),
        "Укажите полный путь к каталогу с OrcaSlicer.conf",
    )
    return checked(data / ".orcavault")


@contextmanager
def exclusive(root):
    with checked(root / "worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise ValueError("Остановите другой исполнитель OrcaVault") from None
        yield


def plugin_files(root):
    folder = checked(root.parent / PLUGIN)
    return checked(folder / "orcavault.py"), checked(folder / ".install_state.json")


def installed(root):
    record = read(root / "installation.json")
    uid(record["device"])
    require(profile_dir(root).is_dir(), "Папка профилей недоступна")
    plugin, _ = plugin_files(root)
    require(
        record["sha256"]
        and plugin.is_file()
        and hashlib.sha256(plugin.read_bytes()).hexdigest() == record["sha256"],
        "Адаптер отсутствует или изменён. Проверьте установку",
    )
    return record


def recover_installation(root):
    """Довести транзакцию до конца только при совпадении ожидаемого файла."""
    intent = checked(root / "install.pending.json")
    if not intent.is_file():
        return
    change = read(intent)
    plugin, state = plugin_files(root)
    actual = hashlib.sha256(plugin.read_bytes()).hexdigest() if plugin.exists() else None
    record = change["next"]
    if actual == record["sha256"]:
        if actual is None:
            state.unlink(missing_ok=True)
            if plugin.parent.is_dir() and not any(plugin.parent.iterdir()):
                plugin.parent.rmdir()
        elif not state.exists():
            write(state, {"enabled": True}, create=True)
        write(root / "installation.json", record)
    else:
        require(actual == change["before"], "Адаптер изменён во время установки")
    intent.unlink()


def install(data, account):
    root = directory(data)
    require(re.fullmatch(r"default|[0-9]{1,32}", account), "Недопустимая папка профилей")
    profiles = checked(data / "user" / account)
    require(profiles.is_dir(), "Папка профилей недоступна")
    ensure_closed()
    plugin, _ = plugin_files(root)
    marker = checked(root / "installation.json")
    intent = checked(root / "install.pending.json")
    if not root.exists():
        require(not plugin.parent.exists(), "Занята папка установки")
        root.mkdir()
    elif not marker.exists() and not intent.exists():
        require(all(p.name == "worker.lock" for p in root.iterdir()), "Занята папка установки")
    with exclusive(root):
        recover_installation(root)
        previous = read(marker) if marker.exists() else {}
        require(previous.get("account", account) == account, "Смена аккаунта требует отдельной установки")
        if previous.get("sha256"):
            installed(root)
        else:
            require(
                not plugin.parent.exists() or not any(plugin.parent.iterdir()), "Занята папка установки"
            )
        device = uid(previous["device"]) if previous else uuid4().hex
        raw = render_plugin(root, profiles, installed=True).encode("utf-8")
        record = dict(
            device=device, account=account, version=VERSION, sha256=hashlib.sha256(raw).hexdigest()
        )
        write(intent, dict(before=previous.get("sha256"), next=record), create=True)
        plugin.parent.mkdir(parents=True, exist_ok=True)
        checked(root / "mail").mkdir(exist_ok=True)
        temp = checked(root / ("plugin-" + uuid4().hex + ".tmp"))
        try:
            with temp.open("xb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            if previous.get("sha256"):
                installed(root)
                temp.replace(plugin)
            else:
                temp.rename(plugin)
        finally:
            temp.unlink(missing_ok=True)
        recover_installation(root)
        installed(root)
    return root


def uninstall(root):
    with exclusive(root):
        ensure_closed()
        recover_installation(root)
        if read(root / "installation.json")["sha256"] is None:
            return
        record = installed(root)
        plugin, _ = plugin_files(root)
        write(
            root / "install.pending.json",
            dict(before=record["sha256"], next=dict(record, sha256=None)),
            create=True,
        )
        installed(root)
        plugin.unlink()
        recover_installation(root)


def credentials(address, mode):
    endpoint = RemoteMoon(address)
    require(mode in AUTH, "Проверьте режим доступа")
    if mode == "trusted":
        return {}
    require(endpoint.secure or endpoint.host in ("127.0.0.1", "::1"), "Для ключа требуется HTTPS")
    require(sys.stdin.isatty() and sys.stdin is sys.__stdin__, "Нужна интерактивная консоль")
    return dict(auth=mode, secret=getpass.getpass(mode + " · " + endpoint.address + " > "))


def bindings(root):
    path = checked(root / "bindings.json")
    return read(path) if path.is_file() else {}


def bind(root, address, vault, mode):
    with exclusive(root):
        installed(root)
        moon = RemoteMoon(address, uid(vault), **credentials(address, mode))
        moon.identify()
        saved = bindings(root)
        require(
            all(k == vault or v["address"] != moon.address for k, v in saved.items()),
            "По этому адресу уже привязано другое хранилище",
        )
        require(
            vault not in saved or saved[vault]["address"] == moon.address,
            "Для этого UUID уже указан другой адрес",
        )
        saved[vault] = dict(address=moon.address, auth=mode)
        write(root / "bindings.json", saved)


class LiveRouter(Scheduler):
    """После запуска и смены принтера ждём подтверждения от Host."""

    def __init__(self, root, moons, **kwargs):
        self.ready = False
        self.unconfirmed = set(checked(root / "mail").glob("*.switch"))
        super().__init__(root, moons, **kwargs)

    def select(self, slot, printer, *, mode=None, detected=""):
        self.ready = False
        super().select(slot, printer, mode=mode, detected=detected)

    def matches(self, host, slot):
        if host.get("mismatch"):
            return False
        if host["slot"] is None:
            return host["active"] in self.manual
        return host["slot"] == slot

    def host(self, host):
        name = host["active"]
        if self.printer != name or (self.active and not self.matches(host, self.slot)):
            self.select(None, name)
        known = self.known.get(name)
        if not self.active and known and self.matches(host, known):
            self.select(known, name)
        super().host(host)
        if self.active:
            self.ready = True
            # Только снимок Host может снять блокировку от прерванного сеанса.
            for path in self.unconfirmed:
                checked(path).unlink(missing_ok=True)
            self.unconfirmed.clear()

    def observed_event(self, event_id, envelope):
        name = envelope["active"]
        if (
            envelope["event"] == "PresetSelected"
            or name != self.printer
            or not self.matches(envelope, self.slot)
        ):
            self.select(None, None)
            return
        if self.ready and self.active and envelope["event"] == "PresetSaved":
            try:
                key("machine", envelope["name"])
            except ValueError:
                self.active.log("Недопустимое имя", notice=True)
                self.active.commit()
                return
            self.event(event_id, "PresetSaved", envelope["name"], envelope["mode"])

    def tick(self):
        if self.ready:
            super().tick()


def router_for(root, run):
    record = installed(root)
    require(record["version"] == VERSION, "Обновите адаптер командой install")
    moons = {}
    for vault, info in bindings(root).items():
        address = info["address"]
        moons[vault] = ConnectedMoon(
            address, uid(vault), record["device"], **credentials(address, info["auth"])
        )
    require(moons, "Сначала привяжите хранилище командой bind")
    mail = checked(root / "mail")
    return LiveRouter(root, moons, changed=lambda: any(mail.glob(run + "-*.switch")))


@contextmanager
def session(root):
    with exclusive(root):
        run = uuid4().hex
        router = router_for(root, run)
        marker = checked(root / "session.json")
        write(marker, dict(id=run, addresses={k: m.address for k, m in router.moons.items()}))
        try:
            yield router, run
        finally:
            marker.unlink(missing_ok=True)


def serve(root):
    with session(root) as (router, run):
        print("Исполнитель запущен. Откройте вкладку OrcaVault. Для остановки нажмите Ctrl+C.", flush=True)
        sweep = time.monotonic()
        while True:
            service(router, run)
            router.tick()
            if time.monotonic() - sweep > 60:
                for done in checked(root / "mail").glob("*.done"):
                    if time.time() - done.stat().st_mtime > 60:
                        checked(done.with_suffix(".out")).unlink(missing_ok=True)
                        checked(done).unlink(missing_ok=True)
                sweep = time.monotonic()
            time.sleep(0.10)


def apply(root):
    with exclusive(root):
        ensure_closed()
        require(
            not any(checked(root / "mail").glob("*.switch")),
            "Смена принтера не подтверждена. Откройте вкладку OrcaVault",
        )
        router = router_for(root, uuid4().hex)
        c = router.active
        require(c is not None, "Сначала выберите принтер во вкладке OrcaVault")
        c.moon.identify()
        c.hit = lambda step: ensure_closed() if step in ("before_retire", "file_verified") else None
        require(c.cycle("apply", closed=True), "Не удалось сверить данные. Проверьте журнал")
        require(not c.errors, "Некоторые профили отложены. Проверьте вкладку OrcaVault")
        return len(c.pending)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("install", "uninstall", "check", "init-vault", "bind", "serve", "apply"):
        cmd = actions.add_parser(name, allow_abbrev=False)
        if name not in ("check", "init-vault"):
            cmd.add_argument("--data-dir", type=Path, required=True)
        if name in ("check", "init-vault", "bind"):
            cmd.add_argument("--url", required=True)
            cmd.add_argument("--auth", choices=AUTH, default="trusted")
        if name == "install":
            cmd.add_argument("--account", required=True)
        if name == "bind":
            cmd.add_argument("--vault", required=True)
        if name == "init-vault":
            cmd.add_argument("--confirm-create", action="store_true", required=True)
        if name in ("serve", "apply"):
            cmd.add_argument("--allow-sync", action="store_true", required=True)
    return parser.parse_args()


def main():
    args = parse_args()
    action = args.action
    if action in ("check", "init-vault"):
        moon = RemoteMoon(args.url, writable=action == "init-vault", **credentials(args.url, args.auth))
        print(moon.identify() if action == "check" else moon.initialize(confirmed=args.confirm_create))
    elif action == "install":
        install(args.data_dir, args.account)
        print("Вкладка установлена", VERSION)
    else:
        root = directory(args.data_dir)
        if action == "uninstall":
            uninstall(root)
            print("Вкладка удалена. Локальные данные сохранены.")
        elif action == "bind":
            bind(root, args.url, args.vault, args.auth)
            print("UUID подтверждён")
        elif action == "serve":
            serve(root)
        elif action == "apply":
            print("Ожидают подтверждения Host", apply(root))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Исполнитель остановлен")
    except MissingItem:
        sys.exit("Хранилище или ключ не найдены. Проверьте адрес и состояние БД.")
    except Offline:
        sys.exit("Нет связи с Moonraker. Проверьте сеть и сертификат.")
    except (OSError, KeyError, TypeError, subprocess.SubprocessError, ValueError) as exc:
        sys.exit(str(exc) if type(exc) is ValueError else "Проверьте доступ, установку и формат файлов")
