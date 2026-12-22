"""从空白状态选笔、归属与无图层管线的拒绝条件。"""

import sys
import math
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from outline_objects import create, vote, caption
from unlayered import direct, primitives, straight, waves
from pipe_network import split
from pressure_taps import fittings


class OutlineTest(unittest.TestCase):
    def setUp(self):
        p = dict(
            id="geo-0001",
            bbox=[0, 0, 20, 20],
            fill="none",
            dash=[],
            strokeWidth=0.4,
            commands="M20 10 "
            + " ".join(
                f"L{10 + 10 * math.cos(i * math.pi / 12)} {10 + 10 * math.sin(i * math.pi / 12)}"
                for i in range(1, 24)
            )
            + " Z",
        )
        self.rows = [
            dict(path=p["id"], field=k, bbox=[2, 2, 18, 8], reads=[t, t, ""])
            for k, t in [("letters", "PI"), ("digits", "1234")]
        ]
        self.s = SimpleNamespace(
            paths={1: p}, raw={"adaptive": {"localText": self.rows}}
        )
        self.op = dict(type="instrument", pens="1", tag="PI-1234")

    def test_own_choice(self):
        g = {"objects": []}
        a = create(self.s, g, self.op, {1}, set())
        self.assertEqual((a["source"], a["tag"], a["ports"]), ("Agent", "PI-1234", []))
        for seen, used, op in [
            (set(), set(), self.op),
            ({1}, {1}, self.op),
            ({1}, set(), dict(self.op, tag="PI-1235")),
            ({1}, set(), dict(self.op, type="pump")),
        ]:
            with self.assertRaises(ValueError):
                create(self.s, g, op, seen, used)
        with self.assertRaises(ValueError):
            create(self.s, {"objects": [a]}, self.op, {1}, set())

    def test_ambiguous(self):
        self.assertFalse(vote(dict(reads=["P", "PI", ""])))
        for name in ("PMP-101", "PMP-102"):
            self.rows.append(
                dict(field="frame", bbox=[0, 21, 20, 24], reads=[name] * 3)
            )
        self.assertFalse(caption(self.s, [0, 0, 20, 20], "pump")[0])

    def test_same_pen_different_segments(self):
        self.s.paths[1].update(commands="M0 10 L20 10 M10 0 L10 20")
        segments = list(straight(primitives(self.s), 0.2))
        self.assertEqual([e["part"] for e in segments], [0, 1])
        self.assertEqual(len(split(segments, 0.2)), 2)
        self.assertIsNone(waves(list(primitives(self.s)), (0, 10), 0.2))

    def test_direction_and_breaks(self):
        e = dict(a=(0, 0), b=(10, 0), sign=1, markers=["head"])
        self.assertEqual(direct([e], e["a"], e["b"]), {0: 1})
        for edges in [
            [dict(e, sign=-1)],
            [dict(e, markers=[])],
            [dict(e, b=(4, 0)), dict(e, a=(7, 0))],
        ]:
            with self.assertRaises(ValueError):
                direct(edges, e["a"], e["b"])

    def test_fitting_requires_two_horizontal_faces(self):
        p = dict(bbox=[0, 0, 4, 4], fill="none", id="geo-1234", subpaths=[{}])
        self.assertEqual(
            len(
                list(fittings([(p, 0, [(0, 4), (4, 0), (0, 0), (4, 4), (0, 4)])], 0.2))
            ),
            1,
        )
        self.assertFalse(
            list(fittings([(p, 0, [(0, 4), (4, 0), (4, 4), (0, 0), (0, 4)])], 0.2))
        )
