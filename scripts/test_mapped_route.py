"""检查读图选笔、局部纠正与完整路线的证据。"""

from copy import deepcopy
from unittest import TestCase
from PIL import Image
from test_field_survey import sheet, catalogue, identify
from drawing_tools import rebuild_all
from mapped_route import apply, feedback, inspect_route
from line_map import board, contacts, show
from graph_view import commands


def example():
    s = sheet(
        [
            [(90, 110), (90, 95), (110, 95), (110, 110)],
            [(86, 110), (114, 110), (114, 112), (86, 112), (86, 110)],
            [(110, 100), (300, 100)],
            [(300, 100), (300, 180), (400, 180)],
            [(406, 180), (470, 180)],
            [(403, 130), (403, 200)],
            [(140, 98), (148, 100), (140, 102), (140, 98)],
            [(425, 178), (433, 180), (425, 182), (425, 178)],
        ]
    )
    for k in range(1, 5):
        del s.paths[k]
    s.paths[6]["strokeWidth"] = 0.5
    for k in (8, 9, 10):
        s.paths[k]["layer"] = "FLOW"
    for k in (12, 13):
        s.paths[k]["fill"] = "#000"
    s.raw["adaptive"]["words"].append(dict(text="P-37", bbox=[89, 115, 105, 120]))
    for w in s.raw["adaptive"]["words"]:
        w["confidence"] = 95
    op = dict(kind="connect", tag="P-37", lines=[8, 9, 10], via=["bridge"])
    return s, op, rebuild_all(s, [])


class TestMap(TestCase):
    def test_bridge(self):
        s, op, g = example()
        image = Image.new("RGB", (1000, 700), "white")
        seen = set()
        data, _ = show(s, image, seen)
        self.assertIn([9, 10, "break"], data["pairs"])
        detail, _ = inspect_route(s, image, op["lines"], seen)
        self.assertEqual(detail["review"], [[9, 10, "break"]])
        self.assertNotIn("via", detail)
        result = apply(s, g, op, seen)
        self.assertEqual(rebuild_all(s, result["objects"]), result)
        self.assertEqual(result["delivery"][0]["inferences"][0]["evidence"], [11])
        self.assertNotIn("geo-0011", result["delivery"][0]["paths"])
        self.assertIn("stroke-dasharray", "".join(commands(s, result, s.box)))
        damaged = deepcopy(result["objects"])
        damaged[0]["assumptions"].clear()
        with self.assertRaises(ValueError):
            rebuild_all(s, damaged)
        self.assertFalse(g["objects"])

    def test_retry(self):
        s, op, g = example()
        seen = {8, 9, 10}
        for change in [
            dict(via=["merge"]),
            dict(lines=[8, 10]),
            dict(via=[]),
            dict(tag="P-38"),
            dict(lines=[8, 9, 9, 10]),
        ]:
            with self.assertRaises(ValueError):
                apply(s, g, dict(op, **change), seen)
        self.assertEqual(
            feedback(s, dict(op, lines=[8, 10]), seen), dict(disconnected=[8, 10])
        )
        with self.assertRaises(ValueError):
            apply(s, g, op, {8, 10})
        self.assertTrue(apply(s, g, op, seen)["delivery"])
        m = board(s)
        k, b, t = m.markers[8][0]
        m.markers[8] = [(k, t, b)]
        with self.assertRaisesRegex(ValueError, "逆箭头"):
            apply(s, g, op, seen)

    def test_unmarked(self):
        self.assertEqual(
            contacts([(0, 4), (9, 4)], [(2, 1), (2, 10)], 0.1), {(2, 4): "X"}
        )
        s, op, g = example()
        del s.paths[11]
        with self.assertRaises(ValueError):
            apply(s, g, op, {8, 9, 10})

    def test_adjacent_label(self):
        s = sheet()
        s.raw["adaptive"]["words"][0]["bbox"] = [42, 141, 92, 151]
        seen = catalogue(s, s.box, set(), 0)["items"]
        with self.assertRaises(ValueError):
            identify(s, rebuild_all(s, []), dict(item=1, type="terminal"), seen)
