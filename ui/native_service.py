"""Подключение и синхронизация в одном фоновом исполнителе, без объектов Host."""

import time
from contextlib import contextmanager, nullcontext
from ipaddress import ip_address

from client import Client
from files import checked, read, write
from presenter import ConnectedMoon, execute
from presets import key, require, uid
from scheduler import Scheduler
from transport import MissingItem, Offline, RemoteMoon

NATIVE_CHANGED = "Подключение сменилось"
NATIVE_ADDRESS = "Адрес не совпадает с активным принтером"
NATIVE_BINDING = "Проверьте сохранённые подключения"
NATIVE_CREATE = "Проверьте адрес и повторите создание хранилища"
NATIVE_VAULT = "Схема или UUID хранилища изменились"


class _NativeMoon(ConnectedMoon):
    """Проверять смену принтера даже между сверкой UUID и последующей записью."""

    def __init__(self, address, vault, device, changed, **credentials):
        super().__init__(address, vault, device, **credentials)
        self.changed = changed
        self.permission_pending = False
        self.initial = None

    def _exchange(self, method, key=None, value=None):
        require(not self.changed(), NATIVE_CHANGED)
        # Orca отклоняет запрос из потока до ответа на диалог. Не повторять его по таймеру.
        require(not self.permission_pending, "networkPermission")
        try:
            return super()._exchange(method, key, value)
        except Offline as exc:
            if not isinstance(exc.__cause__, PermissionError):
                self.verified_ip = None
                raise
            self.permission_pending = True
            raise ValueError("networkPermission") from exc.__cause__

    def fetch_inventory(self):
        # Снимок действует только для первой сверки внутри того же вызова connect.
        if self.initial is None:
            return super().fetch_inventory()
        db, self.initial = self.initial, None
        return db

    def discover(self):
        if self.vault:
            return self.identify()
        # Проверяем UUID и полный ответ до сохранения привязки и первой записи.
        try:
            self.vault = self.identify()
        except MissingItem:
            try:
                inventory = self.request("GET")
            except MissingItem:
                return None
            require(inventory == {}, NATIVE_VAULT)
            return None
        self.initial = self.fetch_inventory()
        return self.vault


