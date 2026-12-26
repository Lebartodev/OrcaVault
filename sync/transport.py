"""Moonraker Database Item. Фиксированный API без прокси, cookies и перенаправлений."""

import json
import re
import sqlite3
from contextlib import contextmanager, closing, nullcontext
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from files import unique_fields
from rules import same

from presets import require, uid

NS = "orcavault_stage_b"
PATH = "/server/database/item"


class Offline(Exception):
    pass


class MissingItem(ValueError):
    pass


class Moon:
    namespace = NS
    secure = False
    host = "127.0.0.1"
    auth = None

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
        conn = (HTTPSConnection if self.secure else HTTPConnection)(self.host, self.port, timeout=5)
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.auth:
            headers.update(self.auth)
        try:
            conn.request(method, path, body, headers)
            res = conn.getresponse()
            if res.status in (408, 429) or res.status >= 500:
                raise Offline()
            require(res.status in (200, 404), f"Доступ к БД · HTTP {res.status}")
            data = res.read(16_777_217)
            require(len(data) <= 16_777_216, "Превышен размер ответа")
            try:
                reply = json.loads(data, object_pairs_hook=unique_fields)
            except (ValueError, RecursionError):
                raise ValueError("Неверный ответ БД") from None
            require(isinstance(reply, dict), "Неверный ответ БД")
            if res.status == 404:
                error = reply.get("error")
                msg = error.get("message") if isinstance(error, dict) else None
                # Для создания БД принимается только явное отсутствие всего namespace.
                ns = rf"""['"]?{self.namespace}['"]?"""
                if (
                    method == "GET"
                    and isinstance(msg, str)
                    and error.get("code") == 404
                    and (
                        (
                            key is None
                            and re.fullmatch(
                                rf"(?:namespace {ns} (?:not found|does not exist|not registered)|unknown namespace:? {ns})[.]?",
                                msg.strip(),
                                re.I,
                            )
                        )
                        or (
                            key
                            and re.search(r"\b" + self.namespace + r"\b", msg)
                            and re.search(r"\b" + key + r"\b", msg)
                            and re.search(
                                "not found|not exist|not registered|unknown namespace|not in database",
                                msg,
                                re.I,
                            )
                        )
                    )
                ):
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
            return result["value"]
        except (OSError, HTTPException) as exc:
            raise Offline() from exc
        finally:
            conn.close()

    def inventory(self):
        db = self.request("GET")
        require(
            isinstance(db, dict) and db.get("meta") == {"schema": 2, "vault": self.vault},
            "Схема или UUID хранилища изменились",
        )
        return db

    def put(self, key, value):
        self.request("POST", key, value)
        require(same(self.request("GET", key), value), "Проверка записи не пройдена")

    def remove(self, key):
        self.request("DELETE", key)


class RemoteMoon(Moon):
    """Отдельное подключение с привязкой к UUID. Общей блокировки между ПК нет."""

    namespace = "orcavault"
    can_compact = False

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
            self.auth = (
                {"X-Api-Key": secret} if auth == "api-key" else {"Authorization": "Bearer " + secret}
            )

    def guard(self):
        # Неизменяемые ревизии допускают независимые публикации. Очистка выключена.
        return nullcontext()

    def identify(self):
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

    def request(self, method, key=None, value=None):
        if method != "GET":
            require(
                method == "POST"
                and self.writable
                and self.vault
                and key
                and re.fullmatch(r"(?:[a-f0-9]{32}|device_[a-f0-9]{32})", key),
                "Запись в это хранилище запрещена",
            )
            self.identify()
        return self._exchange(method, key, value)
