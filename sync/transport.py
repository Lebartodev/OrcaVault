"""Moonraker Database Item. Фиксированный API без прокси, cookies и перенаправлений."""

# Загружаем кодек вместе с плагином. Иначе при первом getaddrinfo в рабочем потоке
# запись кэша idna и stringprep вызывает в Orca два запроса доступа к файлу без пути.
import encodings.idna  # noqa: F401
import json
import re
import socket
import sqlite3
import zlib
from contextlib import closing, contextmanager, nullcontext
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from ipaddress import ip_address
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from files import unique_fields
from history import LIMITS, boundary, check, cleanup_policy
from presets import require, uid
from rules import same

NS = "orcavault_stage_b"
PATH = "/server/database/item"
MAX_RESPONSE = 16 * 1024 * 1024
# Оставляем запас на метаданные устройств и различия в сериализации ответа.
MAX_INVENTORY_WRITE = MAX_RESPONSE - 512 * 1024


class Offline(Exception):
    pass


class MissingItem(ValueError):
    pass


def response_body(response):
    data = response.read(MAX_RESPONSE + 1)
    require(len(data) <= MAX_RESPONSE, "Превышен размер ответа")
    encoding = response.getheader("Content-Encoding", "identity").strip().lower()
    if encoding == "identity":
        return data
    require(encoding == "gzip", "Неверный ответ БД")
    # Ограничиваем объём при распаковке, до разбора JSON. Принимаем один целый поток.
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        body = decoder.decompress(data, MAX_RESPONSE + 1)
    except zlib.error:
        raise ValueError("Неверный ответ БД") from None
    require(len(body) <= MAX_RESPONSE, "Превышен размер ответа")
    require(decoder.eof and not decoder.unused_data, "Неверный ответ БД")
    return body


