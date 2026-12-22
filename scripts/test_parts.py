"""多笔建图和管段接点核验。"""

import unittest
from test_composite import page
from part_graph import Geometry
from pipe_runs import trace, follow
from sheet_regions import tables


class Parts(unittest.TestCase):
    def setUp(self):
        self.s = page(
            [
                "M100 100L200 100",
                "M200 180L200 100",
                "M200 180L100 180",
                "M100 180L100 100",
                "M60 140L100 140",
                "M200 130L250 130",
                "M120 120L150 140",
                "M90 152L260 152",
                "M120 180L120 200",
                "M200 150L212 150",
                "M212 150L290 150",
            ]
        )
        self.op = {
            "type": "tank",
            "pens": "1-4",
            "in": 5,
            "out": 6,
            "parts": {"internal": "7", "support": "9"},
        }

    def build(self, used=(), objects=(), **kw):
        return Geometry(self.s).build(
            dict(self.op, **kw), self.s.paths.keys(), set(used), objects
        )

    def test_parts(self):
        o = self.build()
        self.assertEqual([p["point"] for p in o["ports"]], [[100, 140], [200, 130]])
        self.assertEqual(o["evidence"]["parts"]["support"], [9])
        self.assertEqual(len(o["paths"]), 6)
        self.assertEqual(
            self.build(parts={"nozzle": "10"}, out=11)["ports"][1]["point"], [212, 150]
        )

    def test_rejected(self):
        for kw in [
            dict(pens="1-3"),
            dict(pens="1-4,8"),
            dict(parts={"internal": "8"}),
            dict(parts={"support": "7"}),
            dict(out=8),
            dict(out=5),
            dict(used=[7]),
            dict(tag="T-101"),
            dict(parts={"support": "1"}),
        ]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.build(**kw)

    def test_tag(self):
        self.s.words = {
            1: dict(id=1, text="T", bbox=[146, 202, 154, 212]),
            2: dict(id=2, text="201", bbox=[143, 214, 157, 224]),
        }
        o = self.build()
        self.assertEqual(o["tag"], "T-201")
        with self.assertRaises(ValueError):
            self.build(objects=[o])
        self.s.words[3] = dict(id=3, text="T-202", bbox=[146, 130, 154, 140])
        with self.assertRaises(ValueError):
            self.build(tag="T-201")
        self.assertFalse(self.build()["tag"])

    def test_mixed(self):
        s = page(["M100 200L700 200", "M350 100L350 200", "M450 100L450 500"])
        s.raw["adaptive"]["parts"] = True
        s.paths[1]["strokeWidth"] = 0.6
        runs = trace(s)
        self.assertEqual(
            follow(runs, [350, 120], [620, 200], 1)["points"],
            [(350, 120), (350, 200), (620, 200)],
        )
        with self.assertRaises(ValueError):
            follow(runs, [450, 110], [620, 200], 1)

    def test_table(self):
        s = page(
            [f"M100 {y}L400 {y}" for y in [100, 140, 180, 220]]
            + [f"M{x} 100L{x} 220" for x in [100, 180, 400]]
            + ["M200 110L350 110", "M290 110L290 130"]
        )
        s.raw["adaptive"]["parts"] = True
        self.assertEqual(len(list(tables(s))), 1)
        self.assertTrue(trace(s))
        self.assertFalse(trace(s, list(tables(s))))
