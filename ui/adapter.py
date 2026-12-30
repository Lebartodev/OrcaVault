# /// script
# requires-python = ">=3.12"
# dependencies = []
# [tool.orcaslicer.plugin]
# name = "OrcaVault"
# description = "Profile manager • requires local OrcaVault worker"
# author = "OrcaVault"
# version = "__VERSION__"
# ///
"""Адаптер Pages. Лишь локальный снимок Host и почтовый ящик текущего сеанса."""

import json
import time
from pathlib import Path

import orca

ROOT = Path("__ROOT__")
PROFILES = Path("__PROFILES__")
INSTALLED = "__INSTALLED__"
PAGE = "__PAGE__"
FIELDS = "__FIELDS__"


def read_file(path):
    return json.loads(path.read_text(encoding="utf-8").lstrip("\ufeff"))


def record(event, **fields):
    if INSTALLED:
        return
    with (ROOT / "events.jsonl").open("a", encoding="utf-8") as file:
        print(json.dumps(dict(event=event, **fields), ensure_ascii=False), file=file)


def match(address, addresses):
    address = (address or "").strip().lower().rstrip("/")
    if not INSTALLED:
        address = address.removeprefix("http://")
    elif address and "://" not in address:
        address = "http://" + address
    result = [slot for slot, target in addresses.items() if address == target]
    return result[0] if len(result) == 1 else None


def system_values(system, kind):
    values = {}
    for field in FIELDS[kind]:
        try:
            value = system.config_value(field)
        except Exception:
            # Host может не знать отдельный параметр в этой версии профиля.
            continue
        if value is not None and value != "":
            values[field] = str(value)[:256]
    return values


def snapshot(addresses, *, native=False, startup=False):
    bundle = orca.host.preset_bundle()
    active = bundle.current_printer_preset()
    loaded, systems, values, bases = {}, [], {}, {}
    compatible, hidden, criteria = {}, [], {}
    # Orca вызывает on_load в потоке загрузчика. Plater и app_info доступны только в UI.
    dirty = False if startup else orca.host.plater().is_presets_dirty()
    accounts = set()
    for kind, collection, option in (
        ("machine", bundle.printers, "printable_height"),
        ("process", bundle.prints, "layer_height"),
        ("filament", bundle.filaments, "nozzle_temperature"),
    ):
        dirty = dirty or collection.edited_preset().is_dirty
        for name in collection.preset_names():
            preset = collection.find_preset(name)
            if preset and preset.is_system:
                if "/" not in name:
                    systems.append(kind + "/" + name)
                continue
            if not preset or not preset.is_user() or preset.is_from_bundle():
                continue
            k = kind + "/" + name
            path = Path(preset.file)
            if native:
                folder = path.parent.parent if path.parent.name == "base" else path.parent
                if folder.name != kind or not path.is_absolute():
                    continue
                accounts.add(folder.parent)
            else:
                folder = PROFILES / kind
            base = path.parent == folder / "base"
            if path.name != name + ".json" or (path.parent != folder and not base) or k in loaded:
                continue
            loaded[k] = base
            # Запрашиваем параметры только нужных системных родителей.
            try:
                parent = preset.config_value("inherits")
            except Exception:
                parent = None
            if isinstance(parent, str) and parent and "/" not in parent:
                index = kind + "/" + parent
                if index not in bases:
                    system = collection.find_preset(parent)
                    if system and system.is_system:
                        bases[index] = system_values(system, kind)
            if getattr(preset, "is_visible", True) is False:
                hidden.append(k)
            if kind != "machine" and isinstance(flag := getattr(preset, "is_compatible", None), bool):
                compatible[k] = flag
            if kind != "machine" and native:
                # config_value учитывает наследование, в том числе от системного профиля.
                fields = ["compatible_printers", "compatible_printers_condition"]
                if kind == "filament":
                    fields.extend(("compatible_prints", "compatible_prints_condition"))
                criteria[k] = {}
                for field in fields:
                    try:
                        value = preset.config_value(field)
                    except Exception:
                        continue
                    if value is not None:
                        criteria[k][field] = value
            if INSTALLED:
                continue
            values[k] = preset.config_value(option)
            if kind == "process":
                values[k + "/walls"] = preset.config_value("wall_loops")
    address = active.config_value("print_host")
    slot = match(address, addresses)
    info = dict(
        loaded=loaded,
        compatible=compatible,
        criteria=criteria,
        hidden=hidden,
        systems=systems,
        dirty=bool(dirty),
        active=active.name,
        bases=bases,
        language="en" if startup else orca.host.app_info().get("language", "en"),
        slot=slot,
        mismatch=bool(INSTALLED and address and not slot),
    )
    info["values"] = values
    if native:
        info.update(accounts=accounts, address=address or "")
    return info