class Moon:
    # Удалять целые ключи разрешено только под общей блокировкой всех писателей.
    can_compact = True
    namespace = NS
    supports_limit = True
    secure = False
    host = "127.0.0.1"
    auth = None
    inventory_bytes = 0
    _connection = None
    _reuse = False

    def __init__(self, directory, vault, port):
        self.vault = uid(vault)
        self.guard_path = directory / (vault + ".guard")
        require(type(port) is int and 1024 <= port <= 65535, "Порт стенда")
        self.port = port
        self.address = "127.0.0.1:" + str(port)

    @contextmanager
    def guard(self):
        # Общая для клиентов стенда блокировка только на публикацию и физическую очистку.
        # Не приписываем реальному Moonraker атомарную условную запись.
        with closing(sqlite3.connect(self.guard_path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield

    def request(self, method, key=None, value=None):
        return self._exchange(method, key, value)

    def _missing(self, error, key):
        """Отличить отсутствующий ключ или namespace от общего отказа HTTP 404."""
        if not isinstance(error, dict) or error.get("code") != 404:
            return False
        message = error.get("message")
        if not isinstance(message, str):
            return False
        # При чтении отдельного ключа сервер может сообщить об отсутствии всего пространства.
        ns = rf"""['"]?{self.namespace}['"]?"""
        pattern = (
            rf"(?:namespace {ns} (?:not found|does not exist|not registered)|unknown namespace:? {ns})[.]?"
        )
        if re.fullmatch(pattern, message.strip(), re.I):
            return True
        if key is None:
            return False
        return bool(
            re.search(rf"\b{self.namespace}\b", message)
            and re.search(rf"\b{key}\b", message)
            and re.search(
                "not found|not exist|not registered|unknown namespace|not in database", message, re.I
            )
        )

    def _new_connection(self):
        connection = HTTPSConnection if self.secure else HTTPConnection
        return connection(self.host, self.port, timeout=5)

    def _exchange(self, method, key=None, value=None):
        require(method in ("GET", "POST", "DELETE") and (method == "GET" or key), "Неизвестная команда")
        params = dict(namespace=self.namespace)
        if key is not None:
            require(re.fullmatch(r"[a-z0-9_]{1,80}", key), "Недопустимый ключ")
            params["key"] = key
        path, body = PATH, None
        if method == "POST":
            body = json.dumps(dict(params, value=value), ensure_ascii=False, allow_nan=False).encode()
        else:
            path += "?" + urlencode(params)
        conn = self._connection or self._new_connection()
        self._connection = None
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if method == "GET" and key is None:
            headers["Accept-Encoding"] = "gzip"
        if self.auth:
            headers.update(self.auth)
        try:
            conn.request(method, path, body, headers)
            res = conn.getresponse()
            with closing(res):
                if res.status in (408, 429) or res.status >= 500:
                    raise Offline()
                require(res.status in (200, 404), f"Доступ к БД · HTTP {res.status}")
                data = response_body(res)
            if self._reuse and not res.will_close:
                self._connection = conn
            try:
                reply = json.loads(data, object_pairs_hook=unique_fields)
            except (ValueError, RecursionError):
                raise ValueError("Неверный ответ БД") from None
            require(isinstance(reply, dict), "Неверный ответ БД")
            if res.status == 404:
                if method == "GET" and self._missing(reply.get("error"), key):
                    raise MissingItem("Не найдено хранилище или ключ")
                raise ValueError("Доступ к БД · HTTP 404")
            result = reply.get("result")
            require(
                isinstance(result, dict)
                and result.get("namespace") == self.namespace
                and "key" in result
                and result["key"] == key
                and "value" in result,
                "Чужой ответ",
            )
            if method == "GET" and key is None:
                self.inventory_bytes = len(data)
            return result["value"]
        except (OSError, HTTPException) as exc:
            raise Offline() from exc
        finally:
            if self._connection is None:
                conn.close()

    def inventory(self):
        db = self.request("GET")
        require(
            isinstance(db, dict) and db.get("meta") == {"schema": 2, "vault": self.vault},
            "Схема или UUID хранилища изменились",
        )
        return db

    def reserve_revision(self, row):
        return True

    def put(self, key, value):
        self.request("POST", key, value)
        require(same(self.request("GET", key), value), "Проверка записи не пройдена")

    def put_limit(self, value):
        self.put("limit", value)

    def remove(self, key):
        self.request("DELETE", key)


class RemoteMoon(Moon):
    """Отдельное подключение с привязкой к UUID. Общей блокировки между ПК нет."""

    namespace = "orcavault"
    can_compact = False
    supports_limit = False
    verified_ip = None
    _probe = False

    def _disconnect(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _new_connection(self):
        conn = super()._new_connection()
        if self._reuse and self.named:
            # Меняем только TCP-адрес этого соединения. Host, SNI и проверка сертификата идут по имени.
            conn._create_connection = self._dial
        return conn

    def _dial(self, address, timeout, source_address):
        host, port = address
        sock = socket.create_connection((self._peer or host, port), timeout, source_address)
        try:
            peer = sock.getpeername()
            self._peer = peer[0] if len(peer) == 2 or not peer[3] else f"{peer[0]}%{peer[3]}"
        except OSError:
            sock.close()
            raise
        return sock

    @contextmanager
    def session(self):
        """Для известной базы проверяем UUID до чтения профилей по сохранённому IP."""
        self._reuse = True
        self._peer = self.verified_ip
        self._probe = self.named and self.vault is not None
        try:
            yield
        finally:
            self._reuse = self._probe = False
            self._disconnect()

    def __init__(self, address, vault=None, *, auth="trusted", secret=None, writable=False):
        require(
            isinstance(address, str) and not re.search(r"[\x00-\x20\x7f\s\\?#@]", address),
            "Некорректный адрес",
        )
        try:
            url = urlsplit(address)
            host, port = url.hostname, url.port
        except ValueError:
            raise ValueError("Некорректный адрес") from None
        require(
            url.scheme in ("https", "http")
            and url.path in ("", "/")
            and host
            and re.fullmatch(r"[a-z0-9][a-z0-9.:-]{0,252}", host)
            and port != 0
            and not url.netloc.endswith(":"),
            "Некорректный адрес",
        )
        self.secure = url.scheme == "https"
        self.host = host
        try:
            ip_address(host)
            self.named = False
        except ValueError:
            self.named = True
        self.port = port or (443 if self.secure else 80)
        self.address = url.scheme + "://" + url.netloc.lower()
        self.vault = uid(vault) if vault is not None else None
        self.writable = writable
        if auth == "trusted":
            require(secret is None, "Лишние реквизиты")
        else:
            require(
                auth in ("api-key", "jwt")
                and isinstance(secret, str)
                and re.fullmatch(r"[!-~]{1,4096}", secret),
                "Проверьте реквизиты",
            )
            require(self.secure or self.host in ("127.0.0.1", "::1"), "Для ключа требуется HTTPS")
            self.auth = {"X-Api-Key": secret} if auth == "api-key" else {"Authorization": "Bearer " + secret}

    def guard(self):
        # Между компьютерами нет общей блокировки. Каждая новая версия получает свой ключ.
        return nullcontext()

    def reserve_revision(self, row):
        """Оценка по последнему GET всего хранилища и ещё не перечитанным записям."""
        size = len(json.dumps({row["op"]: row}, ensure_ascii=True))
        if self.inventory_bytes + size > MAX_INVENTORY_WRITE:
            return False
        self.inventory_bytes += size
        return True

    def identify(self):
        cached = self._probe and self.verified_ip
        try:
            found = self._read_identity()
        except (Offline, ValueError) as exc:
            if isinstance(exc.__cause__, PermissionError):
                raise
            self.verified_ip = None
            if not cached:
                raise
            # Ровно одна повторная проверка по исходному имени. POST здесь никогда не повторяется.
            self._disconnect()
            self._peer = None
            found = self._read_identity()
        self._probe = False
        if self._reuse and self.named:
            self.verified_ip = self._peer
        return found

    def _read_identity(self):
        meta = self._exchange("GET", "meta")
        require(
            isinstance(meta, dict) and meta.get("schema") == 2 and set(meta) == {"schema", "vault"},
            "Схема или UUID хранилища изменились",
        )
        found = uid(meta["vault"])
        require(self.vault is None or self.vault == found, "Схема или UUID хранилища изменились")
        return found

    def initialize(self, *, confirmed=False):
        require(confirmed and self.writable and self.vault is None, "Нужно подтверждение")
        try:
            db = self._exchange("GET")
        except MissingItem:
            db = {}
        require(db == {}, "Хранилище уже существует")
        self.vault = uuid4().hex
        self._exchange("POST", "meta", {"schema": 2, "vault": self.vault})
        return self.identify()

    def put_limit(self, value, *, cleanup=False):
        """Старые числовые настройки не разрешают необратимую очистку."""
        require(self.supports_limit and self.writable and self.vault, "Запись в это хранилище запрещена")
        require(type(value) is int and value in LIMITS, "Подтвердите лимит")
        self.identify()
        policy = cleanup_policy(self.vault, value) if cleanup else value
        self._exchange("POST", "limit", policy)
        require(same(self.request("GET", "limit"), policy), "Проверка записи не пройдена")

    def compact_revision(self, row, limit):
        """Одна замена под тем же UUID, без окна между созданием маркера и удалением."""
        require(self.supports_limit and self.writable and self.vault, "Запись в это хранилище запрещена")
        op = row["op"]
        check(row, self.vault, op)
        marker = boundary(row)
        current = self.request("GET", op)
        if same(current, marker):
            return
        require(same(current, row), "Содержимое операции изменилось")
        self.identify()
        require(same(self.request("GET", "limit"), cleanup_policy(self.vault, limit)), "Повторите сверку")
        self._exchange("POST", op, marker)
        require(same(self.request("GET", op), marker), "Проверка записи не пройдена")

    def request(self, method, key=None, value=None):
        if method != "GET":
            require(
                method == "POST"
                and self.writable
                and self.vault
                and key
                and not (isinstance(value, dict) and "cut" in value)
                and re.fullmatch(r"(?:[a-f0-9]{32}|device_[a-f0-9]{32})", key),
                "Запись в это хранилище запрещена",
            )
        if method != "GET" or self._probe:
            self.identify()
        return self._exchange(method, key, value)
