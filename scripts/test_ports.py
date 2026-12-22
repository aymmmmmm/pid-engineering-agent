"""检查可撤销的分笔建图和按分支逐段追踪。"""

from copy import deepcopy
from unittest import TestCase
from PIL import Image
from test_journey import example
from drawing_tools import rebuild_all
from sketch import save, ink
from navigate import navigate
from fragments import regroup, dissect
from journey import apply, observe
from corridor import tip


def extra(s, k, b, commands):
    s.paths[k] = dict(s.paths[7], id=f"geo-{k:04}", bbox=b, commands=commands)


class PortTests(TestCase):
    def test_free_walk(self):
        s, body, _ = example()
        extra(s, 11, [245, 140, 245, 180], "M245 140 L245 180")
        seen = {7}
        traces = set()
        img = Image.new("RGB", (1500, 700), "white")
        info, _ = navigate(s, img, seen, [7], traces)
        self.assertEqual(set(info["next"]), {-11, 9})
        self.assertFalse(traces)
        g = save(s, rebuild_all(s, []), dict(body, type="symbol"), s.paths)
        proof, _ = observe(s, img, [6], g, {})
        self.assertIn(7, proof["walks"][6]["ports"])
        trace = dict(kind="journey", item=6, trail=[7, 9], types=["valve"])
        with self.assertRaises(ValueError):
            apply(s, g, trace, {}, traces)
        evidence, _ = navigate(s, img, seen, [7, 9], traces)
        self.assertEqual(evidence["exit"], 5)
        with self.assertRaises(ValueError):
            apply(s, g, trace, {}, traces)
        g = save(s, g, body, s.paths)
        result = apply(s, g, trace, {}, traces)
        self.assertEqual(len(result["delivery"]), 1)
        self.assertEqual(result, rebuild_all(s, result["objects"]))
        with self.assertRaises(ValueError):
            navigate(s, img, seen, [7, 99], traces)
        with self.assertRaises(ValueError):
            navigate(s, img, set(), [7], traces)
        with self.assertRaises(ValueError):
            apply(s, g, dict(trace, trail=[9]), {}, {(9,)})
        forged = deepcopy(result["objects"])
        forged[0]["connection"]["trail"] = [7, -11]
        with self.assertRaises(ValueError):
            rebuild_all(s, forged)

    def test_regroup(self):
        s, body, _ = example()
        extra(
            s, 11, [110, 180, 120, 190], "M110 180 L110 190 L120 190 L120 180 L110 180"
        )
        g = save(
            s, rebuild_all(s, []), dict(body, type="symbol", pens=[6, 11]), s.paths
        )
        pieces = [dict(item=k, type="symbol", pens=[k]) for k in [6, 11]]
        op = dict(items=[6], parts=pieces)
        with self.assertRaises(ValueError):
            regroup(s, g, op, {6})
        with self.assertRaises(ValueError):
            regroup(s, g, dict(op, parts=pieces + pieces), s.paths)
        cut = regroup(s, g, op, s.paths)
        self.assertEqual(len(cut["objects"]), 2)
        restored = regroup(
            s,
            cut,
            dict(items=[6, 11], parts=[dict(item=6, type="symbol", pens=[6, 11])]),
            s.paths,
        )
        self.assertEqual(restored, g)
        with self.assertRaises(ValueError):
            dissect(s, None, [6], set())
        self.assertEqual(len(g["objects"]), 1)

    def test_square_exit(self):
        s, _, _ = example()
        extra(
            s,
            10,
            [470, 174, 482, 186],
            "M482 180 L476 174 L476 177 L470 177 L470 183 L476 183 L476 186 L482 180",
        )
        extra(
            s, 11, [470, 174, 482, 186], "M470 174 L482 174 L482 186 L470 186 L470 174"
        )
        self.assertEqual(tip(ink(s), 10)[:2], (0, 1))
        self.assertIsNone(tip(ink(s), 11))

    def test_open_parts(self):
        s, body, _ = example()
        for i, (b, v) in enumerate(
            [
                ([100, 170, 100, 190], "M100 170 L100 190"),
                ([100, 170, 120, 170], "M100 170 L120 170"),
                ([120, 170, 120, 190], "M120 170 L120 190"),
                ([100, 190, 120, 190], "M100 190 L120 190"),
            ],
            11,
        ):
            extra(s, i, b, v)
        with self.assertRaises(ValueError):
            save(s, rebuild_all(s, []), dict(body, item=11, pens=[11, 12, 13]), s.paths)
        pump = save(
            s, rebuild_all(s, []), dict(body, item=11, pens=[11, 12, 13, 14]), s.paths
        )
        self.assertEqual(pump["objects"][0]["kind"], "pump")

    def test_disjoint_hypothesis(self):
        s, _, _ = example()
        s.paths[9]["dash"] = [2, 1]
        start = rebuild_all(s, [])
        op = dict(kind="symbol", item=6, type="symbol", meaning="待核组合", pens=[6, 9])
        g = save(s, start, op, s.paths)
        self.assertTrue(g["objects"][0]["provisional"])
        self.assertFalse(g["delivery"])
        with self.assertRaises(ValueError):
            save(s, g, dict(op, type="pump"), s.paths)
        with self.assertRaises(ValueError):
            save(s, start, op, {6})
        confirmed = save(s, g, dict(item=6, type="pump", pens=[6]), s.paths)
        self.assertFalse(confirmed["objects"][0].get("provisional"))
