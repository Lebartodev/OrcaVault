"""Запуск плагина и обмен сообщениями без Orca и настоящего принтера."""

import sqlite3
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread, current_thread
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from files import read, write
from native_runtime import (
    ACCOUNT_ERROR,
    LEGACY_ERROR,
    STATE_ERROR,
    WORKER_ERROR,
    NativeWorker,
    account_folder,
    initialize_native,
    lock_file,
    storage_context,
)
from presets import SYSTEM
from store import Store
from transport import RemoteMoon

from .fixtures import prepare
from .simulator import initialize, stand
from .test_engine import loaded


class NativeRuntime(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / "Тест плагина"
        self.data = self.home / "A"
        self.default = self.data / "user/default"
        self.root = self.data / ".orcavault"
        self.marker = self.root / "installation.json"
        self.home.mkdir()

    def worker(self):
        worker = NativeWorker(self.data, "1.0.0")
        self.addCleanup(self.close, worker)
        return worker

    def close(self, worker):
        worker.stop(exiting=False)
        if worker.thread:
            worker.thread.join(3)
            self.assertFalse(worker.thread.is_alive())

    def test_storage_and_account_selection(self):
        storage = self.data / "orca_plugins/plugin_data/OrcaVault"
        storage.mkdir(parents=True)
        self.assertEqual(storage_context(storage), (self.data, None))
        for folder in (storage.parent, self.data / "other/plugin_data/OrcaVault"):
            with self.assertRaisesRegex(ValueError, STATE_ERROR):
                storage_context(folder)
        with self.assertRaisesRegex(ValueError, ACCOUNT_ERROR):
            account_folder(self.data, set())
        self.default.parent.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, ACCOUNT_ERROR):
            account_folder(self.data, set())
        numeric = self.data / "user/123456"
        numeric.mkdir()
        self.assertEqual(account_folder(self.data, set()), "123456")
        self.default.mkdir()
        self.assertEqual(account_folder(self.data, {self.default}), "default")
        for accounts in (set(), {self.default, numeric}):
            with self.assertRaisesRegex(ValueError, ACCOUNT_ERROR):
                account_folder(self.data, accounts)
        self.assertEqual(account_folder(self.data, {numeric}), "123456")
        for invalid in (self.home / "default", self.data / "user/１２", self.data / "user" / ("9" * 33)):
            invalid.mkdir()
            with self.assertRaisesRegex(ValueError, ACCOUNT_ERROR):
                account_folder(self.data, {invalid})

    def test_cloud_storage_fails_closed_for_incomplete_or_untrusted_paths(self):
        base = self.data / "orca_plugins/plugin_data"
        for path in (
            base / "_subscribed",
            base / "_subscribed/123",
            base / "_subscribed/default/plugin",
            base / "_subscribed/１２/plugin",
            base / "_subscribed/abcdefgh-1234-1234-1234-123456789012/plugin",
            base / "_subscribed/123/extra/plugin",
            base / "other/123/plugin",
            self.data / "other/plugin_data/_subscribed/123/plugin",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                storage_context(path)

    def test_upgrade_preserves_device_and_refuses_account_change(self):
        device = uuid4().hex
        write(self.marker, dict(device=device, account="123", version="0.5.2", sha256="legacy"))
        queue = self.root / "saved.sqlite"
        queue.write_bytes(b"pending")
        initialize_native(self.root, "123", "1.0.0")
        initialize_native(self.root, "123", "1.0.1")
        with self.assertRaisesRegex(ValueError, ACCOUNT_ERROR):
            initialize_native(self.root, "default", "1.0.1")
        self.assertEqual(
            read(self.marker), dict(device=device, account="123", version="1.0.1", native=True, sha256=None)
        )
        self.assertEqual(queue.read_bytes(), b"pending")

    def test_existing_adapter_or_unowned_state_blocks_bootstrap(self):
        self.default.mkdir(parents=True)
        worker = self.worker()
        for path, error in (
            (self.data / "orca_plugins/orcavault/orcavault.py", LEGACY_ERROR),
            (self.root / "install.pending.json", LEGACY_ERROR),
            (self.root / "bindings.json", STATE_ERROR),
            (self.root / "saved.sqlite", STATE_ERROR),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, error):
                worker.start(set())
            self.assertFalse(self.marker.exists())
            path.unlink()
        worker.start(set())
        self.assertEqual(read(self.marker)["account"], "default")

    def test_exclusive_initialization_and_shared_device_across_windows(self):
        self.default.mkdir(parents=True)
        first, second = self.worker(), self.worker()
        self.root.mkdir()
        with lock_file(self.root / "worker.lock"), self.assertRaisesRegex(ValueError, WORKER_ERROR):
            first.start(set())
        self.assertFalse(self.marker.exists())
        first.start(set())
        first.start(set())
        second.start(set())
        self.assertTrue(second.thread.is_alive())
        self.assertNotEqual(first.lease.name, second.lease.name)
        device = read(self.marker)["device"]
        self.close(first)
        second.start(set())
        self.assertEqual(read(self.marker)["device"], device)
        self.close(second)
        self.assertFalse(list(self.root.glob("session-*.lock")))

    def test_denied_thread_can_be_retried_without_recreating_device(self):
        self.default.mkdir(parents=True)
        worker = self.worker()
        deny = patch("native_runtime.Thread.start", side_effect=PermissionError)
        with deny, self.assertRaises(PermissionError):
            worker.start(set())
        device = read(self.marker)["device"]
        self.assertIsNone(worker.thread)
        worker.start(set())
        self.assertTrue(worker.thread.is_alive())
        self.assertEqual(read(self.marker)["device"], device)

    def test_stale_writer_cannot_erase_another_windows_queue(self):
        self.root.mkdir(parents=True)
        vault = uuid4().hex
        first, stale = Store(self.root, vault), Store(self.root, vault)
        first.data["queue"].append({"op": "saved"})
        first.commit(lambda _: None)
        stale.data["last_ok"] = 100
        with self.assertRaises(ValueError):
            stale.commit(lambda _: None)
        self.assertEqual(Store(self.root, vault).data["queue"], [{"op": "saved"}])

    def test_crashed_session_does_not_disable_future_scans(self):
        self.default.mkdir(parents=True)
        self.root.mkdir()
        abandoned = self.root / "session-999999.lock"
        abandoned.touch()
        self.worker().start(set())
        self.assertFalse(abandoned.exists())

    def test_only_last_session_can_apply_on_exit(self):
        self.default.mkdir(parents=True)
        for exiting, busy in ((False, False), (True, True), (True, False)):
            with self.subTest(exiting=exiting, busy=busy), patch("native_runtime.NativeService"):
                worker = self.worker()
                worker.start(set())
                client = worker.service.router.active
                client.pending = {"pid": {}}
                other = lock_file(self.root / "session-other.lock") if busy else nullcontext()
                with other, patch("native_runtime.finish_pending") as finish:
                    worker.stop(exiting)
                    if exiting and not busy:
                        finish.assert_called_once_with(client)
                    else:
                        finish.assert_not_called()
                self.close(worker)

    def start_stand(self, *, empty=False):
        vault = uuid4().hex
        initialize(self.home, vault, empty=empty)
        _, self.server = self.enterContext(stand(self.home, vault, namespace="orcavault"))
        prepare(self.data, vault, self.server.server_port)
        self.host = dict(
            accounts={self.default},
            active="OV Machine",
            mismatch=False,
            dirty=False,
            address=f"http://127.0.0.1:{self.server.server_port}",
            loaded=loaded(self.data),
            systems=list(SYSTEM),
            language="ru",
            slot=None,
        )
        worker = self.worker()
        worker.start(self.host["accounts"])
        return worker

    def test_network_permission_is_distinct_from_an_outage(self):
        worker = self.start_stand()
        with patch(
            "transport.HTTPConnection.request", side_effect=PermissionError("audit permission required")
        ):
            worker.submit(dict(action="connect", requestId=1), self.host)
            _, result = worker.outbox.get(timeout=5)
        self.assertEqual(result["error"], "networkPermission")
        self.assertFalse((self.root / "bindings.json").exists())
        self.assertFalse(self.server.posts)
        worker.submit(dict(action="connect", requestId=2), self.host)
        self.assertTrue(worker.outbox.get(timeout=5)[1]["online"])

    def test_page_and_events_share_a_single_worker(self):
        worker = self.start_stand()
        other = dict(self.host, accounts={self.data / "user/5"})
        with self.assertRaisesRegex(ValueError, ACCOUNT_ERROR):
            worker.submit(dict(action="status", requestId=0), other)
        worker.submit(dict(action="connect", requestId=1), self.host)
        epoch, state = worker.outbox.get(timeout=5)
        self.assertEqual((epoch, state["requestId"], state["online"]), (worker.epoch, 1, True))
        worker.submit(dict(event=("id", "PresetSaved", "OV Spare", "new")), self.host)
        worker.submit(dict(action="status", requestId=2), self.host)
        epoch, state = worker.outbox.get(timeout=5)
        self.assertEqual((epoch, state["requestId"], state["offers"]), (worker.epoch, 2, {"id": "OV Spare"}))

    def test_returning_to_same_printer_does_not_restore_confirmation(self):
        worker = self.start_stand(empty=True)
        worker.submit(dict(action="connect", requestId=1), self.host)
        _, prompt = worker.outbox.get(timeout=5)
        self.assertTrue(prompt["createRequired"])
        worker.observe(dict(self.host, active="OV Other"))
        worker.submit(dict(action="connect", create=True, requestId=2), self.host)
        _, result = worker.outbox.get(timeout=5)
        self.assertIn("error", result)
        self.assertFalse(self.server.posts)

    def test_sqlite_error_invalidates_snapshot_but_allows_retry(self):
        worker = self.start_stand()
        with patch.object(worker.service, "tick", side_effect=sqlite3.OperationalError):
            worker.submit(dict(action="status", requestId=1), self.host)
            epoch, _ = worker.outbox.get(timeout=5)
            with worker.gate:
                self.assertNotEqual(epoch, worker.epoch)
        worker.submit(dict(action="status", requestId=2), self.host)
        epoch, state = worker.outbox.get(timeout=5)
        self.assertEqual((epoch, state["requestId"], state["bound"]), (worker.epoch, 2, False))

    def pause_connect(self):
        worker = self.start_stand()
        entered, resume = Event(), Event()
        exchange = RemoteMoon._exchange
        calls = []

        def delayed(moon, method, key=None, value=None):
            calls.append(current_thread())
            entered.set()
            if not resume.wait(5):
                raise TimeoutError
            return exchange(moon, method, key, value)

        self.enterContext(patch.object(RemoteMoon, "_exchange", delayed))
        self.addCleanup(resume.set)
        worker.submit(dict(action="connect", requestId=1), self.host)
        self.assertTrue(entered.wait(3))
        self.assertEqual(calls, [worker.thread])
        return worker, resume

    def test_switch_revokes_in_flight_and_queued_requests(self):
        worker, resume = self.pause_connect()
        epoch = worker.epoch
        worker.submit(dict(action="connect", requestId=2), self.host)
        worker.submit(dict(action="status", requestId=3), dict(self.host, active="OV Other", address=""))
        resume.set()
        for request_id in (1, 2):
            old, result = worker.outbox.get(timeout=5)
            self.assertEqual((old, result["requestId"]), (epoch, request_id))
            self.assertIn("error", result)
        current, reply = worker.outbox.get(timeout=5)
        self.assertNotEqual(epoch, current)
        self.assertEqual((current, reply["requestId"], reply["bound"]), (worker.epoch, 3, False))
        self.assertFalse(self.server.posts)
        self.assertFalse((self.root / "bindings.json").exists())

    def test_shutdown_never_waits_for_http(self):
        worker, resume = self.pause_connect()
        closing = Thread(target=worker.stop, args=(True,))
        closing.start()
        closing.join(1)
        self.assertFalse(closing.is_alive())
        self.assertTrue(worker.thread.is_alive())
        with self.assertRaisesRegex(ValueError, STATE_ERROR):
            worker.submit(dict(action="status", requestId=2), self.host)
        resume.set()
        worker.thread.join(3)
        self.assertFalse(worker.thread.is_alive())
        self.assertFalse(self.server.posts)
        self.assertFalse(list(self.root.glob("session-*.lock")))
