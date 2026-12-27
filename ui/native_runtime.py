"""У каждого окна свой Host. Изменять общую очередь может один исполнитель за раз."""

import os
import sqlite3
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Lock, Thread
from time import sleep
from uuid import uuid4

from files import checked, read, valid_account, write
from finish import finish_pending
from native_service import NativeService
from presets import require, uid
from transport import Offline

ACCOUNT_ERROR = "Откройте пользовательский профиль одного аккаунта и повторите проверку"
WORKER_ERROR = "Проверьте версию OrcaVault в других окнах и повторите попытку"
STATE_ERROR = "Проверьте папку профилей и состояние OrcaVault"
LEGACY_ERROR = "Остановите старый исполнитель и удалите предыдущий адаптер OrcaVault"
NETWORK_ERROR = "Проверьте адрес, доступ к сети и состояние Moonraker"


def storage_context(storage):
    """Orca 2.5.4 добавляет _subscribed/<аккаунт> перед ключом облачного плагина."""
    path = checked(Path(storage))
    require(path.name != "_subscribed", STATE_ERROR)
    base = path.parent
    owner = None
    if base.parent.name == "_subscribed":
        owner = base.name
        require(valid_account(owner) and owner != "default", ACCOUNT_ERROR)
        base = base.parent.parent
    require(base.name == "plugin_data" and base.parent.name == "orca_plugins", STATE_ERROR)
    return checked(base.parent.parent), owner


def account_folder(data, accounts, owner=None):
    user = checked(data / "user")
    require(user.is_dir(), ACCOUNT_ERROR)
    if owner is not None:
        require(not accounts or accounts == {user / owner}, ACCOUNT_ERROR)
        accounts = {user / owner}
    candidates = accounts or {p for p in user.iterdir() if p.is_dir() and valid_account(p.name)}
    require(len(candidates) == 1, ACCOUNT_ERROR)
    folder = checked(next(iter(candidates)))
    name = folder.name
    require(folder.parent == user and folder.is_dir(), ACCOUNT_ERROR)
    require(valid_account(name), ACCOUNT_ERROR)
    return name


def lock_file(path):
    lock = checked(path).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise ValueError(WORKER_ERROR) from None
    return lock


def initialize_native(root, account, version):
    marker = checked(root / "installation.json")
    old = root.parent / "orca_plugins/orcavault/orcavault.py"
    require(not old.exists() and not (root / "install.pending.json").exists(), LEGACY_ERROR)
    if marker.is_file():
        record = read(marker)
        require(record["account"] == account, ACCOUNT_ERROR)
        device = uid(record["device"])
    else:
        require(not any(root.glob("*.sqlite")) and not (root / "bindings.json").exists(), STATE_ERROR)
        record, device = {}, uuid4().hex
    current = dict(version=version, account=account, device=device, native=True, sha256=None)
    if current != record:
        write(marker, current, create=not record)


