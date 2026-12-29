"""Локальная копия сохранённого пресета конкретного окна. Только в потоке Host."""

import re
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from files import checked, profile_path, read
from presets import private_field, public, require
from rules import same
from store import copy_bases, save_copy

_private_option = lru_cache(maxsize=4096)(private_field)


def saved_preset(group, title):
    # find_preset() для активного имени отдаёт редактор, включая изменения после сохранения.
    if hasattr(group, "selected_preset"):
        selected = group.selected_preset()
        if selected.name == title:
            return selected
    return group.find_preset(title)


def saved_settings(preset):
    # В памяти Orca находятся и унаследованные параметры. Не записываем их целиком в JSON.
    return {k: preset.config_value(k) for k in preset.config_keys() if not _private_option(k)}


def matches_setting(value, serialized):
    if same(value, serialized):
        return True
    if not isinstance(serialized, str):
        return False
    if isinstance(value, list):
        if not all(isinstance(v, str) for v in value):
            return False
        return serialized in (",".join(value), ";".join(value), ";".join('"' + v + '"' for v in value))
    return isinstance(value, str) and serialized == value.replace("\n", "\\n").replace("\r", "\\r")


def normalized_copy(previous, current, disk, parent):
    """Orca убирает из JSON даже не отредактированные значения, совпавшие с родителем."""
    result = previous.copy()
    if not parent or not previous.get("inherits") or previous["inherits"] != disk.get("inherits"):
        return result
    for k in previous.keys() - disk.keys():
        value = current.get(k)
        if value is not None and matches_setting(previous[k], value) and same(value, parent.config_value(k)):
            del result[k]
    return result


def window_payload(kind, previous, old, current, disk, parent):
    """Диск даёт типы и формат Orca. При гонке переносим только правки этого окна."""
    changed = {k for k in old.keys() | current.keys() if not same(old.get(k), current.get(k))}
    result = normalized_copy(previous, current, disk, parent)
    for k in changed:
        value = current.get(k)
        if value is not None and k in disk and matches_setting(disk[k], value):
            result[k] = disk[k]
        elif value is None or (parent and same(value, parent.config_value(k)) and k != "inherits"):
            result.pop(k, None)
        elif isinstance(value, str) and re.fullmatch(r"[+-]?\d+(?:\.\d+)?%?", value):
            # Однозначный скаляр, либо известный вектор из одного значения.
            if isinstance(previous.get(k), list):
                require(len(previous[k]) == 1, "Не удалось сверить копию профиля")
                result[k] = [value]
            else:
                require(
                    k in previous or k in ("layer_height", "wall_loops", "sparse_infill_density"),
                    "Не удалось сверить копию профиля",
                )
                result[k] = value
        else:
            raise ValueError("Не удалось сверить копию профиля")
    # Служебные поля Orca нормализует при сохранении, даже если их не редактировали.
    for k in (
        "version",
        "print_extruder_id",
        "print_extruder_variant",
        "filament_extruder_variant",
        "printer_extruder_id",
        "printer_extruder_variant",
    ):
        if k in disk and (k == "version" or matches_setting(disk[k], current.get(k))):
            result[k] = disk[k]
    return public(kind, result)


def loaded_copy(kind, disk, current, parent):
    """Между загрузкой пресетов в Orca и запуском плагина файл мог измениться."""
    different = {k: v for k, v in disk.items() if k in current and not matches_setting(v, current[k])}
    if not different:
        return disk
    try:
        return window_payload(kind, disk, {**current, **different}, current, disk, parent)
    except (ValueError, RuntimeError):
        return None


class WorkingCopies:
    def __init__(self):
        self.session = uuid4().hex
        self.initial = {}

    def observe(self, root, bundle, host, saved=None):
        groups = {"machine": bundle.printers, "process": bundle.prints, "filament": bundle.filaments}
        vault = self._vault(root, host)
        bases = copy_bases(root, vault) if vault and not saved else {}
        for name, folder in host["loaded"].items():
            kind, title = name.split("/")
            if (saved and title != saved) or (not saved and name in self.initial):
                continue
            group = groups[kind]
            preset = saved_preset(group, title)
            if not preset or not hasattr(preset, "config_keys"):
                continue
            try:
                path = profile_path(root, name, folder)
                if path != Path(preset.file) or getattr(preset, "is_project_embedded", False):
                    continue
                disk = public(kind, read(path))
                if disk["name"] != title:
                    continue
                current = saved_settings(preset)
            except (OSError, ValueError, RuntimeError):
                continue
            parent = saved_preset(group, current["inherits"]) if current.get("inherits") else None
            if name not in self.initial:
                before = loaded_copy(kind, disk, current, parent)
                anchor = None
                if name in bases:
                    pid, link = bases[name]
                    content = link["content"]
                    origin = vault, pid, link["base"]["op"]
                    if same(content, before):
                        anchor = origin
                    elif (
                        link.get("other_window")
                        and content
                        and same(before, disk)
                        and same(normalized_copy(content, current, disk, parent), disk)
                    ):
                        # В 0.1.0 нормализация могла оставить профиль заблокированным.
                        save_copy(root, vault, name, content, disk, self.session, origin, normalize=True)
                        before, anchor = content, origin
                self.initial[name] = before, current, anchor
                continue
            before, old, anchor = self.initial[name]
            if before is None:
                if vault:
                    save_copy(root, vault, name, None, None, self.session, None)
                self.initial[name] = loaded_copy(kind, disk, current, parent), current, None
                continue
            if same(old, current) and same(before, disk):
                continue
            try:
                payload = window_payload(kind, before, old, current, disk, parent)
            except (ValueError, RuntimeError):
                if vault:
                    save_copy(root, vault, name, before, None, self.session, anchor)
                continue
            if vault and not same(before, payload):
                save_copy(root, vault, name, before, payload, self.session, anchor)
            self.initial[name] = payload, current, None

    @staticmethod
    def _vault(root, host):
        path = checked(root / "route.json")
        if host["mismatch"] or not path.is_file():
            return None
        route = read(path)
        printer = host["active"]
        vault = route["known"].get(printer)
        if vault:
            binding = read(root / "bindings.json").get(vault)
            manual = route.get("manual", {})
            if isinstance(manual, list):
                manual = dict.fromkeys(manual, "")
            if binding and host["address"] == manual.get(printer, binding["address"]):
                return vault
        return None
