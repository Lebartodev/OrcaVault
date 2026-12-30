"""Приёмка на настоящем loopback HTTP. В роли Host выступает снимок каталогов стенда."""

import json
import multiprocessing
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from client import Client
from files import profile_path, read, scan, write
from history import History, revision
from transport import Moon

from .fixtures import SYSTEM_KEYS, fixture, prepare
from .simulator import initialize, stand

F, M, P, D = "filament/OV ABS", "machine/OV Machine", "process/OV Child", "process/OV Parent"
ALL = [F, M, P]


def loaded(root):
    return {k: v["base_dir"] for k, v in scan(root)[0].items()}


def edit(c, k, **changes):
    path = profile_path(c.root, k, k == D)
    write(path, dict(read(path), **changes))


def parallel(root, vault, port, barrier, now, merge_pid):
    c = Client(root, Moon(root.parent, vault, port), clock=lambda: now)
    c.host(SYSTEM_KEYS, loaded=loaded(root))
    if merge_pid:
        row, conflict = c.inventory().combine(merge_pid)
        if conflict:
            raise RuntimeError("Ожидалось автоматическое слияние")
        c.queue_row(row)
        c.commit()
    else:
        c.capture()
    barrier.wait(15)
    if not c.cycle("save"):
        raise RuntimeError(c.errors)


