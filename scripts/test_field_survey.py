"""检查原笔追踪、独立选型和图纸证据约束。"""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from field_survey import identify, walk, attach_route, check_media, catalogue
from pipe_network import split
from drawing_tools import rebuild_all
from pipe_runs import groups


def sheet(extra=()):
    paths = {}
    pens = [
        [(40, 90), (100, 90), (110, 100), (100, 110), (40, 110), (40, 90)],
        [(110, 100), (220, 100)],
        [(220, 90), (220, 110), (245, 110), (245, 90), (220, 90)],
        [(245, 100), (360, 100), (360, 180), (470, 180)],
        [(470, 170), (540, 170), (550, 180), (540, 190), (470, 190), (470, 170)],
        *extra,
    ]
    for k, points in enumerate(pens, 1):
        x, y = zip(*points)
        paths[k] = dict(
            id=f"geo-{k:04}",
            bbox=[min(x), min(y), max(x), max(y)],
            layer="",
            strokeWidth=1.0,
            fill="none",
            dash=False,
            commands="M" + " L".join(f"{a} {b}" for a, b in points),
        )
    s = SimpleNamespace(
        box=[0, 0, 1000, 700],
        lines=[],
        paths=paths,
        excluded_regions=[],
        words={},
        raw={
            "adaptive": dict(
                fieldSurvey=True,
                words=[
                    dict(text="FROM", bbox=[45, 94, 88, 104]),
                    dict(text="TO", bbox=[480, 174, 504, 186]),
                ],
            )
        },
    )
    return s


def build(s):
    seen = catalogue(s, s.box, set(), 0)["items"]
    objects = []
    for item, kind in [(1, "terminal"), (3, "valve"), (5, "terminal")]:
        objects.append(
            identify(s, rebuild_all(s, objects), dict(item=item, type=kind), seen)
        )
    return objects


class TestSurvey(unittest.TestCase):
    def test_trace(self):
        s = sheet([[(180, 80), (180, 125)]])
        objs = build(s)
        self.assertFalse(rebuild_all(s, objs)["delivery"])
        self.assertEqual(walk(s, 2)["pens"], [2])
        path = ["E1", "E3", "E5"]
        trial = attach_route(s, objs, path, {2, 4})
        g = rebuild_all(s, trial)
        self.assertEqual([r["order"] for r in g["delivery"]], [[o["id"] for o in objs]])
        self.assertEqual(g["delivery"][0]["paths"], ["geo-0002"] + ["geo-0004"] * 3)
        self.assertFalse(rebuild_all(s, objs)["delivery"])
        for bad, pens in [(path[::-1], {2, 4}), (path, {2}), (["E1", "E5"], {2, 4})]:
            with self.assertRaises(ValueError):
                attach_route(s, objs, bad, pens)

    def test_tee(self):
        s = sheet([[(180, 100), (180, 140)]])
        self.assertEqual(walk(s, 2)["branches"], [(180, 100)])
        with self.assertRaises(ValueError):
            attach_route(s, build(s), ["E1", "E3", "E5"], {2, 4, 6})

    def test_reject(self):
        s = sheet()
        for keys, kind in [([], "valve"), ([3], "pump"), ([3], "terminal")]:
            with self.assertRaises(ValueError):
                identify(s, dict(objects=[], links=[]), dict(item=3, type=kind), keys)
        for layer in ["A-P&ID-DATA", "A-LINE-ELEC", "A-TEXT-3-0M", "CONTROL"]:
            s.paths[2]["layer"] = layer
            with self.assertRaises(ValueError):
                check_media(s, [3], [dict(source="geo-0002")])

    def test_large_group(self):
        s = sheet([[(120, y / 4), (190, y / 4)] for y in range(700, 2650)])
        self.assertGreater(len(list(groups(s, mixed=True))), 1800)

    def test_ambiguous(self):
        with self.assertRaises(ValueError):
            split(
                [dict(id=1, a=(0, 0), b=(1.8, 0)), dict(id=2, a=(0.9, 0), b=(20, 0))], 1
            )

    def test_revise(self):
        from field_survey import revise, frontier

        s = sheet()
        objs = build(s)
        g = rebuild_all(s, objs)
        self.assertEqual(frontier(s, g, {2}), {"E3": [4], "E5": [4]})
        updated = revise(s, g, dict(item=3, type="reducer"), {3})
        self.assertEqual(updated[1]["kind"], "reducer")
        self.assertEqual(g["objects"][1]["kind"], "valve")
        g = rebuild_all(s, attach_route(s, objs, ["E1", "E3", "E5"], {2, 4}))
        with self.assertRaises(ValueError):
            revise(s, g, dict(item=3, type="reducer"), {3})
