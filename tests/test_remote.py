"""Проверка внешнего транспорта на раздельных loopback БД."""

import gzip
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from client import Client
from files import profile_path, read, write
from history import History
from transport import MissingItem, Offline, RemoteMoon

from .fixtures import SYSTEM_KEYS, prepare
from .simulator import initialize, stand


class Remote(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.vault = uuid4().hex
        initialize(self.home, self.vault)
        self.server = self.endpoint(self.vault)
        self.address = "http://127.0.0.1:" + str(self.server.server_port)

    def endpoint(self, vault):
        return self.enterContext(stand(self.home, vault, namespace="orcavault"))[1]

    def test_first_hostname_connection_does_not_open_unnamed_files(self):
        # У новой версии Orca пустой кэш Python. Следим за первой сверкой после загрузки модулей.
        probe = """
import sys
sys.path.insert(0, sys.argv[1])
from transport import RemoteMoon

def audit(event, args):
    if event == "open" and isinstance(args[0], int):
        print(args[1])

sys.addaudithook(audit)
moon = RemoteMoon("http://localhost:" + sys.argv[2], sys.argv[3])
moon.verified_ip = "127.0.0.1"
with moon.session():
    assert moon.identify() == sys.argv[3]
"""
        result = subprocess.run(
            [
                sys.executable, "-I", "-S", "-X", f"pycache_prefix={self.home}", "-c", probe,
                Path(__file__).resolve().parents[1] / "sync", str(self.server.server_port), self.vault,
            ],
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"")

    def test_negotiated_compression_accounts_for_decoded_size(self):
        moon = RemoteMoon(self.address, self.vault, writable=True)
        moon.put(uuid4().hex, {"notes": "x" * 8000})
        plain = moon.inventory()
        size = moon.inventory_bytes
        self.server.compress = True
        self.assertEqual(moon.inventory(), plain)
        self.assertEqual(moon.inventory_bytes, size)
        encoding, wire = self.server.inventories[-1]
        self.assertEqual(encoding, "gzip")
        self.assertLess(wire, size // 2)
        with patch("transport.MAX_RESPONSE", size - 1), self.assertRaisesRegex(ValueError, "размер"):
            moon.inventory()

    def test_rejects_truncated_overlong_and_unknown_encodings(self):
        data = b'{"result":{"namespace":"orcavault","key":null,"value":{}}}'
        packed = gzip.compress(data)
        for encoding, body in (
            ("gzip", packed[:-1]),
            ("gzip", packed + gzip.compress(b" " * 2048)),
            ("gzip", data),
            ("br", data),
            ("identity", data + b" " * 2048),
        ):
            with self.subTest(encoding=encoding, size=len(body)), patch("transport.HTTPConnection") as conn:
                reply = conn.return_value.getresponse.return_value
                reply.status, reply.read.return_value = 200, body
                reply.getheader.return_value = encoding
                with patch("transport.MAX_RESPONSE", 1024), self.assertRaises(ValueError):
                    RemoteMoon(self.address).request("GET")

    def test_only_empty_vault_can_be_initialized(self):
        identifier = uuid4().hex
        initialize(self.home, identifier, empty=True)
        server = self.endpoint(identifier)
        endpoint = "http://127.0.0.1:" + str(server.server_port)
        client = RemoteMoon(endpoint, writable=True)
        with self.assertRaises(MissingItem):
            client.identify()
        with self.assertRaises(ValueError):
            client.initialize()
        self.assertEqual(server.posts, [])
        found = client.initialize(confirmed=True)
        self.assertEqual(RemoteMoon(endpoint, found).identify(), found)
        with self.assertRaises(ValueError):
            RemoteMoon(endpoint, writable=True).initialize(confirmed=True)
        self.assertEqual(server.posts, ["meta"])

    def test_pinned_before_post_and_read_only_default(self):
        c = RemoteMoon(self.address, self.vault)
        self.assertEqual(c.identify(), self.vault)
        with self.assertRaises(ValueError):
            c.request("POST", uuid4().hex, {})
        c = RemoteMoon(self.address, uuid4().hex, writable=True)
        with self.assertRaisesRegex(ValueError, "UUID"):
            c.request("POST", uuid4().hex, {})
        c = RemoteMoon(self.address, self.vault, writable=True)
        for method, key in [
            ("POST", "meta"),
            ("POST", "a.b"),
            ("DELETE", uuid4().hex),
            ("POST", "arbitrary"),
        ]:
            with self.assertRaises(ValueError):
                c.request(method, key, {})
        self.assertFalse(c.can_compact)
        self.assertEqual(self.server.posts, [])

    def test_missing_revision_does_not_make_an_existing_vault_empty(self):
        client = RemoteMoon(self.address, writable=True)
        with self.assertRaises(MissingItem):
            client.request("GET", uuid4().hex)
        with self.assertRaisesRegex(ValueError, "уже существует"):
            client.initialize(confirmed=True)
        self.assertEqual(client.identify(), self.vault)
        self.assertFalse(self.server.posts)

    def test_no_initialization_on_ambiguous_reply(self):
        for status, body in [
            (302, b""),
            (404, b"Not found"),
            (404, b'{"error":{"code":404,"message":"Access policy not found for namespace orcavault"}}'),
            (404, b'{"error":{"code":404,"message":"Namespace orcavault_other not found"}}'),
            (404, b'{"error":{"code":404,"message":"Key in namespace orcavault not found"}}'),
            (404, b"""{"error":{"code":404,"message":"Key 'meta' in namespace 'orcavault' not found"}}"""),
            (200, b'{"result":{"namespace":"orcavault","key":null,"value":null,"value":{}}}'),
        ]:
            with self.subTest(status=status), patch("transport.HTTPConnection") as conn:
                reply = conn.return_value.getresponse.return_value
                reply.getheader.return_value = "identity"
                reply.status, reply.read.return_value = status, body
                with self.assertRaises(ValueError):
                    RemoteMoon(self.address, writable=True).initialize(confirmed=True)
                self.assertEqual(conn.return_value.request.call_count, 1)
                self.assertEqual(conn.return_value.request.call_args.args[0], "GET")

    def test_incomplete_inventory_cannot_rollback_an_acknowledged_revision(self):
        root = self.home / "A"
        prepare(root, self.vault, self.server.server_port)
        moon = RemoteMoon(self.address, self.vault, writable=True)
        c = Client(root, moon)
        c.host(SYSTEM_KEYS)
        selected = "process/OV Spare"
        c.enroll([selected])
        self.assertTrue(c.cycle())
        before = moon.inventory()
        path = profile_path(root, selected, False)
        write(path, dict(read(path), layer_height="0.31"))
        self.assertTrue(c.cycle())
        with patch.object(moon, "inventory", return_value=before):
            c.cycle(closed=True)
            self.assertEqual(read(path)["layer_height"], "0.31")
            self.assertIn(selected, c.errors)
            write(path, dict(read(path), layer_height="0.32"))
            c.cycle()
            self.assertEqual(len(c.queue), 1)
        self.assertTrue(c.cycle())
        self.assertFalse(c.queue)

    def test_invalid_urls_do_not_connect(self):
        for url in [
            "file:///tmp",
            self.address + "/abc",
            self.address + "?a=1",
            self.address + "#x",
            self.address.replace("//", "//user@"),
            "http://example.invalid:0",
            "http://bad host",
            "http://example.invalid\\",
            "https://x.invalid\n",
            "http://example.invalid:",
        ]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                RemoteMoon(url)
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            RemoteMoon("http://server.invalid", auth="api-key", secret="synthetic")
        self.assertTrue(RemoteMoon("https://server.invalid", auth="jwt", secret="synthetic").secure)

    def test_full_vault_remains_readable_and_preserves_outbox(self):
        root = self.home / "A"
        prepare(root, self.vault, self.server.server_port)
        client = Client(root, RemoteMoon(self.address, self.vault, writable=True))
        client.host(SYSTEM_KEYS)
        key = "process/OV Spare"
        client.enroll([key])
        self.assertTrue(client.cycle())
        path = profile_path(root, key, False)
        write(path, dict(read(path), notes="x" * 2048))
        before = list(self.server.posts)
        with patch("transport.MAX_INVENTORY_WRITE", 2048):
            self.assertTrue(client.cycle())
            self.assertEqual(self.server.posts, before)
            self.assertIn(key, client.errors)
            self.assertEqual(len(client.queue), 1)
            other = RemoteMoon(self.address, self.vault)
            self.assertEqual(len(History(other.inventory(), self.vault).rows), 1)
        self.assertTrue(client.cycle())
        self.assertFalse(client.queue)

    def test_authorization_and_rejections(self):
        for mode, header, prefix in [("api-key", "X-Api-Key", ""), ("jwt", "Authorization", "Bearer ")]:
            secret = uuid4().hex
            self.server.auth = header, prefix + secret
            with self.assertRaisesRegex(ValueError, "401") as fail:
                RemoteMoon(self.address, auth=mode, secret="wrong").identify()
            self.assertNotIn(secret, str(fail.exception))
            self.assertNotIn("wrong", str(fail.exception))
            self.assertEqual(RemoteMoon(self.address, auth=mode, secret=secret).identify(), self.vault)
        self.server.denied = True
        with self.assertRaisesRegex(ValueError, "403"):
            RemoteMoon(self.address).identify()
        self.server.offline = True
        with self.assertRaises(Offline):
            RemoteMoon(self.address).identify()
        self.assertFalse(self.server.posts)

    def test_lost_response_restart_no_duplicate(self):
        root = self.home / "A"
        prepare(root, self.vault, self.server.server_port)
        moon = RemoteMoon(self.address, self.vault, writable=True)
        c = Client(root, moon)
        c.host(SYSTEM_KEYS)
        c.enroll(["machine/OV Machine"])
        self.server.lose_reply = True
        self.assertFalse(c.cycle())
        self.assertEqual(len(c.queue), 1)
        op = c.queue[0]["row"]["op"]
        c = Client(root, moon)
        self.assertTrue(c.cycle(), c.errors)
        self.assertEqual(c.queue, [])
        self.assertEqual(self.server.posts, [op])

    def test_two_remote_clients_keep_both_offline_edits(self):
        selected = "filament/OV ABS"
        clients = []
        for name in "AB":
            root = self.home / name
            prepare(root, self.vault, self.server.server_port)
            c = Client(root, RemoteMoon(self.address, self.vault, writable=True))
            c.host(SYSTEM_KEYS)
            c.enroll([selected])
            self.assertTrue(c.cycle(closed=True), c.errors)
            c.host(SYSTEM_KEYS, loaded={selected: False})
            self.assertTrue(c.cycle(), c.errors)
            clients.append(c)
        self.server.offline = True
        for c, value in zip(clients, ["0.041", "0.047"], strict=True):
            path = profile_path(c.root, selected, False)
            write(path, dict(read(path), pressure_advance=[value]))
            self.assertFalse(c.cycle())
            self.assertEqual(len(c.queue), 1)
        self.server.offline = False
        a, b = clients
        pid = a.by_key()[selected]
        for c in [a, b, a]:
            self.assertTrue(c.cycle(), c.errors)
        self.assertEqual(set(a.conflicts[pid]["fields"]), {"pressure_advance"})
        self.assertEqual(set(b.conflicts[pid]["fields"]), {"pressure_advance"})
        h = History(a.moon.inventory(), self.vault)
        self.assertEqual(len(h.versions(pid)), 3)
        self.assertEqual(len(h.tips[pid]), 2)
        self.assertEqual(len(self.server.posts), 3)
