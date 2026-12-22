"""从空图保存轮廓、逐步补全，以及复查间隔和方向证据。"""

from copy import deepcopy
from unittest import TestCase
from PIL import Image
from test_ink_route import sample
from drawing_tools import rebuild_all
from sketch import save, gallery
from journey import apply, observe
from journey_control import run
from corridor import network
from ink_view import ink


def example():
    s, _ = sample()
    s.paths[6]["commands"] = (
        "M100 180 C100 167 120 167 120 180 C120 193 100 193 100 180"
    )
    s.paths[5].update(
        bbox=[470, 170, 542, 190],
        commands="M470 170 L530 170 L542 180 L530 190 L470 190 L470 170",
    )
    s.paths.pop(10)
    return (
        s,
        dict(kind="symbol", item=6, type="pump"),
        dict(kind="journey", item=6, choice=0, types=["valve"]),
    )


class TestJourney(TestCase):
    def test_unlabelled(self):
        s, body, route = example()
        start = rebuild_all(s, [])
        g = save(s, start, body, s.paths)
        self.assertEqual(g["objects"][0]["tag"], "")
        self.assertEqual(g["delivery"], [])
        offered = {}
        with self.assertRaises(ValueError):
            apply(s, g, route, offered)
        image = Image.new("RGB", (1500, 700), "white")
        seen = set()
        data, _ = gallery(s, image, seen, [0, 0, 100, 100], 0)
        self.assertIn(6, data["items"])
        info, _ = observe(s, image, [6], g, offered)
        self.assertEqual(info["walks"][6]["paths"][0]["exit"], 5)
        for wrong in ([], ["seal"], ["meter"], ["bridge"]):
            with self.assertRaises(ValueError):
                apply(s, g, dict(route, types=wrong), offered)
        traced = apply(s, g, route, offered)
        tagged = save(s, traced, dict(kind="symbol", item=6, tag="P-81"), s.paths)
        self.assertEqual(tagged["objects"][0]["tag"], "P-81")
        self.assertEqual(tagged["delivery"], traced["delivery"])
        self.assertEqual(len(run(s, start, [])["delivery"]), 1)
        broken = deepcopy(tagged["objects"])
        broken[0]["connection"]["types"] = ["filter"]
        with self.assertRaises(ValueError):
            rebuild_all(s, broken)
        self.assertFalse(start["objects"])

    def test_manual_parts(self):
        s, op, route = example()
        g = rebuild_all(s, [])
        s.paths[11] = dict(
            s.paths[7],
            id="geo-0011",
            bbox=[100, 180, 120, 180],
            commands="M100 180 L120 180",
        )
        for ids in ([6, 9], [6, 6], [6, 11]):
            with self.assertRaises(ValueError):
                save(s, g, dict(op, pens=ids), {6, 9})
        g = save(s, g, dict(op, type="symbol", pens=[6, 11]), s.paths)
        g = save(s, g, op, s.paths)
        self.assertEqual(len(g["objects"][0]["paths"]), 2)
        self.assertEqual(g["objects"][0]["kind"], "pump")
        with self.assertRaises(ValueError):
            save(s, g, dict(op, tag="BAD-987"), s.paths)

    def test_crossing(self):
        s, op, _ = example()
        s.paths[7].update(commands="M120 180 L300 180", bbox=[120, 180, 300, 180])
        s.paths[8].update(commands="M240 160 L240 250", bbox=[240, 160, 240, 250])
        s.paths[9].update(commands="M240 250 L470 250", bbox=[240, 250, 470, 250])
        s.paths[5].update(
            commands="M470 240 L530 240 L542 250 L530 260 L470 260 L470 240",
            bbox=[470, 240, 542, 260],
        )
        m = ink(s)
        self.assertFalse(network(m).walk([6], m.box[6])[0])

    def test_bridge_evidence(self):
        s, op, route = example()
        s.paths[7].update(commands="M120 180 L231 180", bbox=[120, 180, 231, 180])
        s.paths[8].update(commands="M235 160 L235 250", bbox=[235, 160, 235, 250])
        s.paths[9].update(commands="M239 180 L470 180", bbox=[239, 180, 470, 180])
        g = save(s, rebuild_all(s, []), op, s.paths)
        with self.assertRaises(ValueError):
            apply(s, g, route, {6: 1})
        result = apply(s, g, dict(route, types=["bridge"]), {6: 1})
        self.assertEqual(result["delivery"][0]["inferences"][0]["evidence"], [8])

    def test_full_montage(self):
        from io import BytesIO
        from pid_mcp import prepare_view

        buf = BytesIO()
        Image.new("RGB", (1280, 1386), "white").save(buf, format="PNG")
        result = prepare_view(buf.getvalue())
        with Image.open(BytesIO(result)) as img:
            self.assertLessEqual(img.width * img.height, 1_600_000)
            self.assertAlmostEqual(img.width / img.height, 1280 / 1386, places=3)
        self.assertEqual(prepare_view(result), result)

    def test_shared_face(self):
        from drawing_tools import Page
        from types import SimpleNamespace

        def valve(k, peer, a, b, shared):
            return dict(
                id=k,
                paths=[k],
                kind="valve",
                form="inline",
                bbox=[a, 28, b, 32],
                evidence=dict(faces=[[a, 30], [b, 30]]),
                ports=[
                    dict(
                        point=[x, 30],
                        direction=d,
                        **(
                            dict(source=k, mate=peer)
                            if d == shared
                            else dict(source="geo-000" + str(x // 10))
                        ),
                    )
                    for x, d in [(a, "in"), (b, "out")]
                ],
            )

        one = valve("geo-0004", "geo-0005", 10, 25, "out")
        two = valve("geo-0005", "geo-0004", 25, 30, "in")
        page = SimpleNamespace(
            lines=[
                dict(id="geo-0001", a=[0, 30], b=[10, 30]),
                dict(id="geo-0003", a=[30, 30], b=[45, 30]),
            ]
        )
        graph = dict(objects=[one, two])
        self.assertFalse(any(t["conflict"] for t in Page.ports(page, graph).values()))
        for key, value in [
            ("source", "geo-0004"),
            ("point", [26, 30]),
            ("direction", "out"),
            ("mate", "geo-0005"),
        ]:
            bad = deepcopy(graph)
            bad["objects"][1]["ports"][0][key] = value
            self.assertTrue(Page.ports(page, bad)["E4"]["conflict"])
