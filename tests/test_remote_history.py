"""Лимит просмотра на Moonraker без блокировки между клиентами."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from client import Client
from files import profile_path, read, write
from history import DAYS30, revision
from presenter import ConnectedMoon, apply_request, view
from transport import RemoteMoon

from .fixtures import SYSTEM, SYSTEM_KEYS, fixture, prepare
from .simulator import initialize, stand
from .test_engine import F, Stand, edit, loaded


class RemoteHistory(Stand):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.now = 1800000000
        self.vault = uuid4().hex
        initialize(self.home, self.vault)
        _, self.server = self.enterContext(stand(self.home, self.vault, namespace="orcavault"))
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        for name in "AB":
            prepare(self.home / name, self.vault, self.server.server_port)
        self.a, self.b = self.client("A"), self.client("B")
        self.moon = self.a.moon

    def client(self, name):
        root = self.home / name
        device = read(root / ".ov-stage-b")["device"]
        moon = ConnectedMoon(self.url, self.vault, device)
        c = Client(root, moon, clock=lambda: self.now)
        c.host(SYSTEM_KEYS, loaded=loaded(root))
        return c

    def submit(self, state, action, *, confirmed=True, **args):
        req = dict(action=action, stamp=state["stamp"], generation=1, confirmed=confirmed, **args)
        apply_request(self.a, 1, req)

    def grow(self, count):
        self.seed([F])
        pid = self.a.by_key()[F]
        head = self.a.h.latest(pid)
        for i in range(count - 1):
            payload = dict(head["payload"], nozzle_temperature=[str(240 + i % 20)])
            head = revision(self.vault, pid, "other", self.now, "save", "filament", payload, [head])
            self.moon.put(head["op"], head)
        self.a = self.restart(self.a)
        self.moon = self.a.moon
        return pid

    def remove(self, mode="detach"):
        pid = self.a.by_key()[F]
        if mode == "drop":
            profile_path(self.a.root, F, False).unlink()
            self.sync(self.a)
        self.a.decide_remove([pid], mode, True)
        self.sync(self.a)
        return self.a.h.latest(pid)["op"]

    def base(self, name, *, previous=None, parent=None):
        payload = fixture("process", name, inherits=parent["name"] if parent else SYSTEM["process"])
        row = revision(
            self.vault,
            previous["pid"] if previous else uuid4().hex,
            "other",
            self.now,
            "save",
            "process",
            payload,
            [previous] if previous else [],
            parent["pid"] if parent else None,
            folder=True,
        )
        self.moon.put(row["op"], row)
        return row

    def rename_in_orca(self, *names):
        self.seed([F])
        path = profile_path(self.a.root, F, False)
        old = read(path)
        path.unlink()
        for name in names:
            write(
                profile_path(self.a.root, "filament/" + name, False),
                dict(old, name=name, filament_settings_id=[name]),
            )
        self.a.host(SYSTEM_KEYS, loaded=loaded(self.a.root))
        self.sync(self.a)
        return view(self.a, 1, {})

    def test_confirm_orca_rename_preserves_history_on_both_clients(self):
        state = self.rename_in_orca("OV Plastic")
        target = "filament/OV Plastic"
        a = self.a
        pid = a.by_key()[F]
        head = a.h.latest(pid)
        old = next(r for r in state["rows"] if r["key"] == F)
        self.assertEqual(old["renameTarget"], target)
        self.assertEqual(head["event"], "save")
        self.assertTrue(old["missing"])
        a.offer("new", "OV Plastic")
        fields = dict(pid=pid, target=target, op=head["op"])
        with self.assertRaises(ValueError):
            self.submit(state, "link_rename", **fields, confirmed=False)
        self.assertIn(F, a.by_key())
        self.submit(state, "link_rename", **fields)
        self.assertFalse(a.pending or a.queue or a.s["offers"])
        self.assertEqual(a.by_key()[target], pid)
        self.assertEqual(a.h.latest(pid)["parents"], [head["op"]])
        self.assertEqual(a.h.latest(pid)["event"], "rename")
        for client in (self.restart(a), self.restart(self.b)):
            self.assertEqual(client.by_key()[target], pid)
            self.assertNotIn(F, loaded(client.root))
            self.assertEqual(len(client.h.versions(pid)), 2)

    def test_renamed_copy_must_be_unique_unchanged_and_loaded(self):
        state = self.rename_in_orca("One", "Two")
        pid = self.a.by_key()[F]
        target = "filament/One"
        fields = dict(pid=pid, target=target, op=self.a.h.latest(pid)["op"])

        def rejected(snapshot):
            old = next(r for r in snapshot["rows"] if r["key"] == F)
            self.assertIsNone(old["renameTarget"])
            with self.assertRaises(ValueError):
                self.submit(snapshot, "link_rename", **fields)
            self.assertFalse(self.a.queue)
            self.assertIn(F, self.a.by_key())

        rejected(state)
        profile_path(self.a.root, "filament/Two", False).unlink()
        self.a.host(SYSTEM_KEYS, loaded={})
        self.sync(self.a)
        rejected(view(self.a, 1, {}))
        self.a.host(SYSTEM_KEYS, loaded=loaded(self.a.root))
        self.sync(self.a)
        stale = view(self.a, 1, {})
        edit(self.a, target, pressure_advance=["0.041"])
        with self.assertRaisesRegex(ValueError, "Данные изменились"):
            self.submit(stale, "link_rename", **fields)
        rejected(view(self.a, 1, {}))

    def test_rename_rechecks_peer_edit_before_confirmation(self):
        state = self.rename_in_orca("OV Plastic")
        pid = self.a.by_key()[F]
        old = next(r for r in state["rows"] if r["key"] == F)
        edit(self.b, F, pressure_advance=["0.042"])
        self.sync(self.b)
        with self.assertRaisesRegex(ValueError, "Данные изменились"):
            self.submit(state, "link_rename", pid=pid, target=old["renameTarget"], op=old["ref"])
        self.sync(self.a)
        row = next(r for r in view(self.a, 1, {})["rows"] if r["key"] == F)
        self.assertIsNone(row["renameTarget"])
        self.assertIn(F, self.a.by_key())
        self.assertFalse(self.a.queue)

    def test_restore_cannot_make_a_descendant_its_parent(self):
        parent = self.base("Parent")
        source = self.base("Child", parent=parent)
        head = self.base("Child", previous=source)
        self.base("Parent", previous=parent, parent=head)
        before = self.moon.inventory()
        with self.assertRaisesRegex(ValueError, "Цикл наследования"):
            self.a.restore(source["pid"], source["op"], head["op"], True)
        self.assertFalse(self.a.queue)
        self.assertEqual(self.moon.inventory(), before)

    def test_restore_retry_rechecks_entire_chain_after_offline_change(self):
        parent = self.base("Parent")
        source = self.base("Child", parent=parent)
        head = self.base("Child", previous=source)
        self.a.restore(source["pid"], source["op"], head["op"], True)
        op = self.a.queue[0]["row"]["op"]
        middle = self.base("Middle", parent=head)
        self.base("Parent", previous=parent, parent=middle)
        self.a = self.client("A")
        self.sync(self.a)
        self.assertNotIn(op, self.server.posts)
        self.assertFalse(self.a.queue)
        self.assertEqual(self.a.errors["process/Child"], "Цикл наследования")
        self.assertEqual(self.a.h.latest(source["pid"]), head)

    def test_restore_may_use_a_renamed_parent_with_a_valid_chain(self):
        parent = self.base("Parent")
        source = self.base("Child", parent=parent)
        head = self.base("Child", previous=source)
        self.a.restore(source["pid"], source["op"], head["op"], True)
        self.base("Renamed", previous=parent, parent=self.base("Root"))
        self.sync(self.a)
        restored = self.a.h.latest(source["pid"])
        self.assertEqual(restored["event"], "restore")
        self.assertEqual(self.a.h.effective(restored)["inherits"], "Renamed")

    def test_restore_retry_rejects_a_missing_grandparent(self):
        root = self.base("Root")
        parent = self.base("Parent", parent=root)
        source = self.base("Child", parent=parent)
        head = self.base("Child", previous=source)
        self.a.restore(source["pid"], source["op"], head["op"], True)
        op = self.a.queue[0]["row"]["op"]
        tomb = revision(
            self.vault, root["pid"], "other", self.now, "detach", "process", None, [root], folder=True
        )
        self.moon.put(tomb["op"], tomb)
        self.sync(self.a)
        self.assertNotIn(op, self.server.posts)
        self.assertFalse(self.a.queue)
        self.assertEqual(self.a.errors["process/Child"], "Нужен проверенный родитель")

    def test_limit_has_its_own_checked_write(self):
        for bad in (False, True, 10.0, "25", None, 1, -1):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.moon.put_limit(bad)
        for moon in (
            RemoteMoon(self.url, self.vault, writable=True),
            ConnectedMoon(self.url, None, self.a.device),
            ConnectedMoon(self.url, uuid4().hex, self.a.device),
        ):
            with self.assertRaises(ValueError):
                moon.put_limit(25)
        with patch.object(self.moon, "writable", False), self.assertRaises(ValueError):
            self.moon.put_limit(10)
        for key in ("limit", "meta", "cut_" + uuid4().hex, "gone_" + uuid4().hex):
            for method in ("POST", "DELETE"):
                with self.assertRaises(ValueError):
                    self.moon.request(method, key, 25)
        self.assertFalse(self.server.posts)
        with patch.object(self.moon, "request", return_value=10.0), self.assertRaises(ValueError):
            self.moon.put_limit(10)
        self.assertEqual(self.server.posts, ["limit"])

    def test_limit_denied_does_not_disable_sync(self):
        self.seed([F])
        state = view(self.a, 1, {})
        with (
            patch.object(self.moon, "put_limit", side_effect=ValueError("403")),
            self.assertRaises(ValueError),
        ):
            self.submit(state, "limit", limit=10)
        self.assertTrue(self.a.online)
        self.assertEqual(self.a.h.limit, 25)
        edit(self.a, F, nozzle_temperature=["255"])
        self.sync(self.a)
        self.assertEqual(len(self.a.h.rows), 2)

    def test_T07_limits_keep_graph_and_expire_only_view(self):
        pid = self.grow(102)
        for limit in (100, 50, 25, 10, 0, 10):
            self.submit(view(self.a, 1, {}), "limit", limit=limit)
            state = view(self.a, 1, {})
            self.assertTrue(state["supportsLimit"])
            self.assertFalse(state["compact"])
            self.assertEqual(len(state["versions"][pid]), limit or 102)
            self.assertEqual(len(self.a.h.versions(pid)), 102)
            self.assertEqual(self.b.inventory().limit, limit)
        tomb = self.remove()
        original = self.moon.inventory()
        self.now += 29 * 86400
        self.sync(self.a)
        state = view(self.a, 1, {})
        self.assertEqual(len(state["versions"][pid]), 11)
        self.assertEqual(state["trash"][0]["op"], tomb)
        source = state["versions"][pid][1]["op"]
        self.now += 86400
        with self.assertRaisesRegex(ValueError, "версию"):
            self.submit(state, "restore", pid=pid, op=source, expected=tomb)
        self.now += 86400
        self.sync(self.a)
        state = view(self.a, 1, {})
        self.assertFalse(state["trash"] or state["versions"])
        edit(self.b, F, nozzle_temperature=["253"])
        self.sync(self.b)
        self.assertNotIn(pid, self.b.links)
        self.assertIn(F, loaded(self.b.root))
        self.assertEqual(original, self.moon.inventory())
        self.assertEqual(set(original), {"meta", "limit", *self.a.h.rows})
        self.assertEqual(len(self.a.h.rows), 103)

    def enable_cleanup(self, limit=10):
        self.submit(view(self.a, 1, {}), "limit", limit=limit, cleanup=True)
        self.assertTrue(view(self.a, 1, {})["compact"])

    def test_T07_migration_requires_consent_and_clears_payloads(self):
        pid = self.grow(12)
        self.a.set_limit(10, True)
        self.sync(self.a)
        self.assertEqual(len(self.a.h.versions(pid)), 12)
        before = self.moon.inventory()
        old = self.a.h.versions(pid)[-2:]
        self.enable_cleanup()
        after = self.moon.inventory()
        self.assertEqual(len(self.b.inventory().versions(pid)), 10)
        self.assertEqual(set(after), set(before))
        for row in old:
            marker = after[row["op"]]
            self.assertNotIn("payload", marker)
            self.assertNotIn("name", marker)
            self.assertLess(len(str(marker)), len(str(row)))
        for row in self.a.h.versions(pid):
            self.assertEqual(row, before[row["op"]])
        self.assertFalse(self.a.h.errors)
        self.a.set_limit(0, True)
        self.sync(self.a)
        self.assertTrue(view(self.a, 1, {})["compact"])
        self.assertEqual(len(self.a.h.versions(pid)), 10)

    def test_T07_day_30_and_late_offline_edit_after_detach(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        self.enable_cleanup(0)
        tomb = self.remove()
        before = self.moon.inventory()
        self.now += DAYS30 - 1
        self.sync(self.a)
        self.assertEqual(self.moon.inventory(), before)
        self.now += 1
        self.sync(self.a)
        self.assertFalse(self.a.h.versions(pid))
        self.assertFalse(view(self.a, 1, {})["trash"])
        after = self.moon.inventory()
        self.assertNotIn("OV ABS", str(after))
        self.assertNotIn("nozzle_temperature", str(after))
        self.assertEqual(after[tomb]["event"], "detach")
        edit(self.b, F, nozzle_temperature=["253"])
        self.sync(self.b)
        self.assertNotIn(pid, self.b.links)
        self.assertEqual(read(profile_path(self.b.root, F, False))["nozzle_temperature"], ["253"])
        self.assertEqual(self.moon.inventory(), after)

    def test_T15_pruned_base_needs_choice_after_retry(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        edit(self.b, F, filament_flow_ratio=["0.96"])
        self.b.capture()
        self.enable_cleanup()
        for temp in range(251, 261):
            edit(self.a, F, nozzle_temperature=[str(temp)])
            self.sync(self.a)
        self.assertIn(self.b.links[pid]["base"]["op"], self.history().cut)
        self.b = self.restart(self.b)
        self.assertEqual(set(self.b.conflicts[pid]["fields"]), {"*"})
        self.assertEqual(len(self.b.h.versions(pid)), 11)
        self.assertFalse(self.b.pending or self.b.queue)

    def test_T15_late_edit_conflicts_with_purged_drop(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        self.enable_cleanup()
        tomb = self.remove("drop")
        self.now += DAYS30
        self.sync(self.a)
        self.assertFalse(self.a.h.versions(pid))
        edit(self.b, F, nozzle_temperature=["254"])
        self.sync(self.b)
        refs = self.b.h.tips[pid]
        self.assertIn(tomb, refs)
        self.assertIn("*", self.b.conflicts[pid]["fields"])
        self.assertFalse(self.b.pending)
        side = "right" if refs[0] == tomb else "left"
        self.b.resolve(pid, refs, {"*": side})
        self.sync(self.b)
        self.assertEqual(self.b.h.latest(pid)["payload"]["nozzle_temperature"], ["254"])

    def test_two_cleaners_and_a_late_writer_keep_both_branches(self):
        pid = self.grow(11)
        head, *_, base = self.a.h.versions(pid)
        self.a.set_limit(10, True, cleanup=True)
        edit(self.b, F, nozzle_temperature=["270"])
        self.b.capture()
        late = self.b.queue[0]["row"]
        self.assertEqual(late["parents"], [base["op"]])
        # Два независимых чтения до очистки. В момент первой замены появляется новая ветка.
        gate = Barrier(2, action=self.b.publish, timeout=8)

        def run(client):
            compact = client.moon.compact_revision

            def concurrent(row, limit):
                gate.wait()
                compact(row, limit)

            with patch.object(client.moon, "compact_revision", concurrent):
                return client.cycle()

        # Вторая копия очистителя пользуется своим хранилищем, без общей SQLite с писателем.
        root = self.home / "observer/A"
        prepare(root, self.vault, self.server.server_port)
        other = self.client("observer/A")
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(run, [self.a, other])), [True, True])
        h = self.history()
        self.assertFalse(h.errors)
        self.assertIn(base["op"], h.cut)
        self.assertEqual(h.rows[late["op"]], late)
        self.assertEqual(h.rows[head["op"]], head)
        self.assertCountEqual(h.tips[pid], [head["op"], late["op"]])
        self.sync(self.b)
        self.assertIn("*", self.b.conflicts[pid]["fields"])
        self.assertEqual(self.server.posts.count(late["op"]), 1)

    def test_cleanup_racing_with_valid_restore_keeps_restored_profile(self):
        self.seed([F])
        self.enable_cleanup()
        pid = self.a.by_key()[F]
        source = self.a.h.latest(pid)
        tomb = self.remove()
        self.b.restore(pid, source["op"], tomb, True)
        restore = self.b.queue[0]["row"]
        post = self.b._post

        def delayed(job):
            self.now += DAYS30
            self.sync(self.a)
            self.assertFalse(self.a.h.versions(pid))
            post(job)

        with patch.object(self.b, "_post", delayed):
            self.sync(self.b)
        h = self.history()
        self.assertFalse(h.errors)
        self.assertEqual(h.latest(pid), restore)
        self.assertEqual(h.versions(pid), [restore])
        self.assertNotIn(pid, self.b.links)
        self.assertFalse(self.b.pending)

    def test_lost_cleanup_reply_survives_restart(self):
        pid = self.grow(12)
        head = self.a.h.latest(pid)
        self.a.set_limit(10, True, cleanup=True)
        self.server.lose_reply = True
        self.assertFalse(self.a.cycle())
        self.assertEqual(len(self.history().cut), 1)
        self.a = self.restart(self.a)
        self.assertEqual(len(self.a.h.cut), 2)
        self.assertEqual(self.a.h.latest(pid), head)
        self.assertEqual(len(self.a.h.versions(pid)), 10)
        self.assertFalse(self.a.queue or self.a.h.errors)

    def test_lost_save_ack_followed_by_pruning_does_not_republish(self):
        self.seed([F])
        self.enable_cleanup()
        pid = self.a.by_key()[F]
        edit(self.b, F, nozzle_temperature=["251"])
        self.server.lose_reply = True
        self.assertFalse(self.b.cycle())
        saved = self.b.queue[0]["row"]
        head = saved
        for temp in range(252, 262):
            data = dict(head["payload"], nozzle_temperature=[str(temp)])
            head = revision(self.vault, pid, "other", self.now, "save", "filament", data, [head])
            self.moon.put(head["op"], head)
        self.sync(self.a)
        self.assertIn(saved["op"], self.a.h.cut)
        posts = self.server.posts.copy()
        self.b = self.restart(self.b)
        self.assertFalse(self.b.queue or self.b.errors)
        self.assertTrue(all(k == "device_" + self.b.device for k in self.server.posts[len(posts) :]))
        self.assertEqual(self.b.h.latest(pid), head)
        self.assertEqual(read(profile_path(self.b.root, F, False))["nozzle_temperature"], ["261"])

    def test_change_to_unlimited_stops_outdated_cleanup(self):
        pid = self.grow(11)
        self.a.set_limit(10, True, cleanup=True)
        compact = self.moon.compact_revision

        def change_limit(row, limit):
            self.b.set_limit(0, True)
            compact(row, limit)

        with patch.object(self.moon, "compact_revision", change_limit):
            self.assertFalse(self.a.cycle())
        self.sync(self.a)
        self.assertEqual(len(self.a.h.versions(pid)), 11)
        self.assertEqual(self.a.h.limit, 0)
        self.assertFalse(self.a.h.cut)

    def test_damaged_marker_blocks_cleanup_and_does_not_confirm_a_base(self):
        pid = self.grow(12)
        self.enable_cleanup()
        base = self.b.links[pid]["base"]
        op = base["op"]
        marker = self.moon.inventory()[op]
        with self.assertRaises(ValueError):
            self.moon.request("POST", op, marker)
        self.moon._exchange("POST", op, dict(marker, depth=4))
        edit(self.b, F, nozzle_temperature=["258"])
        before = self.server.posts.copy()
        self.sync(self.b)
        self.assertIn(pid, self.b.h.errors)
        self.assertIn(F, self.b.errors)
        self.assertEqual(len(self.b.queue), 1)
        self.assertEqual(before, self.server.posts)

    def test_T07_all_limits_in_batches_and_no_rehydration(self):
        pid = self.grow(102)
        self.enable_cleanup(0)
        self.assertEqual(len(self.a.h.versions(pid)), 102)
        for limit in (100, 50, 25, 10):
            self.a.set_limit(limit, True)
            for _ in range(12):
                previous = len(self.a.h.versions(pid))
                self.sync(self.a)
                remaining = len(self.a.h.versions(pid))
                self.assertLessEqual(previous - remaining, 16)
                self.assertEqual(len(view(self.a, 1, {})["versions"][pid]), limit)
                if remaining == limit:
                    break
            self.assertEqual(remaining, limit)
            self.assertEqual(len(self.b.inventory().versions(pid)), limit)
        before = self.moon.inventory()
        self.a.set_limit(0, True)
        self.sync(self.a)
        self.assertEqual(len(self.a.h.versions(pid)), 10)
        self.assertEqual(len(self.a.h.cut), 92)
        after = self.moon.inventory()
        before.pop("limit")
        after.pop("limit")
        self.assertEqual(before, after)

    def test_earlier_limit_confirmation_expires_when_cleanup_mode_changes(self):
        self.seed([F])
        state = view(self.a, 1, {})
        self.b.set_limit(25, True, cleanup=True)
        with self.assertRaisesRegex(ValueError, "изменились"):
            self.submit(state, "limit", limit=10)
        self.assertEqual(self.b.inventory().limit, 25)

    def test_expired_restore_is_refused_even_when_local_clock_moves_back(self):
        self.seed([F])
        self.enable_cleanup()
        pid = self.a.by_key()[F]
        source = self.a.h.latest(pid)["op"]
        tomb = self.remove()
        self.b.restore(pid, source, tomb, True)
        self.now += DAYS30
        self.sync(self.a)
        self.now -= 86400
        before = self.moon.inventory()
        self.sync(self.b)
        self.assertFalse(self.b.queue or self.b.h.visible_versions(pid, self.now))
        self.assertEqual(self.moon.inventory(), before)

    def test_existing_trash_survives_a_limit_reduction_until_expiry(self):
        pid = self.grow(12)
        self.remove()
        self.enable_cleanup(10)
        self.assertEqual(len(self.a.h.versions(pid)), 13)
        self.now += DAYS30
        self.sync(self.a)
        self.assertFalse(self.a.h.versions(pid))

    def test_hidden_source_cannot_be_restored_by_id_or_retried(self):
        pid = self.grow(12)
        head, *_, oldest = self.a.h.versions(pid)
        self.a.restore(pid, oldest["op"], head["op"], True)
        self.b.set_limit(10, True)
        self.a = self.client("A")
        self.sync(self.a)
        self.assertFalse(self.a.queue)
        self.assertEqual(self.a.h.latest(pid), head)
        with self.assertRaisesRegex(ValueError, "версию"):
            self.a.restore(pid, oldest["op"], head["op"], True)

    def test_restore_cannot_leave_outbox_after_expiry(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        source = self.a.h.latest(pid)["op"]
        tomb = self.remove()
        self.a.restore(pid, source, tomb, True)
        self.server.offline = True
        self.assertFalse(self.a.cycle())
        self.now += DAYS30
        self.server.offline = False
        self.a = self.client("A")
        self.sync(self.a)
        self.assertFalse(self.a.queue)
        self.assertEqual(self.a.h.latest(pid)["op"], tomb)
        self.assertFalse(view(self.a, 1, {})["trash"])

    def test_retry_needs_original_source_and_unchanged_head(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        source = self.a.h.latest(pid)["op"]
        tomb = self.remove()
        self.a.restore(pid, source, tomb, True)
        self.a.queue[0].pop("source")  # В старой очереди нет идентификатора исходной версии.
        self.sync(self.a)
        self.assertFalse(self.a.queue)
        self.assertEqual(self.a.h.latest(pid)["op"], tomb)
        self.a.restore(pid, source, tomb, True)
        self.b.restore(pid, source, tomb, True)
        self.sync(self.b)
        self.sync(self.a)
        self.assertFalse(self.a.queue)
        self.assertEqual(self.a.h.latest(pid), self.b.h.latest(pid))
        self.assertEqual(len(self.a.h.rows), 3)

    def test_lost_restore_ack_is_recognized_even_after_expiry(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        source = self.a.h.latest(pid)["op"]
        self.a.restore(pid, source, self.remove(), True)
        op = self.a.queue[0]["row"]["op"]
        self.server.lose_reply = True
        self.assertFalse(self.a.cycle())
        self.now += DAYS30
        self.a = self.client("A")
        self.sync(self.a)
        self.assertFalse(self.a.queue)
        self.assertEqual(self.a.h.latest(pid)["op"], op)
        self.assertEqual(self.server.posts.count(op), 1)

    def test_late_offline_edit_conflicts_with_expired_drop(self):
        pid = self.grow(12)
        self.a.set_limit(10, True)
        tomb = self.remove("drop")
        self.now += DAYS30
        edit(self.b, F, nozzle_temperature=["254"])
        self.sync(self.b)
        state = view(self.b, 1, {})
        self.assertIn(tomb, self.b.h.tips[pid])
        self.assertIn("*", state["conflicts"][pid]["fields"])
        self.assertEqual(len(state["versions"][pid]), 14)
        self.assertIsNone(self.b.h.latest(pid))
        self.assertFalse(self.b.pending)

    def test_unfinished_code_review_is_not_filtered(self):
        pid = self.grow(12)
        self.a.set_limit(10, True)
        edit(self.a, F, filament_start_gcode=["; synthetic"])
        self.sync(self.a)
        self.sync(self.b)
        state = view(self.b, 1, {})
        self.assertEqual(len(state["versions"][pid]), 13)
        review = state["reviews"][pid]
        with self.assertRaises(ValueError):
            self.b.restore(pid, state["versions"][pid][1]["op"], review["op"], True)
        self.b.approve_code(pid, review["token"], True)
        self.sync(self.b)
        self.assertEqual(len(view(self.b, 1, {})["versions"][pid]), 10)
