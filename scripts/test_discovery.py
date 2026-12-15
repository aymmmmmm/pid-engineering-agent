"""不依赖图纸和网络，构造可区分正反的端点和版本变化。"""

import unittest

from check_discovery import enumerate_geometry
from test_agent import action, fixture

from discovery import GOAL, Review
from pen_review import assemble, expand, on_stroke
from plant import paths


def bench():
    d = fixture()

    def pen(i, cmd, bbox):
        d.s.paths[i] = dict(
            id=f"geo-{i:04d}",
            kind="path",
            commands=cmd,
            bbox=bbox,
            fill="none",
            strokeWidth=0.72,
        )

    for i, y in [(4, 10), (5, 66)]:
        box = [40, y, 60, y + 20]
        pen(i, f"M40 {y} L60 {y} L60 {y + 20} L40 {y + 20} L40 {y}", box)
        d.g["objects"].append(
            dict(
                id=f"geo-{i:04d}",
                paths=[f"geo-{i:04d}"],
                bbox=box,
                kind="instrument",
                ports=[],
            )
        )
    for i, y in enumerate([30, 43.5, 57], 6):
        pen(i, f"M50 {y} L50 {y + 9}", [50, y, 50, y + 9])
    return Review(d.s, d.g, GOAL)


OP = dict(kind="dash", ends=["E4", "E5"], pens="6-8")


class DiscoveryTest(unittest.TestCase):
    def test_no_suggestion_then_raw_then_trial(self):
        b = bench()
        self.assertNotIn("dash", b.prompt(20))
        b.act(dict(findings=[]))
        result = b.act(action("draft", ops=[OP]))
        self.assertIn("拒绝", result[0][1])
        b.act(action("view", zone=1))
        b.act(action("draft", ops=[OP, OP], review="仪表之间漏画竖线"))
        self.assertNotEqual(b.g, b.current)
        self.assertEqual(len(b.current["instrumentLinks"]), 1)
        self.assertFalse(b.current["instrumentLinks"][0]["process"])
        self.assertFalse(b.current["instrumentLinks"][0]["directed"])
        with self.assertRaises(ValueError):
            b.act(action("finish"))
        b.act(action("keep"))
        self.assertEqual(paths(b.g), [["E1", "E2"]])
        self.assertNotIn(1, b.reviews)
        self.assertIsNone(b.trace)
        b.act(action("undo"))
        self.assertEqual(b.g, b.base)

    def test_version_and_coverage(self):
        b = bench()
        b.act(dict(findings=[]))
        submit = action(
            "finish",
            routes=paths(b.g),
            remaining=["缺线"],
            verdict="待核",
            review="局部无新增",
        )
        b.act(action("trace"))
        with self.assertRaises(ValueError):
            b.act(submit)
        for i in (2, 4, 1, 3):
            b.act(action("view", zone=i, review="当前区完成核对"))
        b.act(action("draft", ops=[OP], review="当前区完成核对"))
        b.act(action("keep"))
        self.assertEqual(set(b.reviews), {2, 3, 4})
        b.act(action("view", zone=1))
        with self.assertRaises(ValueError):
            b.act(submit)
        b.act(action("trace"))
        with self.assertRaises(ValueError):
            b.act(dict(submit, routes=[]))
        b.act(submit)
        self.assertTrue(b.submission)

    def test_invalid_pen_and_gap(self):
        b = bench()
        for spec in ["9-8", "6-8,8", "6,7", "3-8", "6-90000"]:
            with self.assertRaises(ValueError):
                assemble(b.s, b.g, dict(OP, pens=spec), set(b.s.paths))
        self.assertEqual(expand("6,7-8"), [6, 7, 8])
        for ends in [["E1", "E5"], ["E4", "E4"]]:
            with self.assertRaises(ValueError):
                assemble(b.s, b.g, dict(OP, ends=ends), set(b.s.paths))
        self.assertEqual(len(enumerate_geometry(b.s, b.g)), 1)
        b.s.paths[7]["bbox"][1] += 2
        self.assertFalse(enumerate_geometry(b.s, b.g))

    def test_open_discovery_preserves_unverified_observation(self):
        b = bench()
        b.act(dict(findings=[dict(kind="未知符号", ends=[])]))
        self.assertNotIn('"draft":', b.prompt(24))
        b.act(action("view1"))
        prompt = b.prompt(23)
        self.assertIn('"6-8":', prompt)
        b.act(
            action(
                "record",
                pens="6-8",
                label="未知符号",
                review={"差异": "两仪表间有虚线"},
            )
        )
        self.assertIn(1, b.reviews)
        self.assertEqual(b.open_items[0]["paths"], ["geo-0006", "geo-0007", "geo-0008"])
        self.assertEqual(b.current, b.base)
        self.assertNotIn('"view1":', b.prompt(22))
        with self.assertRaises(ValueError):
            b.act(action("record", pens="6-8", label="重复"))

    def test_draft_rejects_gaps_and_crossing_unsupported_points(self):
        b = bench()
        b.s.paths[8].update(commands="M50 57 L50 65", bbox=[50, 57, 50, 65])
        with self.assertRaises(ValueError):
            assemble(b.s, b.g, OP, set(b.s.paths))
        b.s.paths[8].update(commands="M50 57 L50 70", bbox=[50, 57, 50, 70])
        with self.assertRaises(ValueError):
            assemble(b.s, b.g, OP, set(b.s.paths))

    def test_divider_is_auxiliary_only(self):
        b = bench()
        box = [34, 10, 66, 30]
        b.s.paths[4].update(
            commands="M34 20 L40 10 L60 10 L66 20 L60 30 L40 30 L34 20", bbox=box
        )
        b.g["objects"][2]["bbox"] = box
        b.s.paths[9] = dict(
            b.s.paths[4], id="geo-0009", commands="M34 20 L66 20", bbox=[34, 20, 66, 20]
        )
        op = dict(kind="divider", ends=["E4"], pens="9")
        new = assemble(b.s, b.g, op, {9})
        self.assertEqual(new["delivery"], b.g["delivery"])
        self.assertFalse(new["auxiliaryLinks"][-1]["process"])
        with self.assertRaises(ValueError):
            assemble(b.s, b.g, dict(op, ends=["E5"]), {9})

    def test_curve_is_not_a_bounding_box(self):
        arc = dict(commands="M0 0 C0 10 10 10 10 0", bbox=[0, 0, 10, 7.5])
        self.assertTrue(on_stroke((5, 7.5), arc))
        self.assertFalse(on_stroke((0, 7.5), arc))


if __name__ == "__main__":
    unittest.main()
