"""Завершение проверенного обмена при выходе из тестовой Orca."""

from unittest.mock import patch

from client import Client
from files import profile_path, read, scan, write
from finish import finish_pending

from .fixtures import SYSTEM_KEYS
from .test_engine import D, F, M, P, Stand, edit, loaded


class Finish(Stand):
    def stage_child(self):
        self.seed([P])
        edit(self.a, P, layer_height="0.19")
        self.sync(self.a)
        self.sync(self.b)
        self.assertEqual(len(self.b.pending), 1)
        return self.b

    def test_apply_with_no_network_and_verify_on_next_start(self):
        self.seed()
        edit(self.b, P, layer_height="0.19")
        edit(self.b, M, printable_height="274")
        edit(self.b, F, nozzle_temperature=["254"])
        self.sync(self.b)
        self.sync(self.a)
        with patch.object(self.moon, "request", side_effect=AssertionError("Сеть при выходе")):
            self.assertEqual(finish_pending(self.a), 3)
            self.assertEqual(finish_pending(self.a), 0)
        self.assertEqual({job["phase"] for job in self.a.pending.values()}, {"verify"})
        self.assertEqual(scan(self.a.root)[0][P]["payload"]["layer_height"], "0.19")
        self.assertIn("print_host", read(profile_path(self.a.root, M, False)))
        after = self.client("A")
        self.sync(after)
        self.assertFalse(after.pending or after.errors)
        self.assertEqual(len(self.server.posts), 7)

    def test_stale_session_and_unsaved_edits_do_not_apply(self):
        c = self.stage_child()
        source = profile_path(c.root, P, False)
        before = source.read_bytes()
        for field, value in (
            ("dirty", True),
            ("online", False),
            ("loaded", None),
            ("current", lambda: False),
            ("h", None),
            ("clock", lambda: self.now + 60),
            ("clock", lambda: self.now - 1),
        ):
            with self.subTest(field=field), patch.object(c, field, value):
                self.assertEqual(finish_pending(c), 0)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(finish_pending(c), 1)

    def test_change_in_plan_or_persistent_state_blocks_write(self):
        c = self.stage_child()
        pid = c.by_key()[P]
        c.pending[pid]["data"]["layer_height"] = "0.95"
        c.commit()
        self.assertEqual(finish_pending(c), 0)
        c.pending[pid]["data"]["layer_height"] = "0.19"
        self.assertEqual(finish_pending(c), 0)
        self.assertEqual(scan(c.root)[0][P]["payload"]["layer_height"], "0.16")

    def test_changed_parent_blocks_child(self):
        c = self.stage_child()
        edit(c, D, wall_loops="7")
        self.assertEqual(finish_pending(c), 0)
        local = scan(c.root)[0]
        self.assertEqual(local[P]["payload"]["layer_height"], "0.16")
        self.assertEqual(local[D]["payload"]["wall_loops"], "7")

    def test_changed_local_only_fields_block_write(self):
        c = self.stage_child()
        edit(c, P, print_host="new-local.invalid")
        self.assertEqual(finish_pending(c), 0)
        self.assertEqual(read(profile_path(c.root, P, False))["print_host"], "new-local.invalid")

    def test_code_approval_rechecked(self):
        self.seed([P])
        a, b = self.a, self.b
        edit(a, P, before_layer_change="; synthetic")
        self.sync(a)
        self.sync(b)
        pid = b.by_key()[P]
        self.assertEqual(finish_pending(b), 0)
        b.approve_code(pid, b.reviews[pid]["token"], True)
        self.sync(b)
        self.assertIn(pid, b.pending)
        b.approved.clear()
        b.commit()
        self.assertEqual(finish_pending(b), 0)
        self.assertNotIn("before_layer_change", scan(b.root)[0][P]["payload"])

    def test_rename_checks_dependents_and_preserves_identity(self):
        self.seed([P])
        a, b = self.a, self.b
        parent = a.by_key()[D]
        a.rename(parent, "New Parent", a.h.latest(parent)["op"], True)
        self.sync(a)
        self.sync(b)
        self.assertEqual(finish_pending(b), 2)
        self.assertNotIn(D, loaded(b.root))
        after = self.client("B")
        self.sync(after)
        self.assertEqual(after.by_key()["process/New Parent"], parent)
        self.assertEqual(scan(b.root)[0][P]["payload"]["inherits"], "New Parent")

    def test_native_first_download_and_identity_check(self):
        self.a.enroll([P])
        self.sync(self.a)
        root = self.b.root / ".orcavault"
        marker = root / "installation.json"
        identity = dict(device=self.b.device, account="default")
        write(marker, identity)
        b = Client(root, self.moon, clock=lambda: self.now)
        b.host(SYSTEM_KEYS, loaded=loaded(root))
        b.enroll([P])
        self.sync(b)
        write(marker, dict(identity, device=self.a.device))
        self.assertEqual(finish_pending(b), 0)
        write(marker, identity)
        self.assertEqual(finish_pending(b), 2)
        self.assertEqual({P, D}, {k for k in loaded(root) if k.startswith("process/")})

    def test_interrupted_write_resumes_after_revalidation(self):
        c = self.stage_child()

        def stop(step):
            if step == "written_commit":
                raise RuntimeError("interruption")

        c.hit = stop
        with self.assertRaisesRegex(RuntimeError, "interruption"):
            finish_pending(c)
        restarted = self.client("B")
        self.assertEqual(finish_pending(restarted), 0)
        self.sync(restarted)
        self.assertEqual(finish_pending(restarted), 1)
        after = self.client("B")
        self.sync(after)
        self.assertFalse(after.pending or after.errors)
        self.assertEqual(scan(after.root)[0][P]["payload"]["layer_height"], "0.19")

    def test_restore_since_staging_cancels_pending_deletion(self):
        self.seed([F])
        a, b = self.a, self.b
        pid = a.by_key()[F]
        original = a.h.latest(pid)["op"]
        profile_path(a.root, F, False).unlink()
        self.sync(a)
        a.decide_remove([pid], "drop", True)
        self.sync(a)
        self.sync(b)
        self.assertIn(pid, b.pending)
        a.restore(pid, original, a.h.latest(pid)["op"], True)
        self.sync(a)
        b.h = b.inventory()
        self.assertEqual(finish_pending(b), 0)
        self.assertIn(F, loaded(b.root))