class Vault(orca.pages.PagesPluginCapabilityBase):
    def get_name(self):
        return "OrcaVault"

    def on_load(self):
        marker = "installation.json" if INSTALLED else ".ov-stage-c"
        if not ROOT.is_absolute() or not (ROOT / marker).is_file():
            raise ValueError("Check OrcaVault installation")
        self.run = None
        self.serial = time.time_ns() if INSTALLED else 0
        self.waiting = None
        self.refresh()
        record("loaded", build="__VERSION__")

    def refresh(self):
        try:
            run = read_file(ROOT / "session.json")
        except (OSError, ValueError):
            run = None
        if self.run != run:
            self.waiting = None
            self.run = run
        return self.run

    def get_ui(self):
        return PAGE

    def send(self, envelope, switch=False):
        self.serial += 1
        stem = self.run["id"] + "-" + str(self.serial).zfill(9)
        path = ROOT / "mail" / stem
        if switch:
            path.with_suffix(".switch").write_text("", encoding="utf-8")
        path.with_suffix(".in").write_text(json.dumps(envelope), encoding="utf-8")
        path.with_suffix(".ready").write_text("", encoding="utf-8")
        return path

    def on_lifecycle_event(self, event, ctx):
        saved = event == orca.LifecycleEvent.PresetSaved
        switch = event == orca.LifecycleEvent.PresetSelected and ctx.msg in ("printer", "machine")
        if (saved or switch) and not self.refresh():
            if INSTALLED:
                (ROOT / "mail" / (str(time.time_ns()) + ".switch")).touch()
            return
        if saved or switch:
            name = ctx.name
            if INSTALLED:
                current = orca.host.preset_bundle().current_printer_preset()
                address = current.config_value("print_host")
                slot = match(address, self.run["addresses"])
                try:
                    route = read_file(ROOT / "route.json")
                    manual = not address and current.name in route.get("manual", [])
                    changed = current.name != route["printer"] or (not manual and slot != route["slot"])
                except (KeyError, OSError, TypeError, ValueError):
                    changed = True
                self.send(
                    dict(
                        event=event.name,
                        mode=ctx.msg,
                        name=name,
                        active=current.name,
                        slot=slot,
                        mismatch=bool(address and not slot),
                    ),
                    switch or changed or bool(address and not slot),
                )
                return
            self.send(dict(event=event.name, mode=ctx.msg, name=name), switch)
            record(event.name, name=name, mode=ctx.msg)

    def poll(self):
        if not self.waiting or not self.waiting.with_suffix(".done").is_file():
            return
        path, self.waiting = self.waiting, None
        result = read_file(path.with_suffix(".out"))
        current = orca.host.preset_bundle().current_printer_preset()
        changed = current.name != self.printer
        if INSTALLED:
            address = current.config_value("print_host")
            changed = changed or self.slot != match(address, self.run["addresses"])
        if changed:
            result = dict(bound=False, active=current.name, slot=None)
        else:
            result.update(active=self.printer, slot=self.slot)
        self.post_message(result)

    def on_message(self, data):
        try:
            action = data["action"]
            if not self.refresh():
                self.post_message(dict(error="Запустите исполнитель OrcaVault и откройте вкладку заново"))
                return
            if action == "poll":
                self.poll()
                return
            if self.waiting:
                # После очистки старого ответа скрытая вкладка может запросить свежий снимок.
                if action not in ("status", "hello") or self.waiting.with_suffix(".ready").exists():
                    return
                self.waiting = None
            addresses = self.run["addresses"]
            host = snapshot(addresses)
            self.printer, self.slot = host["active"], host["slot"]
            if action == "connect":
                address = data.pop("address", "")
                slot = host["slot"] if data.get("mode") == "orca" else match(address, addresses)
                if slot is None or host.get("mismatch"):
                    self.post_message(dict(error="Адрес не привязан или не совпадает с принтером"))
                    return
                data["slot"] = slot
            if action == "hello":
                record("host", **host)
                self.post_message(
                    dict(
                        hello=True,
                        active=self.printer,
                        slot=host["slot"],
                        addresses=addresses,
                        installed=INSTALLED,
                        language=host["language"],
                    )
                )
                return
            self.waiting = self.send(dict(request=data, host=host))
        except Exception as exc:
            record("error", category=type(exc).__name__)
            self.post_message(dict(error="Проверьте папку стенда и состояние Orca"))


@orca.plugin
class Package(orca.base):
    def register_capabilities(self):
        orca.register_capability(Vault)
