"""管段合并、原图证据与跨页知识隔离。"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from compound import combine, buried_face, discharge_marks
from mapped_route import split_stems
from project_book import apply_example


def mock(pens):
    boxes = {
        k: [min(x), min(y), max(x), max(y)]
        for k, vs in pens.items()
        for x, y in [zip(*vs)]
    }
    return SimpleNamespace(
        v=pens,
        box=boxes,
        span=1000,
        s=SimpleNamespace(paths={k: dict(fill="none") for k in pens}, words={}),
    )


def rect(x, y, u, v):
    return [(x, y), (x, v), (u, v), (u, y), (x, y)]


class CompoundTest(TestCase):
    def test_symmetric_meter(self):
        m = mock(
            {
                1: rect(0, -3, 4, 3),
                2: rect(4, -8, 20, 8),
                3: rect(20, -3, 24, 3),
                4: [(7, -2), (7, 2), (14, -2), (14, 2)],
            }
        )
        g = [([1], (0, 0), (4, 0)), ([2, 4], (4, 0), (20, 0)), ([3], (20, 0), (24, 0))]
        self.assertEqual(combine(m, g, 0, 1), [([1, 2, 4, 3], (0, 0), (24, 0))])
        g[1][0].remove(4)
        self.assertEqual(len(combine(m, g, 0, 1)), 3)
        g[1][0].append(4)
        m.box[3][3] += 5
        self.assertEqual(len(combine(m, g, 0, 1)), 3)

    def test_reducer_face(self):
        m = mock({1: [(0, -3), (0, 3), (12, 6), (12, -6), (0, -3)]})
        self.assertEqual(buried_face(m, (0, 0), (10, 0), (34, 0), 1), (1, (12, 0)))
        self.assertIsNone(buried_face(m, (0, 0), (4, 0), (34, 0), 1))
        m.v[2] = m.v[1]
        m.box[2] = m.box[1]
        self.assertIsNone(buried_face(m, (0, 0), (10, 0), (34, 0), 1))

    def test_direction(self):
        from math import pi, sin, cos

        ring = [(12 * cos(i * pi / 8), 12 * sin(i * pi / 8)) for i in range(17)]
        m = mock(
            {
                1: ring,
                2: [(-8, 2), (0, 2), (0, 12), (12, 0), (0, -12), (0, -2), (-8, -2)],
            }
        )
        self.assertEqual(list(discharge_marks(m, 1)), [((1, 0, 1, (-12, 0)), [1, 2])])
        m.v[2] = [(0, -12), (0, 12)]
        self.assertFalse(list(discharge_marks(m, 1)))

    def test_stems(self):
        base = dict(id="pen", a=[0, 0], b=[10, 0], flow=False)
        other = dict(base, a=[10, 0], b=[30, 0])
        path = dict(base, flow=True, b=[30, 0])
        old = [base, other]
        with self.assertRaises(ValueError):
            split_stems(old, [path], 0.5)
        remaining, edges = split_stems(old, [path, dict(other, flow=True)], 0.5, True)
        self.assertFalse(remaining)
        self.assertEqual(len(edges), 2)
        for bad in [dict(other, a=[12, 0]), dict(other, a=[8, 0])]:
            with self.assertRaises(ValueError):
                split_stems([base, bad], [path], 0.5, True)
        with self.assertRaises(ValueError):
            split_stems(old, [path, dict(path, a=[30, 0], b=[0, 0])], 0.5, True)

    def test_rule_evidence(self):
        ref = dict(tool="patterns", image="a", target=2, step=1)
        history = [
            dict(
                tool="patterns",
                image="a",
                result=dict(items={5: dict(pens=[5, 8], ports=[-4])}),
            )
        ]
        rule = dict(version=3, state="推断", evidence=[ref])
        book = SimpleNamespace(current=lambda: {"外壳": rule}, conf=dict(target=2))
        op = dict(kind="symbol", basis="外壳", item=5)
        loaded, source = apply_example(book, history, op)
        self.assertEqual(loaded["pens"], [5, 8])
        self.assertNotIn("pens", op)
        self.assertEqual(source["version"], 3)
        for bad in [dict(op, item=8), dict(op, pens=[5]), dict(op, basis="未知")]:
            with self.assertRaises(ValueError):
                apply_example(book, history, bad)
        for field, value in [("target", 3), ("step", 2), ("image", "b")]:
            rule["evidence"] = [dict(ref, **{field: value})]
            with self.assertRaises(ValueError):
                apply_example(book, history, op)
        rule.update(state="撤回", evidence=[ref])
        with self.assertRaises(ValueError):
            apply_example(book, history, op)

    def test_owned_faces(self):
        from line_edits import inline_pens

        v = dict(id="v", form="inline", paths=["a", "b"])
        p = dict(id="p", connection=dict(kind="journey"), approvedOrder=["p", "v", "t"])
        self.assertEqual(inline_pens([p, v]), {"a", "b"})
        self.assertFalse(inline_pens([v]))
        self.assertFalse(inline_pens([p, dict(v, form="overlay")]))

    def test_null_width_band(self):
        from corridor import network
        from ink_view import ink
        from test_ink_route import sample

        s, _ = sample()
        s.paths[7].update(
            strokeWidth=None,
            layer="PROCESS-PIPE",
            fill="black",
            commands="M120 179 L200 179 L200 181 L120 181 Z",
            bbox=[120, 179, 200, 181],
        )
        m = ink(s)
        self.assertIn(7, m.axes)
        self.assertIn(7, {k for k, a, b in network(m).runs})
