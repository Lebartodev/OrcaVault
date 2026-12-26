"""Лимит просмотра на Moonraker без блокировки между клиентами."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from client import Client
from files import profile_path, read
from history import DAYS30, revision
from presenter import ConnectedMoon, apply_request, view
from presets import SYSTEM
from transport import RemoteMoon

from .fixtures import fixture, prepare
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
        c.host(SYSTEM, loaded=loaded(root))
        return c

    def submit(self, state, action, **args):
        req = dict(action=action, stamp=state["stamp"], generation=1, confirmed=True, **args)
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
        self.assertEqual(self.a.errors["process/Child"], "Проверьте родителя и папку base")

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
