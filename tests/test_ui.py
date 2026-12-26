"""Снимок страницы, настоящие локальные HTTP и SQLite. Синтетический Host."""

import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
from uuid import uuid4

from assets import HERE, page
from .fixtures import prepare, fixture
from .stand import connection, install
from presenter import execute, service
from files import read, scan, profile_path, write
from history import revision
from .simulator import initialize
from presets import SYSTEM
from scheduler import Scheduler


def host(root, printer="OV Machine", slot="one"):
    return dict(
        active=printer,
        slot=slot,
        dirty=False,
        systems=list(SYSTEM),
        loaded={k: rec["base_dir"] for k, rec in scan(root)[0].items()},
        language="en_US",
        bases={"process": {"layer_height": "0.2", "wall_loops": "3"}},
    )


class PageTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.moons = {}
        for slot in ("one", "two"):
            v = uuid4().hex
            initialize(self.home, v)
            self.moons[slot] = self.enterContext(connection(self.home, v, 0, "A"))
        self.root = self.home / "A"
        moon = self.moons["one"]
        prepare(self.root, moon.vault, moon.port)
        write(self.root / ".ov-stage-c", read(self.root / ".ov-stage-b"))
        self.router = Scheduler(self.root, self.moons)
        self.info = host(self.root)
        self.response = {}
        self.call("connect", slot="one")

    def call(self, action, **args):
        env = dict(
            action=action,
            stamp=self.response.get("stamp"),
            generation=self.response.get("generation"),
            confirmed=True,
        )
        self.response = execute(self.router, dict(env, **args), self.info)
        return self.response

    def test_T11_dashboard_and_background(self):
        self.call("enable", keys=["process/OV Child", "filament/OV ABS"])
        path = profile_path(self.root, "process/OV Child", False)
        write(path, dict(read(path), layer_height="0.18"))
        self.router.event("1", "PresetSaved", "OV Child", "overwrite")
        result = self.call("status")
        self.assertEqual(len(result["devices"]), 1)
        self.assertGreater(result["bytes"], 0)
        self.assertGreater(result["next"], result["last"])
        row = next(r for r in result["rows"] if r["key"] == "process/OV Child")
        self.assertEqual(row["version"], 2)
        self.assertEqual(row["remote"]["layer_height"], "0.18")
        self.assertEqual(row["parent"]["wall_loops"], "5")
        self.assertEqual(row["state"], "same")
        self.assertEqual(len(result["versions"][row["pid"]]), 2)

    def test_T09_switch_between_post_and_reply(self):
        self.call("enable", keys=["filament/OV ABS"])
        old = self.router.active
        path = profile_path(self.root, "filament/OV ABS", False)
        write(path, dict(read(path), nozzle_temperature=["255"]))

        def switch(step):
            if step == "post_returned":
                self.router.select("two", "OV Alt")

        old.hit = switch
        self.assertFalse(old.cycle())
        self.assertTrue(old.queue)
        self.info.update(active="OV Alt", slot="two")
        with self.assertRaises(ValueError):
            self.call("enable", keys=["process/OV Child"])
        state = self.call("status")
        self.assertFalse(state["versions"] or state["queued"] or state["trash"])
        self.assertTrue(all(not r["pid"] for r in state["rows"]))
        self.assertNotIn("OV ABS", str(state["log"]))
        self.info.update(active="OV Machine", slot="one")
        self.assertEqual(self.call("connect", slot="one")["queued"], 0)
        self.assertEqual(len(next(iter(self.response["versions"].values()))), 2)

    def test_T12_persist_local_preferences(self):
        self.call("prefs", lang="ru", theme="dark")
        self.router = Scheduler(self.root, self.moons)
        self.assertEqual(self.call("status")["prefs"], dict(lang="ru", theme="dark"))
        self.assertNotIn("prefs", self.router.active.moon.inventory())
        with self.assertRaises(ValueError):
            self.call("prefs", lang="xx", theme="light")

    def test_T12_locale_parity_and_rendered_assets(self):
        ru, en = [read(HERE / "locales" / (name + ".json")) for name in ("ru", "en")]
        self.assertEqual(ru.keys(), en.keys())
        self.assertGreaterEqual(len(ru), 100)
        self.assertIn("Восстановить", page())
        self.assertIn("Restore", page())
        self.assertNotIn("https://", page())

    def test_T12_trash_name_collision(self):
        result = self.call("enable", keys=["filament/OV ABS"])
        row = next(r for r in result["rows"] if r["pid"])
        pid = row["pid"]
        self.call("detach", pids=[pid], expected={pid: row["ref"]})
        tomb = self.response["trash"][0]
        self.call("enable", keys=["filament/OV ABS"])
        with self.assertRaisesRegex(ValueError, "занято"):
            self.call("restore", pid=pid, op=row["ref"], expected=tomb["op"])

    def test_T12_reject_unconfirmed_and_stale(self):
        with self.assertRaises(ValueError):
            self.call("enable", keys=["filament/OV ABS"], confirmed=False)
        stale = self.response["stamp"]
        self.call("enable", keys=["filament/OV ABS"])
        with self.assertRaises(ValueError):
            self.call("limit", limit=10, stamp=stale)

    def test_enrollment_cannot_overwrite_a_revision_not_in_preview(self):
        c = self.router.active
        k = "process/OV Spare"
        payload = read(profile_path(c.root, k, False))
        first = revision(
            c.vault, uuid4().hex, "other", c.clock(), "save", "process", dict(payload, layer_height="0.20")
        )
        c.moon.put(first["op"], first)
        self.call("manual")
        original = c.enroll

        def race(*args, **kwargs):
            added = revision(
                c.vault,
                first["pid"],
                "other",
                c.clock(),
                "save",
                "process",
                dict(payload, layer_height="0.35"),
                [first],
            )
            c.moon.put(added["op"], added)
            return original(*args, **kwargs)

        with patch.object(c, "enroll", side_effect=race):
            with self.assertRaises(ValueError):
                self.call("enable", keys=[k], choices={k: "local"})
        self.assertNotIn(k, c.by_key())
        self.assertEqual(c.inventory().latest(first["pid"])["payload"]["layer_height"], "0.35")

    def test_large_parent_does_not_duplicate_notes_across_all_children(self):
        parent = profile_path(self.root, "process/OV Parent", True)
        write(parent, dict(read(parent), notes="x" * 450000))
        for i in range(40):
            name = f"Profile {i}"
            write(
                profile_path(self.root, "process/" + name, False),
                fixture("process", name, inherits="OV Parent", layer_height="0.15"),
            )
        prefix = self.root / "mail/bulk-001"
        write(prefix.with_suffix(".in"), dict(request={"action": "manual"}, host=host(self.root)))
        prefix.with_suffix(".ready").touch()
        service(self.router, "bulk")
        result = read(prefix.with_suffix(".out"))
        self.assertTrue(result["online"])
        self.assertLess(prefix.with_suffix(".out").stat().st_size, 2000000)
        row = next(r for r in result["rows"] if r["key"] == "process/OV Child")
        self.assertEqual(row["parent"]["wall_loops"], "5")

    def test_confirmed_transfer_in_each_direction(self):
        state = self.call("enable", keys=["filament/OV ABS"])
        row = next(r for r in state["rows"] if r["pid"])
        pid = row["pid"]
        c = self.router.active
        head = c.h.latest(pid)
        changed = revision(
            c.vault,
            pid,
            "other",
            c.clock(),
            "save",
            "filament",
            dict(head["payload"], nozzle_temperature=["255"]),
            [head],
        )
        c.moon.put(changed["op"], changed)
        self.assertEqual(self.call("manual")["pending"], 1)
        with self.assertRaises(ValueError):
            self.call("upload", pid=pid, op=head["op"])
        self.call("upload", pid=pid, op=changed["op"])
        self.assertEqual(c.h.latest(pid)["payload"]["nozzle_temperature"], ["250"])
        self.assertEqual(len(c.h.versions(pid)), 3)
        path = profile_path(self.root, "filament/OV ABS", False)
        write(path, dict(read(path), nozzle_temperature=["258"]))
        self.call("status")
        self.call("download", pid=pid, op=c.h.latest(pid)["op"])
        self.assertEqual(len(c.h.versions(pid)), 3)
        self.assertEqual(read(path)["nozzle_temperature"], ["258"])
        self.assertTrue(c.cycle("startup", closed=True))
        self.assertEqual(read(path)["nozzle_temperature"], ["250"])

    def test_generated_adapter_rejects_late_reply(self):
        install(self.root)
        write(self.root / "session.json", dict(id="test", addresses={"one": self.moons["one"].address}))
        code = (self.root / "orca_plugins/orcavault/orcavault.py").read_text(encoding="utf-8")
        printer = SimpleNamespace(name="OV Machine")
        bundle = SimpleNamespace(current_printer_preset=lambda: printer)
        fake = SimpleNamespace(
            pages=SimpleNamespace(PagesPluginCapabilityBase=object),
            base=object,
            plugin=lambda cls: cls,
            host=SimpleNamespace(preset_bundle=lambda: bundle),
        )
        scope = {}
        with patch.dict(sys.modules, orca=fake):
            exec(compile(code, "orcavault.py", "exec"), scope)
        scope["snapshot"] = lambda _: self.info.copy()
        adapter = scope["Vault"]()
        replies = []
        adapter.post_message = replies.append
        adapter.on_load()
        self.assertEqual(adapter.get_ui().splitlines(), page().splitlines())
        adapter.on_message(dict(action="hello"))
        self.assertEqual(replies[-1]["language"], "en_US")
        adapter.on_message(dict(action="status"))
        service(self.router, "test")
        printer.name = "OV Alt"
        adapter.on_message(dict(action="poll"))
        self.assertEqual(replies[-1], dict(bound=False, active="OV Alt", slot=None))

    def test_remote_removal_and_restore_without_subscription(self):
        state = self.call("enable", keys=["filament/OV ABS"])
        row = next(r for r in state["rows"] if r["pid"])
        pid = row["pid"]
        c = self.router.active
        c.unlink(pid)
        c.commit()
        self.call("status")
        result = self.call("remove_remote", pid=pid, op=row["ref"])
        self.assertEqual(len(result["trash"]), 1)
        self.call("restore", pid=pid, op=row["ref"], expected=result["trash"][0]["op"])
        self.assertFalse(self.response["trash"])
        self.assertFalse(c.links)
        self.assertEqual(len(c.h.versions(pid)), 3)


if __name__ == "__main__":
    unittest.main()
