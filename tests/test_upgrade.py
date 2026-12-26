"""Совместимость с сохранёнными форматами без распаковки старых сборок."""

import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import manage
from files import read, write
from presenter import execute
from scheduler import Scheduler
from store import Store

from .fixtures import prepare
from .sample import seed
from .simulator import initialize
from .stand import connection, install
from .test_ui import host


class Upgrade(unittest.TestCase):
    def test_from_050_installed(self):
        data = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "A"
        prepare(data, uuid4().hex, 12345)
        # 0.5.0 сохраняла устройство, аккаунт, версию и хеш файла без install.pending.json.
        root = data / ".orcavault"
        (root / "mail").mkdir(parents=True)
        plugin = data / "orca_plugins/orcavault/orcavault.py"
        plugin.parent.mkdir(parents=True)
        plugin.write_bytes(b'# version = "0.5.0"\n')
        write(plugin.parent / ".install_state.json", {"enabled": False})
        write(
            root / "installation.json",
            dict(
                device=uuid4().hex,
                account="default",
                version="0.5.0",
                sha256=sha256(plugin.read_bytes()).hexdigest(),
            ),
        )
        initial = manage.installed(data / ".orcavault")
        profiles = {p: p.read_bytes() for p in (data / "user").rglob("*.json")}
        with patch.object(manage, "ensure_closed"):
            root = manage.install(data, "default")
            updated = manage.installed(root)
            self.assertEqual(updated["version"], manage.VERSION)
            self.assertEqual(updated["device"], initial["device"])
            self.assertNotEqual(updated["sha256"], initial["sha256"])
            self.assertFalse(read(manage.plugin_files(root)[1])["enabled"])
            manage.uninstall(root)
        self.assertEqual(profiles, {p: p.read_bytes() for p in (data / "user").rglob("*.json")})

    def test_from_040_stage_c(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        vault = uuid4().hex
        initialize(work, vault)
        with connection(work, vault, 0, "A") as moon:
            for name in "AB":
                data = work / name
                prepare(data, vault, moon.port)
                write(data / ".ov-stage-c", read(data / ".ov-stage-b"))
                old = data / "orca_plugins/orcavault/orcavault.py"
                old.parent.mkdir(parents=True)
                old.write_bytes(b'# version = "0.4.0"\n')
            seed(work, moon)
        # Состояние 0.4.0 ещё не содержало записей проверки G-code и удаления.
        root = work / "A"
        store = Store(root, vault)
        for key in ("approved_code", "drop_checks"):
            store.data.pop(key, None)
        store.commit(lambda _: None)
        profiles = {p: p.read_bytes() for p in (root / "user").rglob("*.json")}
        config = (root / "OrcaSlicer.conf").read_bytes()
        original = read(root / ".ov-stage-c")
        for client in "AB":
            install(work / client)
        self.assertIn(
            f'version = "{manage.VERSION}"',
            (root / "orca_plugins/orcavault/orcavault.py").read_text("utf-8"),
        )
        with connection(work, vault, 0, "A") as moon:
            router = Scheduler(root, {"one": moon})
            result = execute(router, {"action": "manual"}, host(root))
            self.assertTrue(result["online"])
            self.assertFalse(result["errors"])
            self.assertEqual(len(result["trash"]), 1)
            self.assertEqual(result["device"], original["device"])
            self.assertEqual(result["prefs"]["lang"], "ru")
            row = next(r for r in result["rows"] if r["key"] == "filament/OV ABS")
            self.assertEqual(len(result["versions"][row["pid"]]), 3)
            self.assertFalse(result["queued"] or result["pending"])
        self.assertEqual(profiles, {p: p.read_bytes() for p in (root / "user").rglob("*.json")})
        self.assertEqual(config, (root / "OrcaSlicer.conf").read_bytes())