class Stand(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.now = 1800000000
        self.vault = uuid4().hex
        initialize(self.home, self.vault)
        self.moon, self.server = self.enterContext(stand(self.home, self.vault))
        for name in "AB":
            prepare(self.home / name, self.vault, self.moon.port)
        self.a, self.b = self.client("A"), self.client("B")

    def client(self, name):
        c = Client(self.home / name, self.moon, clock=lambda: self.now)
        c.host(SYSTEM_KEYS, loaded=loaded(c.root))
        return c

    def sync(self, c, **options):
        self.assertTrue(c.cycle(**options), c.errors)

    def restart(self, c):
        c = self.client(c.root.name)
        self.sync(c, closed=True)
        other = self.client(c.root.name)
        self.sync(other)
        return other

    def seed(self, keys=ALL):
        for c in (self.a, self.b):
            c.enroll(keys)
            self.sync(c)
            self.assertFalse(c.errors)
        self.b = self.restart(self.b)
        self.assertFalse(self.b.errors)
        self.assertFalse(self.b.pending)

    def history(self):
        return History(self.moon.inventory(), self.vault)

    def concurrent(self, merge_pid=None):
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        workers = [
            ctx.Process(
                target=parallel, args=(c.root, self.vault, self.moon.port, barrier, self.now, merge_pid)
            )
            for c in (self.a, self.b)
        ]
        for p in workers:
            p.start()
        for p in workers:
            p.join(25)
            if p.is_alive():
                p.terminate()
                p.join()
            self.assertEqual(p.exitcode, 0)
        self.a, self.b = self.client("A"), self.client("B")


class Acceptance(Stand):
    def test_interrupted_save_is_rechecked_without_disconnect_or_duplicate_post(self):
        self.seed([F])
        a = self.a
        edit(a, F, nozzle_temperature=["255"])
        posts = len(self.server.posts)
        a.hit = lambda step: setattr(a, "current", lambda: False) if step == "post_returned" else None
        self.assertFalse(a.cycle("save"))
        self.assertTrue(a.online)
        self.assertEqual((a.s["attempt"], a.s["retry"]), (0, 0))
        self.assertEqual(len(a.queue), 1)
        self.assertFalse(any(e.startswith("Ошибка") for _, e, *_ in a.store.recent()))
        a.current = lambda: True
        self.sync(a)
        self.assertFalse(a.queue)
        self.assertEqual(len(self.server.posts), posts + 1)

    def test_idle_checks_group_until_a_change_or_failure(self):
        self.seed([F])
        a = self.a
        before = a.store.recent()
        for reason in ("timer", "manual", "timer"):
            self.now += 60
            self.sync(a, reason=reason)
        quiet = "Синхронизация без изменений"
        self.assertEqual(a.store.recent(), [(self.now, quiet, "3", 0), *before])

        edit(a, F, nozzle_temperature=["255"])
        self.sync(a, reason="timer")
        self.assertEqual(a.store.recent()[0][1:3], ("Записано · save", F))
        self.sync(a)
        self.server.offline = True
        for _ in range(2):
            self.assertFalse(a.cycle("reconnect"))
        self.server.offline = False
        self.sync(a, reason="reconnect")
        self.sync(a, reason="timer")
        rows = a.store.recent()
        self.assertEqual([r[2] for r in rows if r[1] == quiet], ["1", "1", "3"])
        self.assertEqual(rows[1][1], "Связь восстановлена")
        self.assertEqual([r[2:] for r in rows[2:4]], [("HTTP", 1)] * 2)

    def test_new_remote_profile_interrupts_idle_checks(self):
        self.sync(self.b)
        self.a.enroll([F])
        self.sync(self.a)
        self.sync(self.b, reason="timer")
        self.assertEqual(self.b.store.recent()[0][1], "Обновлён список профилей")

    def test_T02_save_timer_and_no_echo(self):
        self.seed()
        a, b = self.a, self.b
        edit(b, P, layer_height="0.18")
        edit(b, M, printable_height="274")
        edit(b, F, nozzle_temperature=["255"])
        b.offer("new1", "OV Extra")
        b.offer("new1", "OV Extra")
        self.assertEqual(len(b.s["offers"]), 1)
        self.sync(b, reason="save")
        self.now += 59
        self.assertFalse(a.due())
        self.now += 1
        self.assertTrue(a.due())
        self.sync(a, reason="timer")
        self.assertEqual(len(a.pending), 3)
        a = self.restart(a)
        for k in [*ALL, D]:
            self.assertEqual(scan(a.root)[0][k]["payload"], scan(b.root)[0][k]["payload"])
        self.assertEqual(len(self.server.posts), 7)
        self.assertEqual(len(a.links), 4)

    def test_T03_cancel_detach_keep_drop(self):
        self.seed()
        a, b = self.a, self.b
        f, m, p = [a.by_key()[k] for k in ALL]
        with self.assertRaises(ValueError):
            a.decide_remove([f, m], "detach", False)
        self.assertEqual(len(a.links), 4)
        a.decide_remove([f], "detach", True)
        self.sync(a)
        self.sync(b)
        for c in (a, b):
            self.assertIn(F, loaded(c.root))
            self.assertNotIn(f, c.links)
        profile_path(a.root, M, False).unlink()
        self.sync(a)
        self.assertIn(m, a.missing)
        a.decide_remove([m], "keep", True)
        a = self.restart(a)
        self.assertNotIn(m, a.links)
        self.assertIn(m, b.links)
        self.assertNotIn(M, loaded(a.root))
        profile_path(a.root, P, False).unlink()
        self.sync(a)
        a.decide_remove([p], "drop", True)
        self.sync(a)
        b = self.restart(b)
        self.assertNotIn(P, loaded(b.root))
        self.assertIn(M, loaded(b.root))
        self.assertEqual([self.history().latest(i)["event"] for i in [f, m, p]], ["detach", "save", "drop"])

    def test_pending_plan_describes_file_changes_and_verification(self):
        from bridge import view

        def plans(client):
            return {r["key"]: r["plan"] for r in view(client, 1)["rows"] if r["pid"]}

        a, b = self.a, self.b
        keys = [F, M, P]
        a.enroll(keys)
        self.sync(a)
        b.enroll(keys)
        self.sync(b)
        self.assertEqual(plans(b), dict.fromkeys([*keys, D], "planNew"))
        self.sync(b, closed=True)
        self.assertEqual(set(plans(b).values()), {"planVerify"})
        b = self.client("B")
        self.sync(b)
        self.assertEqual(set(plans(b).values()), {None})
        pid = a.by_key()[F]
        a.rename(pid, "OV New", a.h.latest(pid)["op"], True)
        self.sync(a)
        profile_path(a.root, P, False).unlink()
        edit(a, M, printable_height="272")
        self.sync(a)
        a.decide_remove([a.by_key()[P]], "drop", True)
        self.sync(a)
        self.sync(b)
        self.assertEqual(plans(b), {F: "planRename", P: "planRemove", M: "planUpdate", D: None})
        row = next(r for r in view(b, 1)["rows"] if r["key"] == F)
        self.assertEqual(row["destination"], "filament/OV New")

    def test_T04_parent_identity_and_links(self):
        self.seed()
        a, b = self.a, self.b
        pid = a.by_key()[D]
        old = a.links[pid]["base"]["op"]
        with self.assertRaises(ValueError):
            a.decide_remove([pid], "detach", True)
        a.rename(pid, "OV Base", old, True)
        self.sync(a)
        for c in (a, b):
            c = self.restart(c)
            self.assertEqual(c.by_key()["process/OV Base"], pid)
            self.assertNotIn(D, loaded(c.root))
            self.assertEqual(scan(c.root)[0][P]["payload"]["inherits"], "OV Base")
        self.assertEqual(self.history().latest(pid)["parents"], [old])

    def test_T04_first_pull_after_parent_rename(self):
        from bridge import view

        self.a.enroll([P])
        self.sync(self.a)
        pid = self.a.by_key()[D]
        self.a.rename(pid, "OV Base", self.a.h.latest(pid)["op"], True)
        self.sync(self.a)
        self.b.enroll([P])
        b = self.restart(self.b)
        self.assertEqual(b.by_key()["process/OV Base"], pid)
        row = next(r for r in view(b, 1)["rows"] if r["key"] == P)
        self.assertEqual(row["state"], "same")
        self.assertEqual(row["remote"]["inherits"], "OV Base")

    def test_T03_offline_detach_keeps_edits_local(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        edit(self.b, F, nozzle_temperature=["252"])
        self.b.capture()
        self.a.decide_remove([pid], "detach", True)
        self.sync(self.a)
        b = self.restart(self.b)
        self.assertNotIn(pid, b.links)
        self.assertFalse(b.queue)
        self.assertEqual(len(b.h.versions(pid)), 2)
        self.assertEqual(scan(b.root)[0][F]["payload"]["nozzle_temperature"], ["252"])

    def test_T02_accept_offer_once(self):
        self.a.offer("new", "OV ABS")
        self.a.enroll([F])
        self.a.offer("new", "OV ABS")
        self.assertFalse(self.client("A").s["offers"])

    def test_concurrent_detach_and_save_allow_either_choice(self):
        self.seed([F, M])
        a, b = self.a, self.b
        filament, machine = a.by_key()[F], a.by_key()[M]
        a.decide_remove([filament, machine], "detach", True)
        edit(b, F, nozzle_temperature=["252"])
        edit(b, M, printable_height="260")
        self.sync(b)
        self.sync(a)
        self.sync(b)
        for pid, choice in [(filament, "save"), (machine, "detach")]:
            self.assertIn(pid, b.links)
            refs = b.conflicts[pid]["refs"]
            side = "left" if b.h.rows[refs[0]]["event"] == choice else "right"
            b.resolve(pid, refs, {"*": side})
        self.sync(b)
        self.sync(a)
        for client in (a, b):
            self.assertIn(filament, client.links)
            self.assertNotIn(machine, client.links)
            self.assertIn(M, loaded(client.root))
            self.assertEqual(client.h.latest(filament)["payload"]["nozzle_temperature"], ["252"])

    def test_restore_does_not_resubscribe_an_offline_client(self):
        self.seed([F])
        a, b = self.a, self.b
        pid = a.by_key()[F]
        original = a.h.latest(pid)
        edit(b, F, nozzle_temperature=["252"])
        b.capture()
        a.decide_remove([pid], "detach", True)
        self.sync(a)
        a.restore(pid, original["op"], a.h.latest(pid)["op"], True)
        self.sync(a)
        b = self.restart(b)
        self.assertNotIn(pid, b.links)
        self.assertFalse(b.queue)
        self.assertEqual(read(profile_path(b.root, F, False))["nozzle_temperature"], ["252"])
        self.assertEqual(len(b.h.versions(pid)), 3)
        b.enroll([F], {F: "local"})
        self.sync(b)
        self.assertIn(pid, b.links)
        self.assertEqual(b.h.latest(pid)["payload"]["nozzle_temperature"], ["252"])

    def test_rename_lost_reply_and_new_edit(self):
        self.seed([F])
        a = self.a
        pid = a.by_key()[F]
        a.rename(pid, "Renamed", a.h.latest(pid)["op"], True)
        op = a.queue[0]["row"]["op"]
        self.server.lose_reply = True
        self.assertFalse(a.cycle())
        edit(a, F, nozzle_temperature=["259"])
        a = self.restart(a)
        self.assertFalse(a.queue)
        self.assertEqual(self.server.posts.count(op), 1)
        self.assertEqual(a.h.latest(pid)["payload"]["nozzle_temperature"], ["259"])
        self.assertEqual(a.h.latest(pid)["name"], "Renamed")

    def test_T05_offline_restart_lost_response(self):
        self.seed([F])
        a = self.a
        self.server.offline = True
        edit(a, F, nozzle_temperature=["258"])
        for delay in (10, 30, 60):
            self.assertFalse(a.cycle("save"))
            self.assertEqual(a.s["retry"], self.now + delay)
            self.now += delay
            a = self.client("A")
            self.assertTrue(a.due())
        self.assertEqual(len(a.queue), 1)
        op = a.queue[0]["row"]["op"]
        self.server.offline = False
        self.server.lose_reply = True
        self.assertFalse(a.cycle("reconnect"))
        a = self.client("A")
        self.sync(a)
        self.assertFalse(a.queue)
        self.assertEqual(self.server.posts.count(op), 1)
        self.assertEqual(len(self.history().rows), 2)

    def test_T06_parallel_PA_choices(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        edit(self.a, F, nozzle_temperature=["255"], pressure_advance=["0.040"])
        edit(self.b, F, filament_flow_ratio=["0.96"], pressure_advance=["0.045"])
        self.concurrent()
        a = self.a
        self.sync(a)
        conflict = a.conflicts[pid]
        self.assertEqual(set(conflict["fields"]), {"pressure_advance"})
        refs = conflict["refs"]
        self.assertEqual(len(refs), 2)
        side = "left" if a.h.rows[refs[0]]["payload"]["pressure_advance"] == ["0.045"] else "right"
        a.resolve(pid, refs, {"pressure_advance": side})
        self.sync(a)
        for c in (a, self.b):
            c = self.restart(c)
            data = scan(c.root)[0][F]["payload"]
            self.assertEqual(
                (data["nozzle_temperature"], data["filament_flow_ratio"], data["pressure_advance"]),
                (["255"], ["0.96"], ["0.045"]),
            )
        self.assertEqual(len(self.history().versions(pid)), 4)
        self.assertEqual(self.history().latest(pid)["parents"], refs)

    def test_T07_limits_expiry_restore(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        self.a.set_limit(0, True)
        prev = self.history().latest(pid)
        for i in range(101):
            prev = revision(
                self.vault,
                pid,
                self.a.device,
                self.now + i,
                "save",
                "filament",
                dict(prev["payload"], nozzle_temperature=[str(240 + i % 20)]),
                [prev],
            )
            self.moon.put(prev["op"], prev)
        for limit in (0, 100, 50, 25, 10):
            self.a.set_limit(limit, True)
            self.sync(self.a)
            self.assertEqual(len(self.history().versions(pid)), limit or 102)
        a = self.restart(self.a)
        a.decide_remove([pid], "detach", True)
        self.sync(a)
        self.now += 29 * 86400
        self.sync(a)
        self.assertEqual(len(self.history().versions(pid)), 11)
        self.now += 2 * 86400
        self.sync(a)
        self.assertEqual(set(self.moon.inventory()), {"meta", "limit", "gone_" + pid})
        edit(self.b, F, nozzle_temperature=["253"])
        self.sync(self.b)
        self.assertNotIn(pid, self.b.links)
        self.assertFalse(self.history().rows)
        self.assertIn(F, loaded(self.b.root))

    def test_T07_restore_as_new_revision(self):
        self.seed([F])
        a = self.a
        pid = a.by_key()[F]
        version = a.h.latest(pid)
        a.decide_remove([pid], "detach", True)
        self.sync(a)
        a.restore(pid, version["op"], a.h.latest(pid)["op"], True)
        self.sync(a)
        self.assertEqual(a.h.latest(pid)["payload"], version["payload"])
        self.assertEqual(len(a.h.versions(pid)), 3)

    def test_T08_isolation(self):
        a = self.a
        keys = ["process/OV Test " + str(i) for i in range(20)]
        for k in keys:
            write(profile_path(a.root, k, False), fixture("process", k.split("/")[1], layer_height="0.17"))
        a.enroll(keys)
        for k in keys[:2]:
            profile_path(a.root, k, False).write_text("{", encoding="utf-8")
        self.sync(a)
        self.assertEqual(len(a.h.rows), 18)
        self.assertEqual(set(a.errors), set(keys[:2]))
        logs = a.store.recent(100)
        self.assertEqual(sum(r[3] for r in logs), 2)
        self.assertEqual(sum(r[1].startswith("Записано") for r in logs), 18)

    def test_T10_secrets_and_no_backup(self):
        edit(self.a, M, printhost_apikey="sample-only", printhost_password="demo-only")
        self.seed([M])
        payload = json.dumps([self.moon.inventory(), self.a.store.recent(), self.a.s])
        for token in ("127.0.0.1", "sample-only", "demo-only", "print_host", "printhost_"):
            self.assertNotIn(token, payload)
        self.assertFalse(list(self.home.rglob("*.zip")))
        self.assertNotIn("print_host", read(profile_path(self.b.root, M, False)))

    def test_T13_dirty_then_cancel_or_save(self):
        self.seed([F])
        a, b = self.a, self.b
        edit(b, F, nozzle_temperature=["254"])
        self.sync(b)
        a.host(SYSTEM_KEYS, True)
        self.sync(a)
        self.assertFalse(a.pending)
        self.assertIn(F, a.errors)
        a.host(SYSTEM_KEYS, False)
        self.sync(a)
        self.assertTrue(a.pending)
        self.assertEqual(scan(a.root)[0][F]["payload"]["nozzle_temperature"], ["250"])
        a = self.restart(a)
        edit(b, F, nozzle_temperature=["258"])
        self.sync(b)
        a.host(SYSTEM_KEYS, True)
        self.sync(a)
        edit(a, F, filament_flow_ratio=["0.97"])
        a.host(SYSTEM_KEYS, False)
        self.sync(a)
        a = self.restart(a)
        data = scan(a.root)[0][F]["payload"]
        self.assertEqual((data["nozzle_temperature"], data["filament_flow_ratio"]), (["258"], ["0.97"]))

    def test_T15_cycle_missing_and_delete_competing_with_edit(self):
        self.seed()
        a, b = self.a, self.b
        edit(a, D, inherits="OV Child")
        a.host([k for k in SYSTEM_KEYS if not k.startswith("filament/")])
        self.sync(a)
        self.assertTrue({D, P, F} <= a.errors.keys())
        self.assertEqual(len(a.h.rows), 4)
        profile_path(b.root, M, False).unlink()
        self.sync(b)
        pid = b.by_key()[M]
        b.decide_remove([pid], "drop", True)
        self.sync(b)
        edit(a, M, printable_height="273")
        self.sync(a)
        self.assertIn("*", a.conflicts[pid]["fields"])
        self.now += 31 * 86400
        self.sync(a)
        self.assertEqual(len(a.h.tips[pid]), 2)
        self.assertIn(M, loaded(a.root))

    def test_T15_double_automatic_merge(self):
        self.seed([F])
        pid = self.a.by_key()[F]
        edit(self.a, F, nozzle_temperature=["255"])
        edit(self.b, F, filament_flow_ratio=["0.96"])
        self.a.capture()
        self.b.capture()
        self.a.publish()
        self.b.publish()
        h = self.history()
        first, _ = h.combine(pid)
        second, _ = self.history().combine(pid)
        self.assertEqual(first, second)
        self.concurrent(merge_pid=pid)
        self.assertEqual(self.server.posts.count(first["op"]), 1)
        self.assertEqual(len(self.history().tips[pid]), 1)
        for c in (self.a, self.b):
            c = self.restart(c)
            self.assertEqual(scan(c.root)[0][F]["payload"], first["payload"])

    def test_T15_offline_base_pruned_requires_choice(self):
        self.seed([F])
        a, b = self.a, self.b
        pid = a.by_key()[F]
        a.set_limit(10, True)
        edit(b, F, filament_flow_ratio=["0.96"])
        b.capture()
        for temp in range(251, 261):
            edit(a, F, nozzle_temperature=[str(temp)])
            self.sync(a)
        self.assertIn(b.links[pid]["base"]["op"], self.history().cut)
        b = self.restart(b)
        self.assertEqual(set(b.conflicts[pid]["fields"]), {"*"})
        self.assertEqual(len(b.h.versions(pid)), 11)
        self.assertEqual(scan(b.root)[0][F]["payload"]["filament_flow_ratio"], ["0.96"])
        self.assertEqual(scan(a.root)[0][F]["payload"]["nozzle_temperature"], ["260"])

    def test_T13_changed_since_staging(self):
        self.seed([P])
        edit(self.a, P, layer_height="0.19")
        self.sync(self.a)
        self.sync(self.b)
        edit(self.b, P, layer_height="0.17")
        self.b.apply_closed()
        self.assertIn(P, self.b.errors)
        b = self.restart(self.b)
        self.assertIn("layer_height", b.conflicts[b.by_key()[P]]["fields"])
        self.assertEqual(scan(b.root)[0][P]["payload"]["layer_height"], "0.17")

    def test_edit_while_temporary_file_is_verified(self):
        self.seed([P])
        a, b = self.a, self.b
        edit(a, P, layer_height="0.19")
        self.sync(a)
        self.sync(b)
        b.hit = lambda step: edit(b, P, layer_height="0.17") if step == "file_verified" else None
        b.apply_closed()
        self.assertEqual(read(profile_path(b.root, P, False))["layer_height"], "0.17")
        self.assertIn(P, b.errors)
        b = self.restart(b)
        self.assertIn("layer_height", b.conflicts[b.by_key()[P]]["fields"])

    def test_parent_rename_waits_for_child_approval(self):
        self.seed([P])
        a, b = self.a, self.b
        parent, child = a.by_key()[D], a.by_key()[P]
        a.rename(parent, "New Parent", a.h.latest(parent)["op"], True)
        edit(a, P, before_layer_change="; synthetic")
        self.sync(a)
        self.sync(b, closed=True)
        self.assertIn(child, b.reviews)
        self.assertIn(D, loaded(b.root))
        self.sync(b)
        b.approve_code(child, b.reviews[child]["token"], True)
        b = self.restart(b)
        self.assertNotIn(D, loaded(b.root))
        self.assertEqual(read(profile_path(b.root, P, False))["inherits"], "New Parent")

    def test_interrupted_delete_revalidates_restore(self):
        self.seed([F])
        a, b = self.a, self.b
        pid = a.by_key()[F]
        source = a.h.latest(pid)["op"]
        profile_path(a.root, F, False).unlink()
        self.sync(a)
        a.decide_remove([pid], "drop", True)
        self.sync(a)

        def stop(step):
            if step == "written_commit":
                raise RuntimeError("interruption")

        b.hit = stop
        with self.assertRaises(RuntimeError):
            b.cycle(closed=True)
        self.assertIn(F, loaded(b.root))
        a.restore(pid, source, a.h.latest(pid)["op"], True)
        self.sync(a)
        b = self.restart(b)
        self.assertIn(F, loaded(b.root))
        self.assertIn(pid, b.links)

    def test_interrupted_parent_rename_resumes_before_child_write(self):
        self.seed([P])
        a, b = self.a, self.b
        pid = a.by_key()[D]
        a.rename(pid, "Renamed", a.h.latest(pid)["op"], True)
        self.sync(a)

        def stop(step):
            if step == "written_commit":
                raise RuntimeError("interruption")

        b.hit = stop
        with self.assertRaises(RuntimeError):
            b.cycle(closed=True)
        self.assertIn(D, loaded(b.root))
        b = self.restart(b)
        self.assertFalse(b.errors)
        self.assertEqual(read(profile_path(b.root, P, False))["inherits"], "Renamed")
        self.assertNotIn(D, loaded(b.root))

    def test_interrupted_drop_protects_changed_local_connection(self):
        self.seed([M])
        a, b = self.a, self.b
        pid = a.by_key()[M]
        profile_path(a.root, M, False).unlink()
        self.sync(a)
        a.decide_remove([pid], "drop", True)
        self.sync(a)

        def stop(step):
            if step == "written_commit":
                raise RuntimeError("interruption")

        b.hit = stop
        with self.assertRaises(RuntimeError):
            b.cycle(closed=True)
        edit(b, M, print_host="new-local.invalid")
        for _ in range(2):
            b = self.client("B")
            self.sync(b, closed=True)
            self.assertIn(M, loaded(b.root))
            self.assertIn(M, b.errors)
        self.assertEqual(read(profile_path(b.root, M, False))["print_host"], "new-local.invalid")

    def test_rename_recovery_keeps_original_if_local_connection_differs(self):
        self.seed([M])
        a, b = self.a, self.b
        pid = a.by_key()[M]
        edit(b, M, print_host="original.invalid")
        a.rename(pid, "Other", a.h.latest(pid)["op"], True)
        self.sync(a)
        self.sync(b)
        dest = profile_path(b.root, "machine/Other", False)
        write(dest, dict(b.pending[pid]["data"], print_host="other.invalid"))
        b = self.client("B")
        self.sync(b, closed=True)
        self.assertTrue(profile_path(b.root, M, False).exists())
        self.assertEqual(read(dest)["print_host"], "other.invalid")
        self.assertIn(M, b.errors)

    def test_interrupted_rename_then_new_revision(self):
        self.seed([F])
        a, b = self.a, self.b
        pid = a.by_key()[F]
        a.rename(pid, "Renamed", a.h.latest(pid)["op"], True)
        a = self.restart(a)

        def stop(step):
            if step == "written_commit":
                raise RuntimeError("interruption")

        b.hit = stop
        with self.assertRaises(RuntimeError):
            b.cycle(closed=True)
        dest = "filament/Renamed"
        edit(a, dest, nozzle_temperature=["261"])
        self.sync(a)
        b = self.restart(self.restart(b))
        self.assertNotIn(F, loaded(b.root))
        self.assertEqual(read(profile_path(b.root, dest, False))["nozzle_temperature"], ["261"])
        self.assertFalse(b.pending or b.errors)


class Routing(Stand):
    def test_T09_switch_before_reply_and_resume(self):
        from scheduler import Scheduler

        other = uuid4().hex
        initialize(self.home, other)
        second, mock = self.enterContext(stand(self.home, other))
        router = Scheduler(self.a.root, {"one": self.moon, "two": second}, clock=lambda: self.now)
        router.select("one", "OV Machine")
        c = router.active
        c.host(SYSTEM_KEYS)
        c.enroll([F])
        self.sync(c)
        edit(c, F, nozzle_temperature=["256"])
        c.hit = lambda step: router.select("two", "OV Alt") if step == "post_returned" else None
        self.assertFalse(c.cycle())
        self.assertEqual(len(c.queue), 1)
        self.assertFalse(c.current())
        nxt = router.active
        nxt.host(SYSTEM_KEYS)
        nxt.enroll([P])
        self.sync(nxt)
        self.assertEqual(set(nxt.by_key()), {P, D})
        self.assertEqual(len(nxt.h.rows), 2)
        self.assertNotIn(F, str(nxt.store.recent()))
        self.assertFalse(c.cycle())
        router.select("one", "OV Machine")
        self.sync(router.active)
        self.assertFalse(router.active.queue)
        self.assertEqual(len(self.server.posts), 2)
        self.assertEqual(len(mock.posts), 2)
        self.assertEqual(set(router.active.by_key()), {F})

    def test_T02_hidden_save_and_reconnect(self):
        from scheduler import Scheduler

        self.seed([F])
        router = Scheduler(self.b.root, {"one": self.moon}, clock=lambda: self.now)
        router.select("one", "OV Link")
        self.server.offline = True
        edit(self.b, F, nozzle_temperature=["256"])
        router.event("1", "PresetSaved", "OV ABS", "overwrite")
        self.assertEqual(len(router.active.queue), 1)
        self.server.offline = False
        router = Scheduler(self.b.root, {"one": self.moon}, clock=lambda: self.now)
        self.now += 10
        router.tick()
        self.assertEqual(len(self.history().rows), 2)
        self.assertFalse(router.active.queue)
        router.event("2", "PresetSelected", "OV Alt", "printer")
        self.assertIsNone(router.active)
        router.event("3", "PresetSelected", "OV Link", "printer")
        self.assertTrue(router.active.online)
        self.assertEqual(set(router.active.by_key()), {F})


if __name__ == "__main__":
    unittest.main()
