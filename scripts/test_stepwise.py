"""原笔尺寸校准、按命令拆分、部件归属及局部纠错。"""

from unittest import TestCase
from copy import deepcopy
from PIL import Image
from test_journey import example
from test_ports import extra
from drawing_tools import rebuild_all
from graph_view import commands
from pen_parts import PartLookup, divide
from sketch import save
from fragments import regroup
from ink_view import ink
from navigate import advance
from extract_pdf import attach_layers
from journey import correct, apply
from corridor import network


class TestStepwise(TestCase):
    def test_alignment(self):
        native = [([i * 15, i * 8, i * 15 + 4, i * 8 + 2], "PIPE") for i in range(64)]

        def make(rows):
            return [
                dict(kind="path", bbox=[t * 0.999 for t in b], layer="")
                for b, _ in rows
            ]

        fitted = make(native)
        attach_layers(fitted, native)
        self.assertTrue(all(t["layer"] == "PIPE" for t in fitted))
        shuffled = make(native)
        attach_layers(shuffled, native[::-1])
        self.assertFalse(shuffled[-1]["layer"])

    def test_command_parts(self):
        s, body, _ = example()
        s.paths = PartLookup(s.paths)
        s.paths[6]["commands"] += " M240 175 L240 185 Z"
        seen = {6}
        g = save(s, rebuild_all(s, []), dict(body, type="symbol", pens=[6]), seen)
        rows = divide(s, 6, seen, 0)
        a, b, c, d = rows["segments"]
        op = dict(
            items=[6],
            parts=[
                dict(item=a, type="pump", pens=[a, b]),
                dict(item=c, type="symbol", pens=[c, d]),
            ],
        )
        revised = regroup(s, g, op, seen)
        self.assertEqual(len(revised["objects"]), 2)
        self.assertEqual(s.paths[b]["parent"], s.paths[6]["id"])
        self.assertEqual(s.paths[b]["command"], 2)
        self.assertNotIn(a, list(s.paths))
        self.assertEqual(revised, rebuild_all(s, revised["objects"]))
        self.assertEqual(revised["objects"][0]["bbox"][2], 120)
        self.assertIn("C120", commands(s, revised, s.box))
        with self.assertRaises(ValueError):
            rebuild_all(s, g["objects"] + revised["objects"])
        with self.assertRaises(ValueError):
            divide(s, 7, seen, 0)
        s.paths[7]["fill"] = "black"
        with self.assertRaises(ValueError):
            divide(s, 7, {7}, 0)
        self.assertEqual(g["objects"][0]["paths"], ["geo-0006"])

    def test_filled_strip(self):
        s, body, _ = example()
        extra(s, 7, [120, 179, 200, 181], "M120 179 L120 181 L200 179")
        extra(s, 11, [120, 179, 200, 181], "M120 181 L200 179 L200 181")
        for k in (7, 11):
            s.paths[k]["fill"] = "black"
        other = deepcopy(s)
        other.paths[11]["fill"] = "gray"
        self.assertNotIn(7, ink(other).axes)
        self.assertEqual(ink(s).bands, {7: 11})
        self.assertEqual(ink(s).axes[7], (0, 180, 120, 200))
        g = save(s, rebuild_all(s, []), body, s.paths)
        out = apply(s, g, dict(item=6, trail=[7], types=["valve"]), {}, {(7,)})
        self.assertEqual(out["objects"][0]["bandPairs"], {"geo-0007": "geo-0011"})

    def test_branch_and_retry(self):
        s, body, _ = example()
        extra(s, 11, [245, 140, 245, 180], "M245 140 L245 180")
        seen = {7}
        traces = set()
        image = Image.new("RGB", (1500, 700), "white")
        first, _ = advance(s, image, seen, [[7], [9999]], traces)
        self.assertEqual(set(first["steps"][0]["next"]), {-11, 9})
        self.assertIn("rejected", first["steps"][1])
        self.assertFalse(traces)
        last, _ = advance(s, image, seen, [[7, 9]], traces)
        self.assertEqual(last["steps"][0]["exit"], 5)
        g = save(s, rebuild_all(s, []), body, s.paths)
        bad = dict(kind="journey", item=6, trail=[7, 9], types=["bridge"])
        with self.assertRaises(ValueError):
            apply(s, g, bad, {}, traces)
        corrected = correct(
            {6: bad}, dict(kind="correct", item=6, changes={"1": "valve"})
        )
        self.assertEqual(bad["types"], ["bridge"])
        self.assertEqual(len(apply(s, g, corrected, {}, traces)["delivery"]), 1)
        with self.assertRaises(ValueError):
            correct({6: bad}, dict(item=6, trail=[7], types=["valve"]))

    def test_frame(self):
        s, _, _ = example()
        s.paths.pop(5)
        for i, (box, line) in enumerate(
            [
                ([465, 175, 512, 175], "M465 175 L512 175"),
                ([465, 185, 512, 185], "M465 185 L512 185"),
                ([465, 175, 470, 185], "M465 175 L470 180 L465 185"),
                ([512, 175, 517, 185], "M512 175 L517 180 L512 185"),
            ],
            11,
        ):
            extra(s, i, box, line)
        bad = deepcopy(s)
        bad.paths.pop(11)
        self.assertFalse(network(ink(bad)).frames)
        self.assertEqual(network(ink(s)).frames[14], [11, 12, 13, 14])
