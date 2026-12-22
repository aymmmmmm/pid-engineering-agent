"""部件归属、设备表和非工艺线的对照测试。"""

import unittest
from test_composite import page
from part_graph import Geometry
from ownership import feedback, proposal, assemble
from sheet_regions import annotations


def fixture(paths, words):
    s = page(paths)
    s.raw["adaptive"]["ownership"] = True
    s.words = {
        i: dict(id=f"word-{i}", text=t, bbox=box) for i, (t, box) in enumerate(words, 1)
    }
    return s


class Ownership(unittest.TestCase):
    def test_type(self):
        s = fixture(
            [
                "M100 100L200 100L200 220L100 220Z",
                "M60 150L100 150",
                "M150 220L150 270",
            ],
            [
                ("A101", [135, 130, 165, 140]),
                ("A101", [400, 400, 430, 410]),
                ("AERATOR", [400, 413, 451, 423]),
            ],
        )
        g = Geometry(s)
        op = {"pens": "1", "in": 2, "out": 3, "type": "tank"}
        with self.assertRaisesRegex(ValueError, "aerator"):
            g.build(op, {1, 2, 3}, set(), [])
        op.update(type="aerator")
        obj = g.build(op, {1, 2, 3}, set(), [])
        self.assertEqual((obj["kind"], obj["tag"]), ("aerator", "A101"))
        self.assertEqual(obj["evidence"]["scheduleWords"], ["word-2", "word-3"])
        with self.assertRaises(ValueError):
            g.build(op, {1, 2, 3}, set(), [obj])

    def test_open(self):
        g = Geometry(
            fixture(
                [
                    "M10 10L90 10",
                    "M90 10L90 90",
                    "M90 90L10 90",
                    "M10 90L10 10",
                    "M20 20L25 20L25 25L20 25Z",
                ],
                [],
            )
        )
        info = feedback(g, {"pens": "1,2,3,5"}, set(), set(g.edges))
        self.assertEqual(info["closed"], [5])
        self.assertEqual([q[2] for q in info["loose"]], [[4], [4]])

    def test_ambiguous_frame(self):
        g = Geometry(
            fixture(
                ["M50 50L100 50L100 90L50 90Z", "M30 70L50 70", "M100 70L120 70"], []
            )
        )
        with self.assertRaisesRegex(ValueError, "独立类别"):
            g.build(
                {"type": "valve", "pens": "1", "in": 2, "out": 3}, {1, 2, 3}, set(), []
            )

    def test_lines(self):
        s = fixture([], [("P&ID", [100, 89, 135, 99]), ("12'", [291, 294, 305, 303])])
        runs = [
            dict(tips=t, turns=False, branches=[])
            for t in [
                [(100, 100), (205, 100)],
                [(100, 150), (205, 150)],
                [(300, 245), (300, 355)],
            ]
        ]
        self.assertEqual(annotations(s, runs), {0: "标题下划线", 2: "竖向尺寸"})

    def test_component_choice(self):
        s = fixture(
            ["M80 100L100 100L100 105L104 105L104 110L100 110L100 127L80 127Z"], []
        )
        g = Geometry(s)
        row = dict(
            tag="P-02",
            words=["word-5"],
            parts=dict(shell=[1, 2], stage=[3]),
            ports=[],
            drive=[8, 9],
            axis="vertical",
            box=[80, 100, 104, 127],
            connections=[3, 5],
        )
        g.plans = {1: row}
        op = proposal(row)
        result = feedback(g, dict(op, pens="1,2,3,8,9"), set(), set(range(10)))[
            "groups"
        ][0]
        self.assertEqual(result["removeFromShell"], [3, 8, 9])
        for kw in [dict(tag="P-01"), dict(pens="1,2,8"), dict(parts={}), dict(out=9)]:
            with self.assertRaises(ValueError):
                assemble(g, row, dict(op, **kw), set(range(10)), set(), [])
        with self.assertRaises(ValueError):
            assemble(g, row, op, set(range(10)), {8}, [])
