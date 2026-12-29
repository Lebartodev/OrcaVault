"""Штатное подключение в фоновом исполнителе с локальным Moonraker."""

import json
import socket
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from files import profile_path, read, write
from native_service import NativeService
from presets import SYSTEM
from transport import MAX_INVENTORY_WRITE, Offline, RemoteMoon

from .fixtures import prepare
from .simulator import Handler, initialize, stand
from .test_engine import P, edit, loaded


class NativeConnection(TestCase):
    def endpoint(self, *, empty=False):
        vault = uuid4().hex
        initialize(self.home, vault, empty=empty)
        _, server = self.enterContext(stand(self.home, vault, namespace="orcavault"))
        return vault, server, f"http://127.0.0.1:{server.server_port}"

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.vault, self.server, self.url = self.endpoint()
        self.root = self.home / "A/.orcavault"
        prepare(self.root.parent, self.vault, self.server.server_port)
        self.device = uuid4().hex
        write(self.root / "installation.json", dict(device=self.device, account="default"))
        self.host = dict(
            active="OV Machine",
            address=self.url,
            slot="ignored",
            dirty=False,
            loaded=loaded(self.root),
            language="ru",
            systems=list(SYSTEM),
        )
        self.changed = False
        self.start()

    def start(self):
        self.service = NativeService(self.root, lambda: self.changed)

    def call(self, action="status", **fields):
        return self.service.handle(dict(action=action, **fields), self.host)

    def connect(self, **fields):
        return self.call("connect", **({"mode": "orca", "address": self.host["address"]} | fields))

    def named_printer(self):
        """Подменяем только адреса. Все запросы проходят обычный HTTP на loopback."""
        self.host["address"] = "http://lab.local:7125"
        self.ip = "192.0.2.10"
        self.peers = {self.ip: self.server}
        self.dials = []
        connect = socket.create_connection

        def dial(address, *args, **kwargs):
            name, port = address
            self.assertEqual(port, 7125)
            self.dials.append(name)
            ip = self.ip if name == "lab.local" else name
            server = self.peers.get(ip)
            if not server:
                raise ConnectionRefusedError()
            sock = Mock(wraps=connect(("127.0.0.1", server.server_port), *args, **kwargs))
            sock.getpeername.return_value = (ip, port)
            return sock

        self.enterContext(patch("socket.create_connection", dial))

    def test_remember_verified_ip_across_checks_reconnect_and_restart(self):
        self.named_printer()
        state = self.connect()
        self.assertEqual(state.get("resolvedIp"), self.ip)
        for request in (lambda: self.call("manual"), self.connect, self.start, self.call):
            state = request()
            if state is not None:
                self.assertTrue(state["online"])
                self.assertEqual(state["address"], "http://lab.local:7125")
        self.assertEqual(self.dials.count("lab.local"), 1)
        self.assertIn(self.ip, self.dials)

    def test_ip_change_retries_resolution_and_rejects_another_vault(self):
        self.named_printer()
        self.connect()
        old = self.ip
        self.peers.pop(old)
        self.ip = "192.0.2.11"
        self.peers[self.ip] = self.server
        self.dials.clear()
        state = self.call("manual")
        self.assertTrue(state["online"])
        self.assertEqual(self.dials[:2], [old, "lab.local"])
        self.assertEqual(state["resolvedIp"], self.ip)
        _, foreign, _ = self.endpoint()
        self.peers[self.ip] = foreign
        self.service.router.active.moon.sent_at = 0
        self.dials.clear()
        state = self.call("manual")
        self.assertFalse(state["online"])
        self.assertFalse(state.get("resolvedIp"))
        self.assertEqual(self.dials, [self.ip, "lab.local"])
        self.assertFalse(foreign.posts or foreign.inventories)
        self.start()
        self.ip = old
        self.peers[old] = self.server
        self.dials.clear()
        self.assertTrue(self.call()["online"])
        self.assertEqual(self.dials[0], "lab.local")

    def test_reassigned_ip_recovers_without_sending_profiles_to_the_old_peer(self):
        self.named_printer()
        self.connect()
        _, foreign, _ = self.endpoint()
        self.peers[self.ip] = foreign
        self.ip = "192.0.2.12"
        self.peers[self.ip] = self.server
        self.start()
        state = self.call()
        self.assertTrue(state["online"])
        self.assertEqual(state["resolvedIp"], self.ip)
        self.assertFalse(foreign.posts or foreign.inventories)
        self.assertEqual(self.dials.count("lab.local"), 2)

    def test_bad_cache_or_another_address_always_resolves_the_original_name(self):
        self.named_printer()
        self.connect()
        cache = self.root / "addresses.json"
        for value in (
            "not json",
            "[]",
            json.dumps({self.vault: dict(address="http://wrong.local", ip=self.ip)}),
            json.dumps({self.vault: dict(address=self.host["address"], ip="different.local")}),
        ):
            cache.write_text(value, encoding="utf-8")
            self.start()
            self.dials.clear()
            self.assertTrue(self.call()["online"])
            self.assertEqual(self.dials[0], "lab.local")

    def test_permission_denial_does_not_trigger_a_dns_retry(self):
        self.named_printer()
        self.connect()
        self.dials.clear()
        with patch("socket.create_connection", side_effect=PermissionError()) as dial:
            result = self.call("manual")
            self.assertIn("networkPermission", result["errors"].values())
            self.assertEqual(dial.call_count, 1)
        self.assertTrue(self.call("manual")["online"])
        self.assertNotIn("lab.local", self.dials)

    def test_no_blind_retry_if_post_reply_is_lost(self):
        self.named_printer()
        self.connect()
        moon = self.service.router.active.moon
        self.dials.clear()
        self.server.lose_reply = True
        key = "device_" + uuid4().hex
        with self.service._session(self.vault), self.assertRaises(Offline):
            moon.put(key, {"name": "stand", "at": 1})
        self.assertEqual(self.server.posts.count(key), 1)
        self.assertNotIn("lab.local", self.dials)
        self.assertIsNone(moon.verified_ip)
        self.assertTrue(self.call("manual")["online"])
        self.assertEqual(self.dials.count("lab.local"), 1)

    def test_keep_host_header_and_tls_name_on_cached_connections(self):
        self.named_printer()
        seen = []

        def capture(handler):
            seen.append(handler.headers["Host"])
            Handler.handle_item(handler)

        with patch.object(Handler, "do_GET", capture):
            self.connect()
            self.call("manual")
        self.assertTrue(seen)
        self.assertEqual(set(seen), {"lab.local:7125"})
        moon = RemoteMoon("https://lab.local:7125", self.vault)
        moon.verified_ip = self.ip
        with moon.session(), closing(moon._new_connection()) as conn:
            with patch.object(conn._context, "wrap_socket", side_effect=lambda sock, **kw: sock) as wrap:
                conn.connect()
                self.assertEqual(wrap.call_args.kwargs["server_hostname"], "lab.local")
                self.assertEqual(self.dials[-1], self.ip)

    def test_status_refresh_does_not_run_the_minute_timer_early(self):
        now = 1800000000
        self.service.router.clock = lambda: now
        state = self.connect()
        for _ in range(14):
            now += 4
            self.service.refresh()
            self.assertEqual(self.call()["log"], state["log"])
            self.service.tick()
        self.assertEqual(len(self.server.inventories), 1)
        now += 4
        self.service.tick()
        self.assertEqual(len(self.server.inventories), 2)
        self.assertEqual(self.call()["log"][0][1], "Синхронизация без изменений")

    def test_connect_downloads_existing_inventory_once_and_reports_its_size(self):
        state = self.connect()
        self.assertEqual(len(self.server.inventories), 1)
        self.assertEqual(state["bytes"], self.server.inventories[-1][1])
        self.assertEqual(state["writeLimit"], MAX_INVENTORY_WRITE)
        self.call()
        self.assertEqual(len(self.server.inventories), 1)
        self.call("manual")
        self.assertEqual(len(self.server.inventories), 2)

    def test_one_connection_for_mixed_selection_and_automatic_parent(self):
        state = self.connect()
        state = self.call(
            "enable",
            keys=["filament/OV ABS"],
            generation=state["generation"],
            stamp=state["stamp"],
            confirmed=True,
        )
        old = next(r for r in state["rows"] if r["pid"])
        self.server.inventories.clear()
        sockets = set()
        original = Handler.handle_item

        def record(handler):
            sockets.add(handler.connection)
            original(handler)

        with (
            patch.object(Handler, "protocol_version", "HTTP/1.1"),
            patch.object(Handler, "do_GET", record),
            patch.object(Handler, "do_POST", record),
        ):
            result = self.call(
                "selection",
                keys=[P, "machine/OV Machine"],
                detach={old["pid"]: old["ref"]},
                generation=state["generation"],
                stamp=state["stamp"],
                confirmed=True,
            )
        self.assertEqual(len(sockets), 1)
        self.assertEqual(len(self.server.inventories), 3)
        self.assertEqual(
            {r["key"] for r in result["rows"] if r["pid"]}, {P, "machine/OV Machine", "process/OV Parent"}
        )
        self.assertEqual([r["pid"] for r in result["trash"]], [old["pid"]])
        self.assertIn(old["key"], loaded(self.root))
        self.assertFalse(result["queued"] or result["errors"])

    def test_missing_namespace_for_meta_still_needs_full_check(self):
        _, server, url = self.endpoint(empty=True)
        self.host["address"] = url
        with patch("transport.HTTPConnection") as conn:
            reply = conn.return_value.getresponse.return_value
            reply.status = 404
            reply.getheader.return_value = "identity"
            reply.read.return_value = b'{"error":{"code":404,"message":"Namespace orcavault not found"}}'
            self.assertTrue(self.connect()["createRequired"])
            paths = [call.args[1] for call in conn.return_value.request.call_args_list]
            self.assertEqual(len(paths), 2)
            self.assertIn("key=meta", paths[0])
            self.assertNotIn("key=", paths[1])
        self.assertFalse(server.posts)

    def test_discovery_does_not_save_unverified_metadata(self):
        for inventory in ({}, {"meta": {"schema": 2, "vault": uuid4().hex}}):
            with patch.object(RemoteMoon, "request", return_value=inventory), self.assertRaises(ValueError):
                self.connect()
            self.assertFalse((self.root / "bindings.json").exists())
            self.assertFalse(self.server.posts)
        self.server.compress = True
        self.assertTrue(self.connect()["online"])

    def test_select_and_resume_only_after_host_confirmation(self):
        first = self.call()
        self.assertFalse(first["bound"])
        self.assertEqual(first["detected"], self.url)
        self.assertFalse(self.server.posts)
        state = self.connect()
        self.assertTrue(state["online"])
        self.assertEqual(state["device"], self.device)
        self.assertEqual(self.server.posts, ["device_" + self.device])
        selected = self.call(
            "enable", keys=[P], generation=state["generation"], stamp=state["stamp"], confirmed=True
        )
        self.assertEqual(len([r for r in selected["rows"] if r["pid"]]), 2)
        self.start()
        self.assertIsNone(self.service.router.active)
        before = list(self.server.posts)
        self.service.tick()
        self.assertEqual(before, self.server.posts)
        state = self.call()
        self.assertTrue(state["online"])
        self.assertEqual(state["device"], self.device)
        self.assertEqual(selected["vault"], state["vault"])
        self.assertEqual(len([r for r in state["rows"] if r["pid"]]), 2)
        edit(self.service.router.active, P, layer_height="0.22")
        self.service.event("one", "PresetSaved", "OV Child", "overwrite", self.host)
        self.assertEqual(len(self.service.router.active.h.rows), 3)
        self.service.event("two", "PresetSaved", "OV Spare", "new", self.host)
        self.assertEqual(self.call()["offers"], {"two": "OV Spare"})

    def test_active_printer_switch_and_stale_action(self):
        first = self.connect()
        one = self.host
        _, other, url = self.endpoint()
        self.host = dict(one, active="OV Other", address=url)
        self.service.event("one", "PresetSelected", "OV Other", "printer", self.host)
        self.assertIsNone(self.service.router.active)
        self.assertFalse(other.posts)
        second = self.connect()
        self.assertNotEqual(first["vault"], second["vault"])
        self.assertEqual(second["address"], url)
        before = list(other.posts)
        with self.assertRaises(ValueError):
            self.call(
                "enable", keys=[P], generation=first["generation"], stamp=first["stamp"], confirmed=True
            )
        self.service.event("two", "PresetSelected", one["active"], "printer", one)
        self.assertEqual(self.service.router.active.vault, self.vault)
        self.service.tick()
        self.assertEqual(before, other.posts)
        self.host = one
        self.assertTrue(self.call()["online"])

    def test_manual_binding_and_invalid_address(self):
        self.connect()
        self.host["address"] = ""
        self.assertFalse(self.call()["bound"])
        self.assertIsNone(self.service.router.active)
        self.assertTrue(self.connect(mode="manual", address=self.url)["online"])
        self.start()
        self.assertEqual(self.call()["address"], self.url)
        self.assertEqual(self.service.router.slot, self.vault)
        self.host.update(address=self.url + "0", mismatch=True)
        invalid = self.call()
        self.assertEqual((invalid["address"], invalid["detected"]), ("", ""))
        self.assertIsNone(self.service.router.active)
        self.host.update(address="", mismatch=True)
        self.assertFalse(self.call()["bound"])
        self.assertIsNone(self.service.router.active)
        with self.assertRaises(ValueError):
            self.connect(mode="manual", address=self.url)
        self.host.update(address=self.url, mismatch=False)
        with self.assertRaises(ValueError):
            self.connect(mode="manual", address=self.url)

    def test_manual_override_tracks_the_original_printer_and_its_address(self):
        source = "http://printer.local"
        self.host["address"] = source
        args = dict(mode="manual", active="OV Machine", detected=source, address=self.url)
        path = profile_path(self.root, "machine/OV Machine", False)
        before = path.read_bytes()
        state = self.connect(**args)
        self.assertEqual((state["address"], state["detected"]), (self.url, source))
        self.start()
        self.assertTrue(self.call()["online"])
        self.assertEqual(self.call()["address"], self.url)
        self.assertEqual(path.read_bytes(), before)
        for change in (dict(address=""), dict(address="http://new.local"), dict(active="OV Other")):
            with self.subTest(change=change):
                old = self.host
                self.host = dict(old, **change)
                self.assertFalse(self.call()["bound"])
                with self.assertRaises(ValueError):
                    self.connect(**args)
                self.host = old
                self.assertTrue(self.call()["online"])

    def test_explicit_address_change_for_same_vault_and_return_to_profile(self):
        self.connect()
        _, peer = self.enterContext(stand(self.home, self.vault, namespace="orcavault"))
        other = f"http://127.0.0.1:{peer.server_port}"
        origin = dict(active="OV Machine", detected=self.url)
        result = self.connect(**origin, mode="manual", address=other, previous=self.url)
        self.assertTrue(result["online"])
        self.start()
        self.assertEqual(self.call()["address"], other)
        self.assertTrue(self.connect(**origin, previous=other)["online"])
        self.start()
        self.assertEqual(self.call()["address"], self.url)
        self.host["address"] = ""
        self.assertFalse(self.call()["bound"])

    def test_editing_address_cannot_redirect_a_saved_queue_to_another_vault(self):
        self.connect()
        for empty in (False, True):
            _, server, other = self.endpoint(empty=empty)
            with self.subTest(empty=empty), self.assertRaises(ValueError):
                self.connect(
                    mode="manual", active="OV Machine", detected=self.url, address=other, previous=self.url
                )
            self.assertFalse(server.posts)
            self.assertEqual(self.call()["address"], self.url)

    def test_discovery_and_creation_use_one_connection_per_user_action(self):
        _, server, url = self.endpoint(empty=True)
        self.host["address"] = url
        sockets = []
        original = Handler.handle_item

        def record(handler):
            sockets.append(handler.connection)
            original(handler)

        with (
            patch.object(Handler, "protocol_version", "HTTP/1.1"),
            patch.object(Handler, "do_GET", record),
            patch.object(Handler, "do_POST", record),
        ):
            self.assertTrue(self.connect()["createRequired"])
            self.assertEqual(len(sockets), 2)
            self.assertEqual(len(set(sockets)), 1)
            sockets.clear()
            self.assertTrue(self.connect(create=True)["online"])
            self.assertEqual(len(set(sockets)), 1)
            self.assertEqual(server.posts, ["meta", "limit", "device_" + self.device])

    def test_create_requires_fresh_confirmation(self):
        _, server, url = self.endpoint(empty=True)
        self.host["address"] = url
        with self.assertRaises(ValueError):
            self.connect(create=True)
        self.assertTrue(self.connect()["createRequired"])
        self.assertFalse(server.posts)
        self.assertFalse((self.root / "bindings.json").exists())
        self.host["active"] = "OV Other"
        with self.assertRaises(ValueError):
            self.connect(create=True)
        self.host["active"] = "OV Machine"
        with self.assertRaises(ValueError):
            self.connect(create=True)
        self.assertTrue(self.connect()["createRequired"])
        with patch("native_service.time.monotonic", return_value=10**14), self.assertRaises(ValueError):
            self.connect(create=True)
        self.assertFalse(server.posts)
        self.assertTrue(self.connect()["createRequired"])
        created = self.connect(create=True)
        self.assertTrue(created["online"])
        self.assertTrue(created["compact"])
        self.assertEqual(server.posts, ["meta", "limit", "device_" + self.device])
        with self.assertRaises(ValueError):
            self.connect(create=True)
        self.start()
        self.assertTrue(self.call()["online"])
        self.assertEqual(server.posts.count("meta"), 1)

    def test_create_permission_is_revoked_on_dismiss_or_host_change(self):
        _, server, url = self.endpoint(empty=True)
        self.host["address"] = url
        self.assertTrue(self.connect()["createRequired"])
        self.call()
        with self.assertRaises(ValueError):
            self.connect(create=True)
        self.assertTrue(self.connect()["createRequired"])
        other = dict(self.host, active="OV Switched", address=self.url)
        self.service.event("one", "PresetSelected", other["active"], "printer", other)
        self.service.event("two", "PresetSelected", self.host["active"], "printer", self.host)
        with self.assertRaises(ValueError):
            self.connect(create=True)
        self.assertFalse(server.posts)

    def test_change_during_recheck_suppresses_create_and_publication(self):
        _, server, url = self.endpoint(empty=True)
        self.host["address"] = url
        self.assertTrue(self.connect()["createRequired"])
        original = RemoteMoon._exchange

        def switch(moon, method, key=None, value=None):
            try:
                return original(moon, method, key, value)
            finally:
                self.changed = True

        with patch.object(RemoteMoon, "_exchange", switch), self.assertRaises(ValueError):
            self.connect(create=True)
        self.assertFalse(server.posts)
        self.changed = False
        self.host["address"] = self.url
        self.connect()
        before = list(self.server.posts)
        current = self.service.router.active
        with patch.object(RemoteMoon, "_exchange", switch), self.assertRaises(ValueError):
            current.moon.request("POST", uuid4().hex, {})
        self.assertFalse(current.current())
        self.assertEqual(self.server.posts, before)

    def test_known_uuid_at_different_address_requires_new_verification(self):
        self.connect()
        _, other = self.enterContext(stand(self.home, self.vault, namespace="orcavault"))
        self.host["address"] = f"http://127.0.0.1:{other.server_port}"
        with self.assertRaises(ValueError):
            self.connect()
        self.assertIsNone(self.service.router.active)
        self.assertFalse(other.posts)
        self.assertEqual(read(self.root / "bindings.json")[self.vault]["address"], self.url)

    def test_confirmation_does_not_replace_a_competing_initialization(self):
        _, server, url = self.endpoint(empty=True)
        self.host["address"] = url
        self.assertTrue(self.connect()["createRequired"])
        RemoteMoon(url, writable=True).initialize(confirmed=True)
        with self.assertRaises(ValueError):
            self.connect(create=True)
        self.assertEqual(server.posts, ["meta"])
        self.assertFalse((self.root / "bindings.json").exists())

    def test_missing_meta_and_changed_uuid_never_initialize(self):
        self.connect()
        before = list(self.server.posts)
        with closing(sqlite3.connect(self.server.path)) as db, db:
            db.execute("DELETE FROM items")
        with self.assertRaises(ValueError):
            self.connect()
        with closing(sqlite3.connect(self.server.path)) as db, db:
            db.execute(
                "INSERT INTO items VALUES('meta', ?)", (json.dumps(dict(schema=2, vault=uuid4().hex)),)
            )
        with self.assertRaises(ValueError):
            self.connect()
        self.start()
        self.assertFalse(self.call()["online"])
        self.assertEqual(before, self.server.posts)
        self.assertEqual(list(read(self.root / "bindings.json")), [self.vault])

    def test_foreign_content_without_meta_and_ambiguous_404_are_not_empty(self):
        with closing(sqlite3.connect(self.server.path)) as db, db:
            db.execute("UPDATE items SET id='other' WHERE id='meta'")
        with self.assertRaises(ValueError):
            self.connect()
        with patch("transport.HTTPConnection") as conn:
            reply = conn.return_value.getresponse.return_value
            reply.status = 404
            reply.getheader.return_value = "identity"
            reply.read.return_value = b'{"error":{"code":404,"message":"Access policy not found"}}'
            with self.assertRaises(ValueError):
                self.connect()
        self.assertFalse(self.server.posts)

    def test_credentials_remain_in_memory_only(self):
        _, server, url = self.endpoint(empty=True)
        self.host["address"] = url
        secret = uuid4().hex
        server.auth = "X-Api-Key", secret
        with self.assertRaisesRegex(ValueError, "401"):
            self.connect()
        create = self.connect(auth="api-key", secret=secret)
        self.assertTrue(create["createRequired"])
        self.assertNotIn(secret, str(create))
        state = self.connect(auth="api-key", create=True)
        self.assertTrue(state["online"])
        self.assertNotIn(secret, str(state))
        before = list(server.posts)
        self.start()
        state = self.call()
        self.assertFalse(state["bound"])
        self.assertEqual((state["auth"], state["address"]), ("api-key", url))
        self.assertEqual(before, server.posts)
        self.assertTrue(self.connect(auth="api-key", secret=secret)["online"])
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret.encode(), path.read_bytes())

    def test_offline_restart_and_retry_without_open_page(self):
        state = self.connect()
        self.call("enable", keys=[P], generation=state["generation"], stamp=state["stamp"], confirmed=True)
        self.server.offline = True
        path = profile_path(self.root, P, False)
        write(path, dict(read(path), layer_height="0.31"))
        self.start()
        self.service.event("restart", "PresetSelected", self.host["active"], "printer", self.host)
        offline = self.call()
        self.assertEqual(offline["queued"], 1)
        self.assertFalse(offline["hasInventory"])
        self.assertIn("в очереди", offline["errors"]["HTTP"])
        states = {row["key"]: row["state"] for row in offline["rows"]}
        self.assertEqual(states[P], "queued")
        self.assertEqual(states["process/OV Parent"], "unverified")
        self.assertEqual(states["process/OV Spare"], "unverified")
        self.server.offline = False
        self.service.router.active.s["retry"] = 1
        before = len(self.server.posts)
        self.service.tick()
        self.assertEqual(len(self.server.posts), before + 2)
        online = self.call()
        self.assertEqual(online["queued"], 0)
        self.assertTrue(online["online"])
        self.assertTrue(online["hasInventory"])
        self.assertEqual(next(r["state"] for r in online["rows"] if r["key"] == P), "same")

    def test_offline_preserves_last_inventory_even_when_empty(self):
        state = self.connect()
        self.assertEqual(state["versions"], {})
        self.assertTrue(state["hasInventory"])
        self.server.offline = True
        offline = self.call("manual")
        self.assertFalse(offline["online"])
        self.assertTrue(offline["hasInventory"])
        self.assertEqual(offline["queued"], 0)
        self.assertEqual(offline["errors"]["HTTP"], "Нет связи с Moonraker")

    def test_saved_connection_waits_for_explicit_retry_after_permission_prompt(self):
        self.connect()
        self.start()
        with patch(
            "transport.HTTPConnection.request", side_effect=PermissionError("audit permission required")
        ) as send:
            offline = self.call()
            self.assertFalse(offline["online"])
            self.assertIn("networkPermission", offline["errors"].values())
            self.service.router.active.s["retry"] = 1
            self.service.tick()
            self.service.event("one", "PresetSaved", "OV Spare", "overwrite", self.host)
            self.assertEqual(send.call_count, 1)
        self.assertTrue(self.call("manual")["online"])

    def test_denial_offline_and_stale_host_are_not_bindings(self):
        self.server.denied = True
        with self.assertRaisesRegex(ValueError, "403"):
            self.connect()
        self.server.denied = False
        self.server.offline = True
        with self.assertRaises(Offline):
            self.connect()
        self.server.offline = False
        with self.assertRaises(ValueError):
            self.connect(active="Other")
        with self.assertRaises(ValueError):
            self.connect(address=self.url + "0")
        self.changed = True
        with self.assertRaises(ValueError):
            self.connect()
        self.assertFalse((self.root / "bindings.json").exists())
        self.assertFalse(self.server.posts)
