"""Файлы одного изолированного клиента и его тестового хранилища."""

import json
import os
import re
from uuid import uuid4

from presets import SYSTEM, digest, key, public, require

MAX_FILE = 16 * 1024 * 1024


def checked(path):
    require(
        path.is_absolute() and path.resolve() == path and not path.is_symlink() and not path.is_junction(),
        "Перенаправленный путь",
    )
    return path


def unique_fields(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Повторяющееся поле JSON")
    return data


def read(path, *, max_bytes=MAX_FILE):
    require(checked(path).stat().st_size <= max_bytes, "Превышен размер файла стенда")
    # При первом чтении utf-8-sig вызывает запись кэша кодека и запрос Orca без пути.
    text = path.read_text(encoding="utf-8").removeprefix("\ufeff")
    return json.loads(text, object_pairs_hook=unique_fields)


def write(path, value, *, create=False, hit=lambda _: None, expected=None, max_bytes=MAX_FILE):
    checked(path).parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("ov-" + uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
        hit("file_flushed")
        require(read(temp, max_bytes=max_bytes) == value, "Ошибка проверки временного файла")
        hit("file_verified")
        if create:
            require(not path.exists(), "Файл уже существует")
            temp.rename(path)  # Windows откажет, если цель уже существует.
        else:
            if expected is not None:
                require(digest(read(path)) == expected, "Исходный файл изменился")
            temp.replace(checked(path))
        hit("file_replaced")
        require(read(path, max_bytes=max_bytes) == value, "Ошибка повторного чтения файла")
    finally:
        temp.unlink(missing_ok=True)


def valid_account(name):
    return isinstance(name, str) and bool(
        re.fullmatch(r"default|[0-9]{1,32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", name)
    )


def profile_dir(root):
    if root.name == ".orcavault":
        account = read(root / "installation.json")["account"]
        require(valid_account(account), "Проверьте папку профилей")
        return checked(root.parent / "user" / account)
    return checked(root / "user/default")


def profile_path(root, k, base_dir):
    kind, name = k.split("/")
    require(key(kind, name) == k and type(base_dir) is bool, "Некорректный путь")
    folder = profile_dir(root) / kind
    return checked((folder / "base" if base_dir else folder) / (name + ".json"))


def _profile_files(root):
    user = profile_dir(root)
    for kind in SYSTEM:
        folder = checked(user / kind)
        for directory in (folder, checked(folder / "base")):
            for path in directory.glob("*.json"):
                yield kind, path, directory != folder


def _protect_parent(protected, kind, raw):
    parent = raw.get("inherits", "") if isinstance(raw, dict) else None
    if not isinstance(parent, str):
        # Если зависимость прочесть нельзя, надо сохранить все базы этого типа.
        protected.add(kind)
    elif parent:
        protected.add(kind + "/" + parent.casefold())


def scan(root, loaded=None, *, protected=None, mismatches=None):
    """Собрать публичные поля и при необходимости защитить родителей исключённых файлов."""
    records, issues, seen = {}, {}, {}
    if protected is None:
        protected = set()
    for kind, path, base_dir in _profile_files(root):
        try:
            k = key(kind, path.stem)
        except ValueError:
            issues[kind + "/(?)"] = "Недопустимое имя"
            protected.add(kind)
            continue
        if k.casefold() in seen:
            issues[k] = issues[seen[k.casefold()]] = "Несколько файлов одного имени"
            protected.add(kind)
            continue
        seen[k.casefold()] = k
        raw = None
        try:
            raw = read(path)
            payload = public(kind, raw)
            if payload["name"] != path.stem:
                issues[k] = "Имя не совпадает с файлом"
                if mismatches is not None:
                    mismatches[k] = dict(displayName=payload["name"], fileParent=payload.get("inherits"))
                _protect_parent(protected, kind, raw)
                continue
            records[k] = dict(
                payload=payload, base_dir=base_dir, original=digest(raw), modified=int(path.stat().st_mtime)
            )
            if loaded is not None and loaded.get(k) != base_dir:
                issues[k] = "Orca не загрузила этот файл"
        except (ValueError, OSError, RecursionError):
            issues[k] = "Проверьте JSON, ID, версию и допустимые поля"
            _protect_parent(protected, kind, raw)
    if loaded is not None:
        for k in loaded.keys() - records.keys():
            issues.setdefault(k, "В Orca есть профиль без проверенного файла")
    return records, issues
