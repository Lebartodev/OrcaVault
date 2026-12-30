"""Тест сгенерированного Pages-плагина. Имитация только объекта orca.host."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from files import read, write
from presenter import service
from scheduler import Scheduler

from .fixtures import SYSTEM_KEYS
from .stand import VaultMoon, install
from .test_engine import D, F, P, Stand, edit, loaded


class Adapter(Stand):
    def client(self, name):
        client = super().client(name)
        root = client.root
        write(root / ".ov-stage-c", read(root / ".ov-stage-b"))
        client.moon = VaultMoon(self.home, self.vault, self.moon.port, name)
        return client

    def setUp(self):
        super().setUp()
        self.moon = self.a.moon
        root = self.a.root
        install(root)
        write(root / "session.json", dict(id="test", addresses={"one": self.moon.address}))
        source = (root / "orca_plugins/orcavault/orcavault.py").read_text(encoding="utf-8")
        fake = SimpleNamespace(
            pages=SimpleNamespace(PagesPluginCapabilityBase=object),
            base=object,
            plugin=lambda cls: cls,
            LifecycleEvent=SimpleNamespace(PresetSaved=1, PresetSelected=2),
            host=SimpleNamespace(
                preset_bundle=lambda: SimpleNamespace(
                    current_printer_preset=lambda: SimpleNamespace(name="OV Machine")
                )
            ),
        )
        scope = {}
        with patch.dict(sys.modules, orca=fake):
            exec(compile(source, "orcavault.py", "exec"), scope)
        scope["snapshot"] = lambda addresses: dict(
            active="OV Machine",
            slot="one",
            dirty=False,
            loaded=loaded(root),
            systems=list(SYSTEM_KEYS),
            language="ru",
        )
        self.page = scope["Vault"]()
        self.page.on_load()
        self.messages = []
        self.page.post_message = self.messages.append
        self.router = Scheduler(
            root,
            {"one": self.moon},
            clock=lambda: self.now,
            changed=lambda: any((root / "mail").glob("test-*.switch")),
        )
        self.call("hello")
        self.call("connect", mode="orca")

    def call(self, action, **opts):
        prev = self.messages[-1] if self.messages else {}
        req = dict(
            action=action, stamp=prev.get("stamp"), generation=prev.get("generation"), confirmed=True
        )
        req.update(opts)
        self.page.on_message(req)
        service(self.router, "test")
        self.page.on_message(dict(action="poll"))
        return self.messages[-1]

    def test_enable_save_without_open_page_then_disable(self):
        reply = self.call("enable", keys=[P, F])
        self.assertNotIn("error", reply)
        self.assertEqual(len([r for r in reply["rows"] if r["pid"]]), 3)
        self.assertEqual([r["key"] for r in reply["rows"] if r["locked"]], [D])
        edit(self.a, F, nozzle_temperature=["251"])
        self.page.on_lifecycle_event(SimpleNamespace(name="ignored"), SimpleNamespace(name="", msg=""))
        event = type("Event", (int,), {"name": "PresetSaved"})(1)
        self.page.on_lifecycle_event(event, SimpleNamespace(name="OV ABS", msg="overwrite"))
        service(self.router, "test")
        self.assertEqual(len(self.history().rows), 4)
        reply = self.call("status")
        row = next(r for r in reply["rows"] if r["key"] == F)
        pid = row["pid"]
        fields = dict(pids=[pid], expected={pid: row["ref"]})
        self.assertIn("error", self.call("detach", confirmed=False, **fields))
        self.call("status")
        reply = self.call("detach", **fields)
        self.assertEqual(len(reply["trash"]), 1)
        self.assertIn(F, loaded(self.a.root))

    def test_stale_command_and_bad_endpoint(self):
        reply = self.call("status")
        posts = list(self.server.posts)
        edit(self.a, P, layer_height="0.19")
        self.assertIn("error", self.call("enable", keys=[P], stamp=reply["stamp"]))
        self.assertEqual(self.server.posts, posts)
        self.assertIn(
            "error", self.call("connect", mode="manual", address="http://user:example@bad.invalid")
        )
        self.assertTrue(all(b"bad.invalid" not in p.read_bytes() for p in (self.a.root / "mail").glob("*")))

    def test_expired_reply_does_not_block_status(self):
        self.page.on_message({"action": "status"})
        service(self.router, "test")
        path = self.page.waiting
        for suffix in (".out", ".done"):
            path.with_suffix(suffix).unlink()
        count = len(self.messages)
        self.call("status")
        self.assertEqual(len(self.messages), count + 1)
        self.assertTrue(self.messages[-1]["online"])

    def test_T06_confirm_current_conflict_through_plugin(self):
        self.call("enable", keys=[F])
        a = self.router.active
        pid = a.by_key()[F]
        self.b.enroll([F])
        b = self.restart(self.b)
        edit(a, F, nozzle_temperature=["255"], pressure_advance=["0.040"])
        edit(b, F, filament_flow_ratio=["0.96"], pressure_advance=["0.045"])
        self.sync(b)
        reply = self.call("manual")
        dispute = reply["conflicts"][pid]
        refs = dispute["refs"]
        self.assertIn("error", self.call("resolve", pid=pid, refs=refs, choices={}))
        self.call("status")
        side = next(
            k for k in ("left", "right") if dispute["fields"]["pressure_advance"][k]["value"] == ["0.045"]
        )
        reply = self.call("resolve", pid=pid, refs=refs, choices={"pressure_advance": side})
        self.assertFalse(reply["conflicts"])
        self.assertEqual(reply["pending"], 1)
        self.assertEqual(len(reply["versions"][pid]), 4)
        self.assertEqual(reply["versions"][pid][0]["payload"]["pressure_advance"], ["0.045"])

    def test_T09_discard_reply_if_printer_changes(self):
        self.call("enable", keys=[F])
        self.page.on_message({"action": "status"})
        service(self.router, "test")
        host = self.page.on_message.__globals__["orca"].host
        host.preset_bundle = lambda: SimpleNamespace(
            current_printer_preset=lambda: SimpleNamespace(name="OV Alt")
        )
        self.page.on_message({"action": "poll"})
        self.assertEqual(self.messages[-1], dict(bound=False, active="OV Alt", slot=None))
        event = type("Event", (int,), {"name": "PresetSelected"})(2)
        self.page.on_lifecycle_event(event, SimpleNamespace(name="OV Alt", msg="printer"))
        self.assertFalse(self.router.active.current())
        service(self.router, "test")
        self.assertIsNone(self.router.active)

    def test_server_corruption_and_access_denied(self):
        self.call("enable", keys=[P, F])
        c = self.router.active
        rev = c.h.latest(c.by_key()[F])
        self.moon.put(rev["op"], dict(rev, checksum="broken"))
        edit(c, P, layer_height="0.19")
        self.sync(c)
        self.assertIn(F, c.errors)
        self.assertEqual(c.h.latest(c.by_key()[P])["payload"]["layer_height"], "0.19")
        self.server.denied = True
        self.assertFalse(c.cycle())
        self.assertIn("403", str(c.errors))


if __name__ == "__main__":
    unittest.main()
