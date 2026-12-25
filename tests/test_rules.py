import unittest
from rules import merge, order, frontier, common_base


class ThreeWay(unittest.TestCase):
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
        self.assertEqual(merge(base, a, b, {k: "left" for k in disputes}), (a, {}))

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
        ordered, errors = order({"a": ["b"], "b": ["a"], "c": ["a"], "d": ["missing"], "ok": []},
                                ["c", "d", "ok"])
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
