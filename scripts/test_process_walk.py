"""检查带箭头的主管选择、端面真实性与未连接冲突的纠正。"""

from copy import deepcopy
from unittest import TestCase
from test_field_survey import sheet
from drawing_tools import rebuild_all
from field_survey import identify
from outline_objects import entity
from process_walk import Survey, apply, form, direction


def example():
    s = sheet()
    s.paths.clear()
    s.raw.update(texts=[])
    s.raw["adaptive"]["words"] = []
    for i, v in enumerate(
        [
            [(50, 90), (70, 90), (70, 110), (50, 110), (50, 90)],
            [(70, 94), (79, 94), (79, 106), (70, 106)],
            [(79, 90), (80, 90), (80, 110), (79, 110), (79, 90)],
            [(80, 100), (130, 100)],
            [(130, 90), (130, 110), (150, 90), (150, 110)],
            [(150, 100), (200, 100)],
            [(190, 95), (200, 100), (190, 105), (190, 95)],
            [(200, 40), (200, 180)],
            [(190, 180), (210, 180), (210, 210), (200, 220), (190, 210), (190, 180)],
        ],
        1,
    ):
        x, y = zip(*v)
        s.paths[i] = dict(
            id=f"geo-{i:04}",
            bbox=[min(x), min(y), max(x), max(y)],
            strokeWidth=1,
            fill="none",
            dash=False,
            layer="",
            commands="M" + " L".join(f"{a} {b}" for a, b in v),
        )
    s.words[1] = dict(text="S2", bbox=[195, 187, 205, 197], id="word-1")
    t = s.process_walk = Survey(s)
    pump = entity(s.paths[1], "pump")
    t.roots[1] = dict(
        body=pump,
        parts=[2, 3],
        out=(80, 100),
        tags=[dict(text="P-42", id="word-2", source="PDF text")],
    )
    op = dict(
        kind="discharge",
        root=1,
        tag="P-42",
        parts=[2, 3],
        order=[5],
        types=["valve"],
        exit=9,
    )
    return s, op, rebuild_all(s, [pump])


class TestProcessWalk(TestCase):
    def test_replay(self):
        s, op, g = example()
        table = s.process_walk
        first = table.walk(1)
        self.assertEqual(first, table.walk(1))
        self.assertEqual(
            table.forks(first[1], first[2])[8], {"up": (200, 40), "down": (200, 180)}
        )
        self.assertEqual(direction((3, 1), (1, 1)), "left")
        with self.assertRaises(ValueError):
            apply(s, g, op, {1})
        trial = apply(s, g, op, {1, (1, 9)})
        self.assertEqual(len(trial["delivery"]), 1)
        self.assertEqual(
            trial["delivery"][0]["paths"],
            ["geo-0004", "geo-0006", "geo-0007", "geo-0008"],
        )
        self.assertEqual(trial, rebuild_all(s, trial["objects"]))
        self.assertEqual(g["objects"][0]["ports"], [])
        altered = deepcopy(trial["objects"])
        altered[1]["ports"][0]["point"][0] += 1
        with self.assertRaises(ValueError):
            rebuild_all(s, altered)

    def test_reject(self):
        s, op, g = example()
        for bad in [
            dict(tag="P-41"),
            dict(parts=[3]),
            dict(order=[]),
            dict(types=["reducer"]),
            dict(replace=[1]),
            dict(exit=7),
        ]:
            with self.assertRaises(ValueError):
                apply(s, g, dict(op, **bad), {1, (1, 9), (1, 7)})
        del s.process_walk.tips[(200, 100)]
        with self.assertRaises(ValueError):
            apply(s, g, op, {1, (1, 9)})

    def test_correction(self):
        s, op, g = example()
        wrong = entity(s.paths[7], "valve", observed=7)
        wrong.update(source="Agent")
        g = rebuild_all(s, g["objects"] + [wrong])
        with self.assertRaisesRegex(ValueError, "重合"):
            apply(s, g, op, {1, (1, 9)})
        fixed = apply(s, g, dict(op, replace=[7]), {1, (1, 9)})
        self.assertNotIn(wrong, fixed["objects"])
        self.assertIn(wrong, g["objects"])
        g["objects"][-1]["tag"] = "V1"
        with self.assertRaises(ValueError):
            apply(s, g, dict(op, replace=[7]), {1, (1, 9)})

    def test_arrow(self):
        s = sheet()
        s.paths[3]["commands"] = "M220 90 L245 100 L220 110 L220 90"
        with self.assertRaisesRegex(ValueError, "三角形"):
            identify(s, dict(objects=[], links=[]), dict(item=3, type="valve"), {3})
        self.assertEqual(form([(0, -5), (0, 5), (12, 2), (12, -2)], 0, 0.1), "reducer")

    def test_stacked(self):
        from field_survey import stacked

        s = sheet()
        s.raw["texts"] = [
            dict(source="AutoCAD SHX", id="ann-1", text="PSH", bbox=[3, 2, 17, 8]),
            dict(source="AutoCAD SHX", id="ann-2", text="104", bbox=[3, 10, 17, 16]),
        ]
        self.assertEqual([q["text"] for q in stacked(s, [0, 0, 20, 20])], ["PSH-104"])
        s.raw["texts"][1]["bbox"] = [14, 10, 22, 16]
        self.assertFalse(list(stacked(s, [0, 0, 20, 20])))
