import unittest
from uuid import uuid4

from history import History, revision
from rules import common_base, frontier, merge, order

from .fixtures import SYSTEM, fixture


class ThreeWay(unittest.TestCase):
    def test_parent_classification_depends_on_loaded_presets(self):
        from client import dependencies

        payload = fixture("filament", "Child", inherits=SYSTEM["filament"])
        entries = {"filament/Child": {"payload": payload}}
        parent = "filament/" + SYSTEM["filament"]
        self.assertEqual(dependencies(entries, []), {"filament/Child": [parent]})
        self.assertEqual(dependencies(entries, [parent]), {"filament/Child": []})
        row = revision(uuid4().hex, uuid4().hex, "device", 1, "save", "filament", payload, dep=uuid4().hex)
        self.assertIsNone(row["orca"])

    def test_parent_name_and_id_are_one_choice(self):
        vault, pid = uuid4().hex, uuid4().hex
        rows = {}

        def save(profile, name, parents=(), parent=None):
            payload = fixture("process", name)
            if parent:
                payload["inherits"] = parent["name"]
            row = revision(
                vault,
                profile,
                "other",
                1,
                "save",
                "process",
                payload,
                parents,
                dep=parent and parent["pid"],
                folder=not parent,
            )
            rows[row["op"]] = row
            return row

        original, x, y = [save(uuid4().hex, name) for name in ("Original", "X", "Y")]
        base = save(pid, "Child", parent=original)
        save(pid, "Child", [base], x)
        save(pid, "Child", [base], y)
        history = History(rows, vault)
        _, conflict = history.combine(pid)
        self.assertEqual(list(conflict["fields"]), ["inherits"])
        for side, ref in zip(("left", "right"), history.tips[pid], strict=True):
            merged, conflict = history.combine(pid, {"inherits": side})
            self.assertIsNone(conflict)
            self.assertEqual(merged["dep"], rows[ref]["dep"])
            self.assertEqual(history.effective(merged)["inherits"], rows[ref]["payload"]["inherits"])

    def test_independent_and_conflicting(self):
        base = dict(temp=["250"], flow="0.98", pa="0.035")
        a = dict(base, temp=["255"], pa="0.040")
        b = dict(base, flow="0.96", pa="0.045")
        result, disputes = merge(base, a, b)
        self.assertEqual(result, dict(temp=["255"], flow="0.96"))
        self.assertEqual(list(disputes), ["pa"])
        self.assertEqual(merge(base, a, b, {"pa": "right"}), (dict(result, pa="0.045"), {}))
        self.assertEqual(merge(base, b, a, {"pa": "left"}), (dict(result, pa="0.045"), {}))

    def test_missing_empty_null_array_and_text(self):
        base = dict(arr=["a", "b"], code="G1\nG2", opt="", removed=1)
        a = dict(arr=["z", "b"], code="G0\nG2", new=None)
        b = dict(base, arr=["a", "c"], code="G1\nG3", opt=None)
        result, disputes = merge(base, a, b)
        self.assertEqual(result, {"new": None})
        self.assertEqual(set(disputes), {"opt", "arr", "code"})
        self.assertFalse(disputes["opt"]["left"]["present"])
        self.assertEqual(merge(base, a, b, dict.fromkeys(disputes, "left")), (a, {}))

    def test_without_base_and_identical(self):
        self.assertTrue(merge(None, {"a": 1}, {"b": 2})[1])
        self.assertEqual(merge(None, {}, {}), ({}, {}))
        self.assertEqual(merge({}, {"a": 1}, {"a": 1}), ({"a": 1}, {}))


class Graph(unittest.TestCase):
    def test_parent_once_and_first(self):
        ordered, errors = order({"a": ["b"], "b": ["c"], "c": [], "d": ["b"]}, ["a", "d"])
        self.assertEqual(ordered, ["c", "b", "a", "d"])
        self.assertFalse(errors)

    def test_cycle_missing_and_unrelated(self):
        ordered, errors = order(
            {"a": ["b"], "b": ["a"], "c": ["a"], "d": ["missing"], "ok": []}, ["c", "d", "ok"]
        )
        self.assertEqual(ordered, ["ok"])
        self.assertTrue(all(k in errors for k in ["a", "b", "c", "d"]))

    def test_revision_branches_and_merge(self):
        graph = {"x": [], "y": ["x"], "z": ["x"], "w": ["y"]}
        self.assertEqual(frontier(graph), ["w", "z"])
        self.assertEqual(common_base(graph, "w", "z"), "x")
        graph["m"] = ["w", "z"]
        self.assertEqual(frontier(graph), ["m"])
        graph["n"] = ["z", "w"]
        self.assertIsNone(common_base(graph, "m", "n"))
