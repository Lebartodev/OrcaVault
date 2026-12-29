"""Рабочие копии отдельных окон с общей папкой Orca и настоящим loopback HTTP."""

import multiprocessing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from files import profile_path, read, write
from package import bundle
from store import Store
from working_copy import window_payload

from .test_engine import P
from .test_package import PackageCase, Pages, presets


def save_in_process(data, pipe):
    """Второй процесс Pages с собственными объектами Host и общей папкой профилей."""
    app = Pages(data, compile(bundle(), "orcavault.py", "exec"))
    try:
        original = app.bundle.prints.find_preset("OV Child")
        payload = dict(read(Path(original.file)), layer_height="0.22")
        pipe.send(app.call("status")["online"])
        if not pipe.poll(10) or not pipe.recv():
            return
        original.config_keys, original.config_value = payload.keys, payload.get
        write(Path(original.file), payload)
        app.page.on_lifecycle_event(app.saved, SimpleNamespace(name="OV Child", msg="overwrite"))
        pipe.send(app.call("status")["conflicts"])
    finally:
        app.close(False)
        pipe.close()


class WindowCopies(PackageCase):
    def reopen_blocked_child(self, **edits):
        # Имитация состояния после сохранения в 0.1.0 и закрытия Orca.
        data = self.home / "A"
        path = profile_path(data, P, False)
        base = read(path)
        write(path, dict(base, sparse_infill_density="15%"))
        self.enroll("A").close(False)
        store = Store(data / ".orcavault", self.vault)
        link = next(v for v in store.data["links"].values() if v["key"] == P)
        link["other_window"] = True
        store.commit(lambda _: None)
        write(path, dict(base, **edits))

        def loaded(*args):
            group = presets(*args)
            if args[1] == "process":
                for name in ("OV Parent", "OV Child"):
                    preset = group.find_preset(name)
                    memory = dict(read(Path(preset.file)), sparse_infill_density="15%")
                    preset.config_keys, preset.config_value = memory.keys, memory.get
            return group

        posted = len(self.server.posts)
        with patch(presets.__module__ + ".presets", loaded):
            window = self.open("A")
        status = window.call("manual")
        self.assertTrue(all(op.startswith("device_") for op in self.server.posts[posted:]))
        return status

    def test_normalization_recovers_blocked_copy_without_post(self):
        result = self.reopen_blocked_child()
        self.assertFalse(result["errors"] or result["queued"] or result["conflicts"])
        self.assertTrue(result["pending"])

    def test_normalization_cannot_clear_a_real_local_edit(self):
        result = self.reopen_blocked_child(layer_height="0.31")
        self.assertIn(P, result["errors"])
        self.assertFalse(result["pending"] or result["queued"])

    def test_unchanged_inherited_value_omitted_by_orca(self):
        path = profile_path(self.home / "A", P, False)
        base = dict(read(path), sparse_infill_density="15%")
        write(path, base)
        a = self.enroll("A")
        parent = a.bundle.prints.find_preset("OV Parent")
        parent.config_value = {"sparse_infill_density": "15%"}.get
        for height in ("0.18", "0.22"):
            memory = dict(base, layer_height=height)
            disk = memory.copy()
            del disk["sparse_infill_density"]
            self.save_child(a, memory, disk=disk)
            result = a.call("manual")
            self.assertFalse(result["errors"] or result["conflicts"] or result["queued"])
            self.assertEqual(next(r["remote"] for r in result["rows"] if r["key"] == P), disk)

    def test_missing_field_needs_matching_parent_memory_and_disk_identity(self):
        base = dict(read(profile_path(self.home / "A", P, False)), sparse_infill_density="15%")
        current = dict(base, layer_height="0.18")
        disk = current.copy()
        del disk["sparse_infill_density"]
        parent = SimpleNamespace(config_value={"sparse_infill_density": "15%"}.get)
        unknown = SimpleNamespace(config_value=lambda _: None)
        for written, source in ((disk, None), (disk, unknown), (current, parent),
                                (dict(disk, inherits="Unrelated"), parent)):
            self.assertEqual(window_payload("process", base, base, current, written, source), current)

    def save_child(self, window, payload, *, disk=None):
        preset = window.bundle.prints.find_preset("OV Child")
        preset.config_value, preset.config_keys = payload.get, payload.keys
        write(Path(preset.file), disk or payload)
        window.page.on_lifecycle_event(window.saved, SimpleNamespace(name="OV Child", msg="overwrite"))

    def test_two_processes_same_account_preserve_both_saves(self):
        a = self.enroll("A")
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe()
        peer = ctx.Process(target=save_in_process, args=(self.home / "A", child))
        peer.start()
        child.close()
        with parent:
            self.assertTrue(parent.poll(10) and parent.recv())
            base = read(profile_path(self.home / "A", P, False))
            self.save_child(a, dict(base, layer_height="0.18"))
            self.assertTrue(a.call("status")["online"])
            parent.send(True)
            self.assertTrue(parent.poll(10))
            conflicts = parent.recv()
        peer.join(10)
        self.assertEqual(peer.exitcode, 0)
        review = next(iter(conflicts.values()))
        self.assertEqual(review["theirs"]["layer_height"], "0.18")
        self.assertEqual(review["ours"]["layer_height"], "0.22")
        self.assertEqual(review["before"]["layer_height"], "0.16")

    def test_use_saved_preset_not_new_unsaved_edit(self):
        a = self.enroll("A")
        group = a.bundle.prints
        preset = group.find_preset("OV Child")
        saved = dict(read(Path(preset.file)), layer_height="0.21")
        group.selected_preset = lambda: SimpleNamespace(
            name=preset.name, file=preset.file, config_value=saved.get, config_keys=saved.keys
        )
        self.save_child(a, dict(saved, layer_height="0.25"), disk=saved)
        state = a.call("status")
        self.assertEqual(next(r["remote"] for r in state["rows"] if r["key"] == P), saved)

    def test_file_already_ahead_at_startup_cannot_become_this_windows_base(self):
        a = self.enroll("A")
        base = read(profile_path(self.home / "A", P, False))
        stale = presets(self.home / "A", "process")
        updated = dict(base, layer_height="0.18")
        self.save_child(a, updated)
        a.call("status")
        original_presets = presets

        def loaded_before_save(data, kind, account):
            return stale if kind == "process" else original_presets(data, kind, account)

        with patch(presets.__module__ + ".presets", loaded_before_save):
            b = self.open("A")
        b.call("status")
        posts = list(self.server.posts)
        self.save_child(b, dict(base, layer_height="0.22"))
        result = b.call("manual")
        self.assertEqual(self.server.posts, posts)
        self.assertTrue(result["conflicts"] or P in result["errors"])

    def test_unverifiable_array_is_not_replaced_by_another_windows_values(self):
        a = self.enroll("A")
        base = read(profile_path(self.home / "A", P, False))
        other = dict(base, compatible_printers=["OV Other"])
        self.save_child(a, dict(base, compatible_printers='"OV Machine";"OV Extra"'), disk=other)
        state = a.call("manual")
        self.assertIn(P, state["errors"])
        self.assertEqual(next(r["remote"] for r in state["rows"] if r["key"] == P), base)
        self.save_child(a, dict(base, compatible_printers=["OV Machine"]))
        state = a.call("manual")
        self.assertNotIn(P, state["errors"])
        self.assertEqual(
            next(r["remote"]["compatible_printers"] for r in state["rows"] if r["key"] == P), ["OV Machine"]
        )

    def test_same_directory_windows_review_stale_save_before_post(self):
        a = self.enroll("A")
        b = self.open("A")
        self.assertNotIn("disabled", b.call("hello"))
        self.assertTrue(b.call("status")["online"])
        path = profile_path(self.home / "A", P, False)
        base = read(path)
        self.save_child(a, dict(base, layer_height="0.18", wall_loops="4"))
        first = a.call("status")
        pid = next(r["pid"] for r in first["rows"] if r["key"] == P)
        posts = list(self.server.posts)
        self.save_child(b, dict(base, layer_height="0.21", sparse_infill_density="20%"))
        second = b.call("status")
        self.assertEqual(self.server.posts, posts)
        conflict = second["conflicts"][pid]
        self.assertEqual(conflict["before"], base)
        self.assertEqual(conflict["ours"]["layer_height"], "0.21")
        self.assertEqual(conflict["theirs"]["layer_height"], "0.18")
        self.assertEqual(conflict["result"]["wall_loops"], "4")
        self.assertEqual(conflict["result"]["sparse_infill_density"], "20%")
        self.assertEqual(set(conflict["fields"]), {"layer_height"})
        self.assertTrue(conflict["mine"])
        self.assertFalse(a.call("status")["conflicts"][pid]["mine"])
        final = b.call("resolve", pid=pid, refs=conflict["refs"], choices={"layer_height": "left"})
        self.assertFalse(final.get("error"), final.get("error"))
        self.assertFalse(final["conflicts"] or final["queued"])
        remote = next(r["remote"] for r in final["rows"] if r["key"] == P)
        self.assertEqual(
            remote, dict(base, layer_height="0.21", wall_loops="4", sparse_infill_density="20%")
        )
        self.assertNotIn("wall_loops", read(path))
        a.close()
        b.call("manual")
        b.close()
        self.assertEqual(read(path), remote)

    def test_capture_before_other_window_overwrites_file_and_before_worker_runs(self):
        a = self.enroll("A")
        path = profile_path(self.home / "A", P, False)
        base = read(path)
        with a.page.worker.gate:
            self.save_child(a, dict(base, layer_height="0.19"))
            write(path, dict(base, layer_height="0.23"))
        state = a.call("status")
        versions = [v for rows in state["versions"].values() for v in rows if v["name"] == "OV Child"]
        self.assertIn("0.19", [r["payload"]["layer_height"] for r in versions])
        self.assertEqual(read(path)["layer_height"], "0.23")

    def test_capture_uses_window_values_if_file_already_changed(self):
        a = self.enroll("A")
        path = profile_path(self.home / "A", P, False)
        base = read(path)
        overwritten = dict(base, layer_height="0.24", wall_loops="8")
        self.save_child(a, dict(base, layer_height="0.20"), disk=overwritten)
        state = a.call("status")
        remote = next(r["remote"] for r in state["rows"] if r["key"] == P)
        self.assertEqual(remote, dict(base, layer_height="0.20"))
        self.assertEqual(read(path), overwritten)
        again = a.call("manual")
        self.assertEqual(next(r["remote"] for r in again["rows"] if r["key"] == P), remote)
        self.assertIn(P, again["errors"])
        self.save_child(a, remote)
        verified = a.call("manual")
        self.assertNotIn(P, verified["errors"])
        self.assertEqual(read(path), remote)

    def test_interleaved_offline_saves_survive_both_windows_closing(self):
        a = self.enroll("A")
        b = self.open("A")
        self.assertTrue(b.call("status")["online"])
        path = profile_path(self.home / "A", P, False)
        base = read(path)
        self.server.offline = True
        with a.page.worker.gate, b.page.worker.gate:
            self.save_child(a, dict(base, layer_height="0.18"))
            self.save_child(b, dict(base, wall_loops="6"))
        a.close(False)
        b.close(False)
        self.server.offline = False
        c = self.open("A")
        state = c.call("manual")
        pid = next(r["pid"] for r in state["rows"] if r["key"] == P)
        review = state["conflicts"][pid]
        self.assertFalse(review["fields"])
        self.assertEqual(review["result"], dict(base, layer_height="0.18", wall_loops="6"))
        self.assertFalse(review["mine"])
        confirmed = c.call("resolve", pid=pid, refs=review["refs"], choices={})
        self.assertFalse(confirmed["queued"])
        c.close()
        self.assertEqual(read(path), review["result"])

    def test_review_cannot_overwrite_a_third_edit(self):
        a = self.enroll("A")
        b = self.open("A")
        self.assertTrue(b.call("status")["online"])
        path = profile_path(self.home / "A", P, False)
        base = read(path)
        self.save_child(a, dict(base, layer_height="0.18"))
        a.call("status")
        self.save_child(b, dict(base, layer_height="0.17"))
        state = b.call("status")
        pid, review = next(iter(state["conflicts"].items()))
        self.save_child(a, dict(base, layer_height="0.22"))
        a.call("status")
        before = list(self.server.posts)
        stale = b.call("resolve", pid=pid, refs=review["refs"], choices={"layer_height": "left"})
        self.assertIn("error", stale)
        self.assertEqual(self.server.posts, before)
        self.assertEqual(read(path)["layer_height"], "0.22")

    def test_return_to_original_values_still_changes_the_revision(self):
        a = self.enroll("A")
        b = self.open("A")
        self.assertTrue(b.call("status")["online"])
        base = read(profile_path(self.home / "A", P, False))
        for value in ("0.18", "0.16"):
            self.save_child(a, dict(base, layer_height=value))
            self.assertTrue(a.call("status")["online"])
        before = list(self.server.posts)
        self.save_child(b, dict(base, layer_height="0.22"))
        conflict = b.call("status")["conflicts"]
        self.assertTrue(conflict)
        self.assertEqual(self.server.posts, before)

    def test_saves_exclude_local_fields_and_preserve_vector_types(self):
        a = self.enroll("A")
        for group, title, edits, key, value in (
            (
                a.bundle.printers,
                "OV Machine",
                dict(z_offset="0.07", printhost_apikey="sample-secret"),
                "z_offset",
                "0.07",
            ),
            (a.bundle.filaments, "OV ABS", dict(nozzle_temperature=["255"]), "nozzle_temperature", "255"),
        ):
            preset = group.find_preset(title)
            path = Path(preset.file)
            disk = dict(read(path), **edits)
            memory = {**disk, key: value}
            preset.config_value, preset.config_keys = memory.get, memory.keys
            write(path, disk)
            a.page.on_lifecycle_event(a.saved, SimpleNamespace(name=title, msg="overwrite"))
            state = a.call("status")
            remote = next(r["remote"] for r in state["rows"] if r["key"].endswith("/" + title))
            self.assertEqual(remote[key], disk[key])
            self.assertNotIn("sample-secret", str(state))
            self.assertNotIn(
                b"sample-secret", (self.home / "A/.orcavault" / (self.vault + ".sqlite")).read_bytes()
            )
