"""Полный путь Pages → локальный исполнитель → loopback → другой каталог данных."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import manage
from files import profile_dir, profile_path, read, scan, write
from presenter import service
from presets import SYSTEM
from transport import RemoteMoon

from .fixtures import fixture, prepare
from .simulator import initialize, stand

NAME = "Деталь 0.18 (ABS)"
KEY = "process/" + NAME
CODE = "; synthetic only\n; <b>проверка</b>"


def page_for(root, address):
    current = SimpleNamespace(name="Мой принтер", address=address)
    current.config_value = lambda k: current.address if k == "print_host" else ""

    def collection(kind):
        def lookup(name):
            if name == SYSTEM[kind]:
                return SimpleNamespace(is_system=True, config_value=lambda _: "")
            k = kind + "/" + name
            disk = scan(root)[0][k]
            return SimpleNamespace(
                is_system=False,
                is_user=lambda: True,
                is_from_bundle=lambda: False,
                file=str(profile_path(root, k, disk["base_dir"])),
            )

        def names():
            return [SYSTEM[kind]] + [k.split("/")[1] for k in scan(root)[0] if k.startswith(kind + "/")]

        return SimpleNamespace(
            preset_names=names, find_preset=lookup, edited_preset=lambda: SimpleNamespace(is_dirty=False)
        )

    bundle = SimpleNamespace(
        current_printer_preset=lambda: current,
        printers=collection("machine"),
        prints=collection("process"),
        filaments=collection("filament"),
    )
    host = SimpleNamespace(
        app_info=lambda: {"language": "ru_RU"},
        preset_bundle=lambda: bundle,
        plater=lambda: SimpleNamespace(is_presets_dirty=lambda: False),
    )
    saved = SimpleNamespace(name="PresetSaved")
    switch = SimpleNamespace(name="PresetSelected")
    fake = SimpleNamespace(
        pages=SimpleNamespace(PagesPluginCapabilityBase=object),
        base=object,
        plugin=lambda cls: cls,
        host=host,
        LifecycleEvent=SimpleNamespace(PresetSaved=saved, PresetSelected=switch),
    )
    source = manage.plugin_files(root)[0].read_bytes()
    scope = {}
    with patch.dict(sys.modules, orca=fake):
        exec(compile(source, "orcavault.py", "exec"), scope)
    page = scope["Vault"]()
    page.current, page.saved, page.switch = current, saved, switch
    page.replies = []
    page.post_message = page.replies.append
    page.on_load()
    return page


class Installed(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.closed = self.enterContext(patch.object(manage, "ensure_closed"))
        self.vault = uuid4().hex
        initialize(self.home, self.vault)
        _, self.server = self.enterContext(stand(self.home, self.vault, namespace="orcavault"))
        self.url = "http://127.0.0.1:" + str(self.server.server_port)
        for name in "AB":
            data = self.home / name
            prepare(data, self.vault, self.server.server_port)
        write(
            profile_path(self.home / "A", KEY, False),
            fixture("process", NAME, layer_height="0.18", before_layer_change_gcode=CODE),
        )

    def pair(self, name):
        root = manage.install(self.home / name, "default")
        manage.bind(root, self.url, self.vault, "trusted")
        return root

    def send(self, page, worker, action, **args):
        state = page.replies[-1] if page.replies else {}
        envelope = dict(
            action=action, stamp=state.get("stamp"), generation=state.get("generation"), confirmed=True
        )
        page.on_message(dict(envelope, **args))
        service(*worker)
        page.on_message(dict(action="poll"))
        result = page.replies[-1]
        self.assertNotIn("error", result)
        return result

    def test_install_update_remove_preserves_state_and_configuration(self):
        data = self.home / "A"
        before = {p: p.read_bytes() for p in data.rglob("*") if p.is_file()}
        root = self.pair("A")
        record = manage.installed(root)
        plugin, state = manage.plugin_files(root)
        write(state, {"enabled": False})
        manage.install(data, "default")
        self.assertFalse(read(state)["enabled"])
        self.assertEqual(manage.installed(root)["device"], record["device"])
        with manage.session(root), self.assertRaisesRegex(ValueError, "исполнитель"):
            manage.uninstall(root)
        self.assertFalse((root / "session.json").exists())
        manage.uninstall(root)
        self.assertFalse(plugin.exists() or state.exists())
        self.assertEqual(set(manage.bindings(root)), {self.vault})
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertEqual(manage.installed(manage.install(data, "default"))["device"], record["device"])
        self.assertEqual(self.server.posts, [])

    def test_unowned_or_changed_plugin_and_open_orca(self):
        data = self.home / "A"
        self.closed.side_effect = ValueError("Orca")
        with self.assertRaises(ValueError):
            manage.install(data, "default")
        self.assertFalse((data / ".orcavault").exists())
        self.closed.side_effect = None
        foreign = data / manage.PLUGIN
        foreign.mkdir(parents=True)
        (foreign / "orcavault.py").write_text("outside")
        with self.assertRaises(ValueError):
            manage.install(data, "default")
        root = self.pair("B")
        plugin = manage.plugin_files(root)[0]
        plugin.write_text("changed")
        with self.assertRaises(ValueError):
            manage.uninstall(root)
        with self.assertRaises(ValueError):
            manage.install(root.parent, "default")
        self.assertEqual(plugin.read_text(), "changed")

    def test_account_scope_and_bad_uuid(self):
        data = self.home / "A"
        for name in ("..", "../A", "other", "000"):
            with self.assertRaises(ValueError):
                manage.install(data, name)
        specific = data / "user" / "123"
        specific.mkdir()
        root = manage.install(data, "123")
        self.assertEqual(profile_dir(root), specific)
        self.assertEqual(scan(root)[0], {})
        with self.assertRaises(ValueError):
            manage.install(data, "default")
        with self.assertRaisesRegex(ValueError, "UUID"):
            manage.bind(root, self.url, uuid4().hex, "trusted")
        self.assertEqual(manage.bindings(root), {})
        self.assertFalse(self.server.posts)

    def test_no_secret_written(self):
        root = manage.install(self.home / "A", "default")
        secret = uuid4().hex
        self.server.auth = ("X-Api-Key", secret)
        with (
            patch.object(manage.sys.stdin, "isatty", return_value=True),
            patch.object(manage.getpass, "getpass", return_value=secret),
        ):
            manage.bind(root, self.url, self.vault, "api-key")
            with manage.session(root) as worker:
                self.send(page_for(root, self.url), worker, "connect", mode="orca")
        for path in root.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret.encode(), path.read_bytes())

    def test_binding_and_lifecycle_guard(self):
        root = self.pair("A")
        page = page_for(root, self.url.removeprefix("http://"))
        page.on_message({"action": "hello"})
        self.assertIn("error", page.replies[-1])
        with manage.session(root) as worker:
            self.assertTrue(self.send(page, worker, "hello")["installed"])
            page.on_message(dict(action="connect", mode="manual", address="http://example.invalid"))
            self.assertIn("error", page.replies[-1])
            self.assertFalse(self.server.posts)
            self.send(page, worker, "connect", mode="manual", address=self.url)
            self.send(page, worker, "enable", keys=[KEY])
            path = profile_path(root, KEY, False)
            write(path, dict(read(path), layer_height="0.22"))
            page.on_lifecycle_event(page.saved, SimpleNamespace(name=NAME, msg="overwrite"))
            service(*worker)
            self.assertEqual(len(self.send(page, worker, "status")["versions"].popitem()[1]), 2)
            page.current.address = "different.invalid"
            page.on_lifecycle_event(page.switch, SimpleNamespace(name="Second", msg="printer"))
            service(*worker)
            self.assertIsNone(worker[0].active)
            self.assertFalse(self.send(page, worker, "status")["bound"])
        posts = list(self.server.posts)
        with manage.session(root) as worker:
            worker[0].tick()
            self.assertEqual(posts, self.server.posts)
        self.assertFalse((root / "events.jsonl").exists())

    def test_interrupted_switch_disallows_apply_until_fresh_host(self):
        root = self.pair("A")
        with manage.session(root) as worker:
            page = page_for(root, self.url)
            self.send(page, worker, "connect", mode="orca")
            self.send(page, worker, "enable", keys=[KEY])
            page.current.name, page.current.address = "Other", "different.invalid"
            page.on_lifecycle_event(page.switch, SimpleNamespace(name="Other", msg="printer"))
            path = profile_path(root, KEY, False)
            write(path, dict(read(path), layer_height="0.31"))
        before = list(self.server.posts)
        with self.assertRaises(ValueError):
            manage.apply(root)
        self.assertEqual(self.server.posts, before)
        with manage.session(root) as worker:
            page = page_for(root, self.url)
            self.assertTrue(self.send(page, worker, "status")["online"])
        self.assertEqual(manage.apply(root), 0)

    def test_bad_event_does_not_stop_worker_or_leave_route_active(self):
        root = self.pair("A")
        with manage.session(root) as worker:
            page = page_for(root, self.url)
            self.send(page, worker, "connect", mode="orca")
            page.on_lifecycle_event(page.saved, SimpleNamespace(name="Тест token=demo", msg="new"))
            service(*worker)
            state = self.send(page, worker, "status")
            self.assertTrue(state["online"])
            self.assertNotIn("token=demo", str(state))
            page.current.name = "Тест token=demo"
            page.on_lifecycle_event(page.switch, SimpleNamespace(name=page.current.name, msg="printer"))
            service(*worker)
            self.assertIsNone(worker[0].active)
            self.assertIsNone(read(root / "route.json")["slot"])

    def test_saved_address_change_blocks_old_route_even_without_selected_event(self):
        root = self.pair("A")
        other = uuid4().hex
        initialize(self.home, other)
        _, second = self.enterContext(stand(self.home, other, namespace="orcavault"))
        url = "http://127.0.0.1:" + str(second.server_port)
        manage.bind(root, url, other, "trusted")
        with manage.session(root) as worker:
            page = page_for(root, self.url)
            self.send(page, worker, "connect", mode="orca")
            self.send(page, worker, "enable", keys=[KEY])
            page.current.address = url
            page.on_lifecycle_event(page.saved, SimpleNamespace(name=page.current.name, msg="overwrite"))
        before = list(self.server.posts)
        with self.assertRaises(ValueError):
            manage.apply(root)
        self.assertEqual(self.server.posts, before)
        with manage.session(root) as worker:
            page = page_for(root, self.url)
            self.send(page, worker, "status")
        page.current.address = url
        page.on_lifecycle_event(page.saved, SimpleNamespace(name=page.current.name, msg="overwrite"))
        with self.assertRaises(ValueError):
            manage.apply(root)

    def test_late_reply_is_ignored_when_only_address_changes(self):
        root = self.pair("A")
        with manage.session(root) as worker:
            page = page_for(root, self.url)
            self.send(page, worker, "connect", mode="orca")
            page.on_message({"action": "status"})
            service(*worker)
            page.current.address = ""
            page.on_message({"action": "poll"})
            self.assertFalse(page.replies[-1]["bound"])
            self.assertNotIn("rows", page.replies[-1])

    def test_empty_host_address_requires_explicit_manual_binding(self):
        root = self.pair("A")
        with manage.session(root) as worker:
            page = page_for(root, self.url)
            self.send(page, worker, "connect", mode="orca")
            self.send(page, worker, "enable", keys=[KEY])
            path = profile_path(root, KEY, False)
            write(path, dict(read(path), layer_height="0.23"))
            before = list(self.server.posts)
            page.current.address = ""
            page.on_lifecycle_event(page.saved, SimpleNamespace(name=NAME, msg="overwrite"))
            self.assertFalse(worker[0].active.current())
            service(*worker)
            self.assertFalse(self.send(page, worker, "status")["bound"])
            self.assertEqual(self.server.posts, before)
        with self.assertRaises(ValueError):
            manage.apply(root)
        with manage.session(root) as worker:
            page = page_for(root, "")
            self.assertTrue(self.send(page, worker, "connect", mode="manual", address=self.url)["online"])
            self.assertGreater(len(self.server.posts), len(before))
        with manage.session(root) as worker:
            self.assertTrue(self.send(page_for(root, ""), worker, "status")["online"])

    def test_interrupted_install_can_resume_without_replacing_foreign_files(self):
        data = self.home / "A"

        def interrupt(path, *args, **kwargs):
            if path.name == "installation.json" and manage.plugin_files(data / ".orcavault")[0].exists():
                raise OSError("interruption")
            return write(path, *args, **kwargs)

        with patch.object(manage, "write", side_effect=interrupt), self.assertRaises(OSError):
            manage.install(data, "default")
        root = manage.install(data, "default")
        self.assertTrue(manage.installed(root))
        with patch.object(manage, "write", side_effect=interrupt), self.assertRaises(OSError):
            manage.install(data, "default")
        plugin = manage.plugin_files(root)[0]
        plugin.write_text("external")
        with self.assertRaises(ValueError):
            manage.install(data, "default")
        self.assertEqual(plugin.read_text(), "external")

    def test_interrupted_uninstall_preserves_device_on_reinstall(self):
        root = self.pair("A")
        original = manage.installed(root)["device"]

        def interrupt(path, *args, **kwargs):
            if path.name == "installation.json":
                raise OSError("interruption")
            return write(path, *args, **kwargs)

        with patch.object(manage, "write", side_effect=interrupt), self.assertRaises(OSError):
            manage.uninstall(root)
        self.assertEqual(manage.installed(manage.install(root.parent, "default"))["device"], original)
        self.assertIn(self.vault, manage.bindings(root))

    def test_apply_cannot_publish_file_refused_by_host(self):
        root = self.pair("A")
        with manage.session(root) as worker:
            page = page_for(root, self.url)
            self.send(page, worker, "connect", mode="orca")
            self.send(page, worker, "enable", keys=[KEY])
            path = profile_path(root, KEY, False)
            write(path, dict(read(path), layer_height="invalid"))
            scope = page.on_message.__globals__
            snapshot = scope["snapshot"]

            def unavailable(addresses):
                host = snapshot(addresses)
                host["loaded"].pop(KEY)
                return host

            scope["snapshot"] = unavailable
            self.assertIn(KEY, self.send(page, worker, "manual")["errors"])
        with self.assertRaisesRegex(ValueError, "профили отложены"):
            manage.apply(root)
        db = RemoteMoon(self.url, self.vault).inventory()
        self.assertNotIn("invalid", str([x.get("payload", {}).get("layer_height") for x in db.values()]))
        write(path, dict(read(path), layer_height="0.29"))
        with manage.session(root) as worker:
            self.assertFalse(self.send(page_for(root, self.url), worker, "status")["errors"])
        db = RemoteMoon(self.url, self.vault).inventory()
        self.assertTrue(any(x.get("payload", {}).get("layer_height") == "0.29" for x in db.values()))

    def test_two_clients_review_apply_and_return(self):
        a, b = self.pair("A"), self.pair("B")
        with manage.session(a) as worker:
            page = page_for(a, self.url)
            self.send(page, worker, "connect", mode="orca")
            self.send(page, worker, "enable", keys=[KEY])
        dest = profile_path(b, KEY, False)
        with manage.session(b) as worker:
            page = page_for(b, self.url)
            self.send(page, worker, "connect", mode="orca")
            state = self.send(page, worker, "enable", keys=[KEY])
            self.assertEqual(state["pending"], 0)
            pid, review = next(iter(state["reviews"].items()))
            self.assertIn(CODE, review["after"].values())
            self.assertFalse(state["compact"])
            result = self.send(page, worker, "review_code", pid=pid, token=review["token"])
            self.assertEqual(result["pending"], 1)
            with self.assertRaises(ValueError):
                manage.apply(b)
        self.assertFalse(dest.exists())
        self.closed.side_effect = ValueError("Orca")
        with self.assertRaises(ValueError):
            manage.apply(b)
        self.assertFalse(dest.exists())
        self.closed.side_effect = None
        self.assertEqual(manage.apply(b), 1)
        self.assertEqual(read(dest)["before_layer_change_gcode"], CODE)
        with manage.session(b) as worker:
            page = page_for(b, self.url)
            self.assertFalse(self.send(page, worker, "status")["pending"])
            write(dest, dict(read(dest), layer_height="0.20"))
            self.send(page, worker, "manual")
        self.assertEqual(manage.apply(a), 1)
        self.assertEqual(read(profile_path(a, KEY, False))["layer_height"], "0.20")
        db = RemoteMoon(self.url, self.vault).inventory()
        self.assertEqual(len([v for v in db.values() if v.get("pid") == pid]), 2)
        self.assertEqual(len([k for k in db if k.startswith("device_")]), 2)
