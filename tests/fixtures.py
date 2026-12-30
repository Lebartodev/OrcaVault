"""Синтетические каталоги данных двух клиентов OrcaSlicer."""

from uuid import uuid4

from files import checked, profile_path, write
from presets import IDS, require

SYSTEM = {
    "machine": "Voron 2.4 300 0.4 nozzle",
    "process": "0.20mm Standard @Voron",
    "filament": "Generic ABS @System",
}
SYSTEM_KEYS = tuple(f"{kind}/{name}" for kind, name in SYSTEM.items())
VERSION = "2.5.4.0"
CLIENTS = ("A", "B")


def fixture(kind, name, **options):
    return {
        "from": "User",
        "name": name,
        "inherits": SYSTEM[kind],
        "version": VERSION,
        IDS[kind]: [name] if kind == "filament" else name,
        **options,
    }


def prepare(root, vault, port):
    client = root.name
    require(client in CLIENTS, "Неизвестный клиент")
    checked(root).mkdir(parents=True)
    machine = "OV Machine" if client == "A" else "OV Link"
    address = f"127.0.0.1:{port}"
    write(root / ".ov-stage-b", dict(client=client, device=uuid4().hex, primary=vault))
    (root / "mail").mkdir()
    write(
        root / "OrcaSlicer.conf",
        {
            "app": {
                "version": VERSION,
                "language": "en_US",
                "stealth_mode": True,
                "sync_user_preset": False,
                "preset_bundle_auto_update": False,
                "show_home_page": False,
                "show_daily_tips": False,
                "single_instance": False,
            },
            "firstguide": {"finish": True},
            "models": [{"vendor": "Voron", "model": "Voron 2.4 300", "nozzle_diameter": "0.4"}],
            "filaments": [SYSTEM["filament"]],
            "presets": {"machine": machine},
            "orca_presets": [
                {
                    "machine": machine,
                    "process": "OV Child" if client == "A" else SYSTEM["process"],
                    "filament": "OV ABS" if client == "A" else SYSTEM["filament"],
                }
            ],
        },
    )
    write(
        profile_path(root, "machine/" + machine, False),
        fixture("machine", machine, print_host=address, host_type="klipper", z_offset="0.01"),
    )
    if client == "A":
        write(
            profile_path(root, "filament/OV ABS", False),
            fixture(
                "filament",
                "OV ABS",
                nozzle_temperature=["250"],
                filament_flow_ratio=["0.98"],
                pressure_advance=["0.035"],
            ),
        )
        write(
            profile_path(root, "process/OV Parent", True), fixture("process", "OV Parent", wall_loops="5")
        )
        write(
            profile_path(root, "process/OV Child", False),
            fixture("process", "OV Child", inherits="OV Parent", layer_height="0.16"),
        )
        write(
            profile_path(root, "process/OV Spare", False),
            fixture("process", "OV Spare", layer_height="0.22"),
        )
