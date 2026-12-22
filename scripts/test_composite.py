"""多笔组合、位号归属及无图层接点的反例。"""

from pathlib import Path
from types import SimpleNamespace
import sys, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from runtime import vertices
from composite import automatic, arc_instrument
from outline_objects import create
from pipe_runs import follow, trace


def page(paths, labels=None):
    pens = {}
    for i, d in enumerate(paths, 1):
        pts = [p for v in vertices(dict(commands=d)) for p in v]
        xs, ys = zip(*pts)
        pens[i] = dict(
            id=f"geo-{i:04d}",
            commands=d,
            bbox=[min(xs), min(ys), max(xs), max(ys)],
            dash=[],
            fill="none",
            strokeWidth=0.3,
        )
    return SimpleNamespace(
        paths=pens,
        words={},
        box=[0, 0, 1000, 900],
        raw={
            "adaptive": {
                "composite": True,
                "assemblies": True,
                "labelRuns": labels or [],
            }
        },
    )


def pump():
    return page(
        [
            "M70 60 L130 60 L130 120 L70 120",
            "M90 120 L90 210 M110 120 L110 210",
            "M80 210 L120 210 L120 230 L80 230 Z",
            "M80 230 L120 230 L120 250 L80 250 Z",
            "M130 80 L150 80 L150 100 L130 100 Z",
            "M150 75 L155 75 L155 105 L150 105 Z",
            "M155 90 L235 90",
        ],
        [dict(bbox=[80, 70, 120, 80], reads=["XP-079"] * 3)],
    )


def trial(s, pens="2,3,6,5,1,4", used=(), tag=""):
    return create(
        s,
        dict(objects=[]),
        dict(type="pump", pens=pens, tag=tag),
        set(range(1, 7)),
        set(used),
    )


class Composite(unittest.TestCase):
    def test_explicit_order(self):
        s = pump()
        o = trial(s)
        self.assertEqual(o["tag"], "XP-079")
        self.assertEqual([v["point"] for v in o["ports"]], [[100, 250], [155, 90]])
        self.assertEqual(o["paths"], automatic(s)[0]["paths"])

    def test_wrong_ownership(self):
        for args in [dict(used=[4]), dict(pens="1,2,3,4,5,6,7"), dict(tag="XP-078")]:
            with self.assertRaises(ValueError):
                trial(pump(), **args)

    def test_gap_or_incomplete(self):
        for spec in ("1,2,3,5,6", "1,2,4,5,6", "1,2,3,4,5"):
            with self.assertRaises(ValueError):
                trial(pump(), spec)

    def test_ambiguous_text(self):
        s = pump()
        s.raw["adaptive"]["labelRuns"][0]["reads"] = ["XP-078", "XP-079", ""]
        with self.assertRaises(ValueError):
            trial(s)

    def test_arc_mate(self):
        a, b = pump().paths[1], pump().paths[2]
        fields = {
            (a["id"], "code"): dict(mate=b["id"], reads=["PI"] * 3),
            (b["id"], "number"): dict(reads=["124"] * 3),
        }
        self.assertEqual(arc_instrument([b, a], fields)["tag"], "PI-124")
        fields[(a["id"], "code")]["mate"] = "geo-0003"
        with self.assertRaises(ValueError):
            arc_instrument([a, b], fields)

    def test_branch_and_cross(self):
        s = page(["M100 200 L700 200", "M310 100 L310 200", "M450 100 L450 500"])
        runs = trace(s)
        path = follow(runs, (310, 100), (700, 200), 0.1)
        self.assertEqual(path["points"], [(310, 100), (310, 200), (700, 200)])
        self.assertFalse(path["directed"])
        with self.assertRaises(ValueError):
            follow(runs, (450, 100), (700, 200), 0.1)

    def test_no_bridge(self):
        s = page(
            [
                "M100 100 L100 200 L390 200",
                "M400 200 L700 200 L700 500",
                "M390 200 L400 200",
            ]
        )
        s.paths[3]["dash"] = [2, 2]
        self.assertEqual(len(trace(s)), 2)
        with self.assertRaises(ValueError):
            follow(trace(s), (100, 100), (700, 500), 0.1)


if __name__ == "__main__":
    unittest.main()