class NativeService:
    def __init__(self, root, changed):
        self.device = uid(read(root / "installation.json")["device"])
        self.path = checked(root / "bindings.json")
        self.bindings = read(self.path) if self.path.is_file() else {}
        require(isinstance(self.bindings, dict), NATIVE_BINDING)
        self.ip_path = root / "addresses.json"
        self.ips = {}
        try:
            saved = read(self.ip_path, max_bytes=65536)
            for vault, binding in self.bindings.items():
                item = saved.get(vault) if isinstance(saved, dict) else None
                if isinstance(item, dict) and item.get("address") == binding["address"]:
                    ip = ip_address(item["ip"])
                    if str(ip) == item["ip"] and not ip.is_unspecified and not ip.is_multicast:
                        self.ips[vault] = dict(address=item["address"], ip=str(ip))
        except (OSError, KeyError, TypeError, ValueError, RecursionError):
            # Необязательный кеш не должен мешать обычному подключению по имени.
            self.ips.clear()
        self.router = Scheduler(root, {}, changed=changed, restore=False)
        self.confirmation = None
        self.reloaded = False
        addresses = set()
        for vault, item in self.bindings.items():
            address, auth = item["address"], item["auth"]
            require(
                set(item) == {"address", "auth"}
                and auth in ("trusted", "api-key", "jwt")
                and RemoteMoon(address).address == address
                and address not in addresses,
                NATIVE_BINDING,
            )
            addresses.add(address)
            uid(vault)
            # Для защищённого сервера ждём нового ввода секрета в этом сеансе.
            if auth == "trusted":
                self.router.moons[vault] = self._moon(address, vault)

    def refresh(self):
        """Под блокировкой каталога проверяем, не изменило ли другое окно общие данные."""
        router = self.router
        bindings = read(self.path) if self.path.is_file() else {}
        if bindings != self.bindings:
            previous = self.bindings
            moons = router.moons
            fresh = NativeService(router.root, router.changed)
            for vault, item in bindings.items():
                if previous.get(vault) == item and vault in moons:
                    fresh.router.moons[vault] = moons[vault]
            fresh.router.generation = router.generation + 1
            self.router, self.ips, self.bindings = fresh.router, fresh.ips, fresh.bindings
            self.confirmation = None
            self.reloaded = False
            return
        if router.path.is_file():
            saved = read(router.path)
            router.known = saved.get("known", {})
            manual = saved.get("manual", {})
            router.manual = dict.fromkeys(manual, "") if isinstance(manual, list) else manual
        if router.active and router.active.store.outdated():
            active = router.active
            router.active = Client(router.root, active.moon, router.clock, current=active.current)
            router.active.host(active.s["systems"], active.dirty, active.loaded)
            self.reloaded = True

    def _moon(self, address, vault, **credentials):
        moon = _NativeMoon(address, vault, self.device, self.router.changed, **credentials)
        item = self.ips.get(vault)
        if moon.named and item and item["address"] == address:
            moon.verified_ip = item["ip"]
        return moon

    def _remember(self, moon):
        vault = moon.vault
        if not vault or self.bindings.get(vault, {}).get("address") != moon.address:
            return
        cached = self.ips.get(vault)
        if moon.verified_ip:
            self.ips[vault] = dict(address=moon.address, ip=moon.verified_ip)
        else:
            self.ips.pop(vault, None)
        if self.ips.get(vault) == cached:
            return
        try:
            write(self.ip_path, self.ips, max_bytes=65536)
        except (OSError, ValueError):
            pass  # В памяти адрес по-прежнему действителен.

    @contextmanager
    def _connection(self, moon):
        try:
            with moon.session():
                yield
        finally:
            if self.router.moons.get(moon.vault) is moon:
                self._remember(moon)

    def _route(self, host):
        """Привязку восстанавливает только подтверждённая пара принтер — адрес."""
        router = self.router
        name, address = host["active"], host["address"]
        invalid = host.get("mismatch") or router.changed()
        known = router.known.get(name)
        saved = self.bindings.get(known)
        if invalid or not saved or address != router.manual.get(name, saved["address"]):
            known = None
        if router.active and (router.slot != known or router.printer != name):
            router.select(None, None)
        if self.confirmation:
            identity, deadline, _ = self.confirmation
            if invalid or (name, address) != identity[:2] or time.monotonic() >= deadline:
                self.confirmation = None
        require(not router.changed(), NATIVE_CHANGED)
        key("machine", name)
        if address and not invalid:
            require(RemoteMoon(address).address == address, NATIVE_ADDRESS)
        return known

    def _connect(self, req, host, known):
        previous, self.confirmation = self.confirmation, None
        router = self.router
        name, detected = host["active"], host["address"]
        require(req.get("active", name) == name and not host.get("mismatch"), NATIVE_ADDRESS)
        mode, auth = req.get("mode", "orca"), req.get("auth", "trusted")
        address = req.get("address") or (detected if auth == "trusted" else "")
        address = RemoteMoon(address).address
        if mode == "manual":
            require(address != detected and req.get("detected", "") == detected, NATIVE_ADDRESS)
            require(not detected or req.get("active") == name, NATIVE_ADDRESS)
        else:
            require(mode == "orca" and detected == address, NATIVE_ADDRESS)
        identity = (name, detected, address, mode, auth)
        pinned = next((v for v, b in self.bindings.items() if b["address"] == address), None)
        if req.get("previous") is not None or (known and known != pinned):
            # Изменение адреса сохраняет привязку к UUID. Не создаём другую БД вместо прежней.
            require(
                known
                and not pinned
                and req.get("previous") == self.bindings[known]["address"]
                and req.get("active") == name
                and req.get("detected") == detected
                and list(router.known.values()).count(known) == 1,
                NATIVE_VAULT,
            )
            pinned = known
        if req.get("create"):
            require(
                req["create"] is True and previous and previous[0] == identity and not pinned,
                NATIVE_CREATE,
            )
            moon = previous[2]
        else:
            moon = self._moon(address, pinned, auth=auth, secret=req.get("secret") or None)
        with self._connection(moon):
            if req.get("create"):
                vault = moon.initialize(confirmed=True)
                moon.put_limit(25, cleanup=True)
            else:
                try:
                    vault = moon.discover()
                except MissingItem:
                    raise ValueError(NATIVE_VAULT) from None
                if vault is None:
                    require(not router.changed(), NATIVE_CHANGED)
                    self.confirmation = identity, time.monotonic() + 60, moon
                    return dict(
                        createRequired=True, address=address, active=name, detected=detected, auth=auth
                    )
                require(vault not in self.bindings or vault == pinned, NATIVE_VAULT)
            return self._bind(moon, vault, host, mode, auth)

    def _bind(self, moon, vault, host, mode, auth):
        router, address = self.router, moon.address
        require(not router.changed(), NATIVE_CHANGED)
        updated = {**self.bindings, vault: dict(address=address, auth=auth)}
        if updated != self.bindings:
            write(self.path, updated)
            self.bindings = updated
        router.moons[vault] = moon
        try:
            return execute(
                router,
                dict(action="connect", mode=mode, slot=vault),
                dict(host, slot=vault if host["address"] else None),
            )
        finally:
            moon.initial = None

    def _session(self, vault):
        moon = self.router.moons.get(vault)
        return self._connection(moon) if moon else nullcontext()

    def _resume(self, host, vault):
        router = self.router
        if not router.active and vault in router.moons:
            router.select(vault, host["active"])
            self.reloaded = True
        if router.active and self.reloaded:
            self.reloaded = False
            client = router.active
            client.host(host["systems"], host["dirty"], host["loaded"])
            client.cycle("startup")

    def handle(self, req, host):
        vault = self._route(host)
        if req["action"] == "connect":
            result = self._connect(req, host, vault)
            if result.get("createRequired"):
                return result
            vault = self.router.slot
        else:
            # Вкладка приостанавливает опрос на время диалога создания.
            self.confirmation = None
            if req["action"] == "manual" and vault in self.router.moons:
                self.router.moons[vault].permission_pending = False
            with self._session(vault):
                self._resume(host, vault)
                slot = vault if host["address"] and self.router.active else None
                result = execute(self.router, req, dict(host, slot=slot))
        binding = self.bindings.get(vault, {})
        moon = self.router.moons.get(vault)
        result.update(
            detected="" if host.get("mismatch") else host["address"],
            mismatch=bool(host.get("mismatch")),
            auth=binding.get("auth", "trusted"),
            address=binding.get("address", ""),
            resolvedIp=moon.verified_ip if moon and result.get("online") else None,
        )
        return result

    def event(self, event_id, event, name, mode, host):
        vault = self._route(host)
        with self._session(vault):
            self._resume(host, vault)
            client = self.router.active
            if client and client.current():
                if event == "PresetSaved":
                    client.host(host["systems"], host["dirty"], host["loaded"])
                    key("machine", name)
                    self.router.event(event_id, event, name, mode)
                else:
                    self.router.host(dict(host, slot=vault))

    def tick(self):
        if self.confirmation and (self.router.changed() or time.monotonic() >= self.confirmation[1]):
            self.confirmation = None
        with self._session(self.router.slot):
            self.router.tick()