class NativeRecovery(Stand):
    def setUp(self):
        super().setUp()
        self.seed([P, F])
        self.root = self.b.root / ".orcavault"
        write(self.root / "installation.json", dict(device=self.b.device, account="default"))
        self.b = self.start_native()
        self.b.enroll([P, F])
        self.sync(self.b)

    def start_native(self):
        client = Client(self.root, self.moon, clock=lambda: self.now)
        client.host(SYSTEM_KEYS, loaded=loaded(self.root))
        with (
            patch("client.write", side_effect=AssertionError("Запись при открытой Orca")),
            patch.object(client, "retire_file", side_effect=AssertionError("Удаление при открытой Orca")),
        ):
            self.sync(client, reason="startup")
        return client

    def interrupt(self, point):
        def stop(step):
            if step == point:
                raise RuntimeError(step)

        self.sync(self.a)
        self.sync(self.b)
        self.posts = list(self.server.posts)
        self.b.hit = stop
        with self.assertRaisesRegex(RuntimeError, point):
            finish_pending(self.b)

    def test_interrupted_update_does_not_publish_an_echo(self):
        edit(self.a, F, nozzle_temperature=["251"])
        self.interrupt("file_read_back")
        for _ in range(2):
            client = self.start_native()
            self.assertEqual(self.server.posts, self.posts)
            self.assertFalse(client.pending or client.errors)
            self.assertEqual(finish_pending(client), 0)
        self.assertEqual(read(profile_path(self.root, F, False))["nozzle_temperature"], ["251"])

    def test_interrupted_rename_finishes_only_on_exit(self):
        pid = self.a.by_key()[D]
        self.a.rename(pid, "New Parent", self.a.h.latest(pid)["op"], True)
        self.interrupt("file_replaced")
        for _ in range(2):
            client = self.start_native()
            self.assertFalse(client.errors)
            self.assertEqual(client.pending[pid]["phase"], "written")
            self.assertIn(D, loaded(self.root))
            self.assertEqual(read(profile_path(self.root, P, False))["inherits"], "OV Parent")
        self.assertEqual(finish_pending(client), 2)
        self.assertEqual(finish_pending(client), 0)
        self.assertNotIn(D, loaded(self.root))
        self.assertEqual(read(profile_path(self.root, P, False))["inherits"], "New Parent")
        after = self.start_native()
        self.assertEqual(after.by_key()["process/New Parent"], pid)
        self.assertFalse(after.pending or after.errors)
        self.assertEqual(self.server.posts, self.posts)

    def test_interrupted_rename_rejects_modified_destination(self):
        pid = self.a.by_key()[F]
        self.a.rename(pid, "Renamed", self.a.h.latest(pid)["op"], True)
        self.interrupt("file_replaced")
        dest = profile_path(self.root, "filament/Renamed", False)
        write(dest, dict(read(dest), print_host="private.invalid"))
        client = self.start_native()
        self.assertIn(F, client.errors)
        self.assertEqual(finish_pending(client), 0)
        self.assertIn(F, loaded(self.root))
        self.assertEqual(read(dest)["print_host"], "private.invalid")
        self.assertEqual(self.server.posts, self.posts)

    def test_interrupted_rename_rechecks_parent_before_relinking_child(self):
        pid = self.a.by_key()[D]
        self.a.rename(pid, "New Parent", self.a.h.latest(pid)["op"], True)
        self.interrupt("file_replaced")
        client = self.start_native()
        dest = profile_path(self.root, "process/New Parent", True)
        write(dest, dict(read(dest), before_layer_change="; local edit"))
        self.assertEqual(finish_pending(client), 0)
        self.assertEqual(read(profile_path(self.root, P, False))["inherits"], "OV Parent")
        self.assertIn(D, loaded(self.root))

    def test_missing_rename_copy_is_staged_again(self):
        pid = self.a.by_key()[F]
        self.a.rename(pid, "Renamed", self.a.h.latest(pid)["op"], True)
        self.interrupt("file_replaced")
        self.assertEqual(self.start_native().pending[pid]["phase"], "written")
        dest = profile_path(self.root, "filament/Renamed", False)
        dest.unlink()
        client = self.start_native()
        self.assertEqual(client.pending[pid]["phase"], "staged")
        self.assertFalse(dest.exists())
        self.assertEqual(finish_pending(client), 1)
        self.assertEqual(self.start_native().by_key()["filament/Renamed"], pid)
        self.assertEqual(self.server.posts, self.posts)
