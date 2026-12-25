"""Файлы одного изолированного клиента и его тестового хранилища."""
import json
import os
from uuid import uuid4

from presets import SYSTEM, digest, key, public, require


def checked(path):
    require(path.is_absolute() and path.resolve() == path and not path.is_symlink()
            and not path.is_junction(), "Перенаправленный путь")
    return path


def unique_fields(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Повторяющееся поле JSON")
    return data


def read(path):
    require(checked(path).stat().st_size <= 16_777_216, "Превышен размер файла стенда")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_fields)


def write(path, value, *, create=False, hit=lambda _: None, expected=None):
    checked(path).parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("ov-" + uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
        hit("file_flushed")
        require(read(temp) == value, "Ошибка проверки временного файла")
        hit("file_verified")
        if create:
            require(not path.exists(), "Файл уже существует")
            temp.rename(path)  # Windows откажет, если цель уже существует.
        else:
            if expected is not None:
                require(digest(read(path)) == expected, "Исходный файл изменился")
            temp.replace(checked(path))
        hit("file_replaced")
        require(read(path) == value, "Ошибка повторного чтения файла")
    finally:
        temp.unlink(missing_ok=True)


def profile_dir(root):
    if root.name == ".orcavault":
        account = read(root / "installation.json")["account"]
        require(account == "default" or (account.isascii() and account.isdecimal()), "Проверьте папку профилей")
        return checked(root.parent / "user" / account)
    return checked(root / "user/default")


def profile_path(root, k, base_dir):
    kind, name = k.split("/")
    require(key(kind, name) == k and type(base_dir) is bool, "Некорректный путь")
    folder = profile_dir(root) / kind
    return checked((folder / "base" if base_dir else folder) / (name + ".json"))


def scan(root, loaded=None):
    records, issues, seen = {}, {}, {}
    user = profile_dir(root)
    for kind in SYSTEM:
        folder = checked(user / kind)
        for directory in (folder, checked(folder / "base")):
            for path in directory.glob("*.json"):
                try:
                    k = key(kind, path.stem)
                except ValueError:
                    issues[kind + "/(?)"] = "Недопустимое имя"
                    continue
                base_dir = directory != folder
                if k.casefold() in seen:
                    issues[k] = issues[seen[k.casefold()]] = "Несколько файлов одного имени"
                    continue
                seen[k.casefold()] = k
                try:
                    raw = read(path)
                    payload = public(kind, raw)
                    require(payload["name"] == path.stem, "Имя не совпадает с файлом")
                    records[k] = dict(payload=payload, base_dir=base_dir, original=digest(raw))
                    if loaded is not None and loaded.get(k) != base_dir:
                        issues[k] = "Orca не загрузила этот файл"
                except (ValueError, OSError, RecursionError):
                    issues[k] = "Проверьте JSON, ID, версию и допустимые поля"
    if loaded is not None:
        for k in loaded.keys() - records.keys():
            issues.setdefault(k, "В Orca есть профиль без проверенного файла")
    return records, issues

