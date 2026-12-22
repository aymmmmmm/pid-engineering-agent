"""无候选时从直笔、阀体和泵壳建立管线，核对试装和撤回。"""

from copy import deepcopy
from unittest import TestCase
from PIL import Image
from test_field_survey import sheet
from drawing_tools import rebuild_all
from ink_route import apply
from ink_view import show, sight, measurements
from line_edits import active_lines
from ink_control import run


def sample():
    s = sheet(
        [
            [
                (100, 180),
                (103, 173),
                (110, 170),
                (117, 173),
                (120, 180),
                (117, 187),
                (110, 190),
                (103, 187),
                (100, 180),
            ],
            [(120, 180), (200, 180)],
            [(200, 175), (200, 185), (215, 175), (215, 185), (200, 175)],
            [(215, 180), (470, 180)],
            [(250, 160), (250, 200)],
        ]
    )
    for k in (1, 2, 3, 4):
        del s.paths[k]
    s.box[2] = 1500
    s.raw["adaptive"]["words"].append(dict(text="P-81", bbox=[98, 192, 119, 202]))
    op = dict(kind="ink", bodies=[6, 8, 5], axes=[7], types=["valve"], tag="P-81")
    return s, op


class TestInk(TestCase):
    def test_selection(self):
        s, op = sample()
        seen = set()
        image = Image.new("RGB", (1500, 700), "white")
        info, _ = show(s, image, [0, 0, 42, 40], seen)
        self.assertIn(7, info["axes"])
        data, _ = sight(s, image, [7], seen)
        self.assertIn(8, data["sections"][7]["shapes"])
        self.assertNotIn("types", data["sections"][7])
        g = rebuild_all(s, [])
        for bad in [
            dict(tag="P-82"),
            dict(bodies=[6, 5], types=[]),
            dict(axes=[10]),
            dict(types=["reducer"]),
            dict(bodies=[6, 8, 8, 5]),
        ]:
            with self.assertRaises(ValueError):
                apply(s, g, dict(op, **bad), seen)
        with self.assertRaises(ValueError):
            apply(s, g, op, {7})
        self.assertIn(7, measurements(s, op, seen))
        got = apply(s, g, op, seen)
        self.assertEqual(len(got["delivery"]), 1)
        self.assertFalse(g["objects"])
        self.assertEqual(run(s, g, [])["delivery"], got["delivery"])
        invalid = deepcopy(got["objects"])
        invalid[0]["ports"][0]["point"][0] += 2
        with self.assertRaises(ValueError):
            rebuild_all(s, invalid)

    def test_direction(self):
        s, op = sample()
        s.lines = [dict(id="geo-0007", a=(200, 180), b=(120, 180), flow=False)]
        g = rebuild_all(s, [])
        got = apply(s, g, op, s.paths)
        self.assertEqual(len(active_lines(s, got["objects"])), 2)
        self.assertFalse(s.lines[0]["flow"])
        for change in [dict(flow=True), dict(a=(196, 180))]:
            s.lines = [dict(s.lines[0], flow=False) | change]
            with self.assertRaises(ValueError):
                apply(s, g, op, s.paths)

    def test_partial_and_wrong_port(self):
        from ink_route import standalone
        from ink_view import focus

        s, op = sample()
        seen = set()
        self.assertIn(6, focus(s, "P-81", seen)["shapes"])
        g = rebuild_all(s, [])
        pump = dict(item=6, out=7, tag="P-81")
        with self.assertRaises(ValueError):
            standalone(s, g, dict(pump, out=10), s.paths)
        stage = standalone(s, g, pump, seen)
        self.assertEqual(len(stage["objects"]), 1)
        self.assertFalse(stage["delivery"])
        self.assertEqual(len(apply(s, stage, op, s.paths)["delivery"]), 1)

    def test_unmarked_crossing(self):
        s, op = sample()
        for k, v in [
            (9, (215, 180, 340, 180)),
            (10, (300, 150, 300, 230)),
            (11, (300, 220, 470, 220)),
        ]:
            x, y, u, t = v
            s.paths[k] = dict(
                s.paths[7],
                id=f"geo-{k:04}",
                bbox=list(v),
                commands=f"M{x} {y} L{u} {t}",
            )
        with self.assertRaisesRegex(ValueError, "交叉"):
            apply(s, rebuild_all(s, []), dict(op, axes=[7, 10, 11]), s.paths)