class NativeWorker:
    """Объекты Host сюда не попадают. Смена принтера отзывает уже поставленные задачи."""

    def __init__(self, data, version, cloud_account=None):
        self.root = checked(data / ".orcavault")
        self.version = version
        self.cloud_account = cloud_account
        self.inbox, self.outbox = Queue(maxsize=32), Queue()
        self.gate = Lock()
        self.epoch = self.running = 0
        self.context = self.service = self.lease = self.thread = None
        self.stopped = self.finishing = False
        self.restart_notice = None
        self.language = "auto"

    def start(self, accounts):
        if self.thread:
            require(self.thread.is_alive(), STATE_ERROR)
            return
        self.root.mkdir(exist_ok=True)
        self.account = account_folder(self.root.parent, accounts, self.cloud_account)
        try:
            owner = lock_file(self.root / "worker.lock")
        except ValueError:
            marker = self.root / "installation.json"
            require(marker.is_file(), WORKER_ERROR)
            info = read(marker)
            require(info["version"] == self.version and info["account"] == self.account, WORKER_ERROR)
        else:
            with owner:
                for path in self.root.glob("session-*.lock"):
                    try:
                        lock_file(path).close()
                        path.unlink(missing_ok=True)
                    except (ValueError, OSError):
                        continue
                initialize_native(self.root, self.account, self.version)
        if not self.lease:
            self.lease = lock_file(self.root / f"session-{os.getpid()}-{uuid4().hex}.lock")
        self.service = NativeService(self.root, self.changed)
        thread = Thread(target=self._run, name="OrcaVault", daemon=True)
        try:
            thread.start()
        except Exception:
            self._release()
            self.lease = None
            raise
        self.thread = thread

    def changed(self):
        return (self.stopped and not self.finishing) or self.running != self.epoch

    def invalidate(self):
        self.epoch += 1
        self.context = None

    def observe(self, host):
        require(host["accounts"] in (set(), {self.root.parent / "user" / self.account}), ACCOUNT_ERROR)
        signature = (host["active"], host["address"], host["mismatch"], host["dirty"])
        if self.context != signature:
            self.epoch += 1
            self.context = signature
        return self.epoch

    def submit(self, request, host):
        require(not self.stopped and self.thread is not None, STATE_ERROR)
        try:
            self.inbox.put_nowait((self.observe(host), request, host))
        except Full:
            self.invalidate()
            raise ValueError(STATE_ERROR) from None

    def _update_notice(self):
        # В UI передаём только итог проверки. Коллекции клиента принадлежат исполнителю.
        client = self.service.router.active
        if client and any(j.get("phase") in ("staged", "written") for j in client.pending.values()):
            self.restart_notice = self.running, client.vault, self.language, client.online
        else:
            self.restart_notice = None

    def _process(self, epoch, request, host):
        if self.running != epoch:
            self.service.confirmation = None
        self.running = epoch
        try:
            require(not self.changed(), "Подключение сменилось")
            if "action" not in request:
                self.service.event(*request["event"], host)
                return
            result = self.service.handle(request, host)
            if "prefs" in result:
                self.language = result["prefs"]["lang"]
        except ValueError as exc:
            result = dict(error=str(exc) if type(exc) is ValueError else STATE_ERROR)
        except (Offline, PermissionError):
            result = dict(error=NETWORK_ERROR)
        except Exception:
            result = dict(error=STATE_ERROR)
        if "requestId" in request:
            self._update_notice()
            self.outbox.put((epoch, dict(result, requestId=request["requestId"])))

    def _turn(self, work):
        client = self.service.router.active
        if not work and not self.service.confirmation and (not client or not client.due()):
            return
        while not self.stopped:
            try:
                lock = lock_file(self.root / "worker.lock")
            except ValueError:
                if not work:
                    return
                sleep(0.03)
                continue
            with lock:
                if self.stopped:
                    return
                try:
                    self.service.refresh()
                except (ValueError, KeyError, OSError, sqlite3.Error):
                    if work and "requestId" in work[1]:
                        self.outbox.put((work[0], dict(requestId=work[1]["requestId"], error=STATE_ERROR)))
                    self.invalidate()
                    return
                if work:
                    self._process(*work)
                if self.changed():
                    self.service.confirmation = None
                else:
                    self.service.tick()
                    self._update_notice()
            return

    def _run(self):
        try:
            while not self.stopped:
                try:
                    work = self.inbox.get(timeout=1)
                except Empty:
                    work = None
                with self.gate:
                    if self.stopped:
                        break
                    try:
                        self._turn(work)
                    except (OSError, ValueError, sqlite3.Error, Offline):
                        self.invalidate()
                    del work
        finally:
            with self.gate:
                self._release()

    def _release(self):
        if self.lease and not self.lease.closed:
            self.lease.close()
            Path(self.lease.name).unlink(missing_ok=True)

    def _finish(self):
        client = self.service.router.active
        if (
            not client
            or not client.pending
            or read(self.root / "installation.json")["account"] != self.account
        ):
            return
        for path in self.root.glob("session-*.lock"):
            if path != Path(self.lease.name):
                lock_file(path).close()
        self.finishing = True
        try:
            finish_pending(client)
        finally:
            self.finishing = False

    def stop(self, exiting):
        # Не ждём HTTP при выходе. При занятом исполнителе план останется в SQLite.
        if not self.gate.acquire(blocking=False):
            self.stopped = True
            return
        try:
            if self.stopped:
                return
            self.stopped = True
            if exiting and self.thread and self.inbox.empty():
                try:
                    with lock_file(self.root / "worker.lock"):
                        self._finish()
                except (ValueError, KeyError, OSError, sqlite3.Error):
                    # При неоднозначном состоянии или параллельной работе оставляем план в SQLite.
                    return
        finally:
            self._release()
            self.gate.release()
            if self.inbox.empty():
                self.inbox.put_nowait(None)
