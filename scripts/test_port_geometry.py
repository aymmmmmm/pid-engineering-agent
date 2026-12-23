"""原笔接触、已分段管线及分支纠错的边界条件。"""

from copy import deepcopy
from unittest import TestCase

from test_journey import example
from test_ports import extra
from ink_view import ink
from navigate import alternatives_seen, mouths
from port_geometry import paired_tip, notch, through_segment
from corridor import network
from mapped_route import merge_stems
from drawing_tools import rebuild_all
from sketch import save
from journey import apply
from fragments import regroup


class TestPortGeometry(TestCase):
    def test_notch_and_triangles(self):
        v = [(1, 1), (3, 3), (1, 5), (10, 5), (12, 3), (10, 1)]
        self.assertEqual(notch(v, 0, 0.1), (0, 1, (3, 3)))
        self.assertEqual(notch(v[::-1], 0, 0.1), (0, 1, (3, 3)))
        v[1] = (1, 3)
        self.assertIsNone(notch(v, 0, 0.1))
        p = dict(
            bbox=[10, 10, 14, 20],
            commands="M10 20 L12 10 L12 20 Z M12 10 L12 20 L14 20 Z",
        )
        self.assertEqual(paired_tip(p, 1, 0.2), (1, -1, (12, 20)))
        p["commands"] = p["commands"].replace("L14 20", "L14 19")
        self.assertIsNone(paired_tip(p, 1, 0.2))

    def test_shared_face(self):
        s, _, _ = example()
        extra(s, 8, [200, 175, 207, 185], "M200 175 L200 185 L207 175 L207 185")
        extra(s, 11, [207, 175, 215, 185], "M207 175 L207 185 L215 175 L215 185")
        net = network(ink(s))
        for start, end in [(200, 215), (215, 200)]:
            cuts = net.gap((start, 180), (end, 180))
            self.assertEqual(len(cuts), 2)
            self.assertFalse(set(cuts[0][0]) & set(cuts[1][0]))
            self.assertEqual(cuts[0][2], cuts[1][1])
        line = [(0, 2), (0, -2), (0, 0), (10, 0), (10, -2), (10, 2)]
        self.assertEqual(through_segment(line, 0.4), ((0, 0), (10, 0)))
        line[-1] = (10, -1)
        self.assertIsNone(through_segment(line, 0.4))

    def test_existing_ports(self):
        s, body, route = example()
        g = save(s, rebuild_all(s, []), body, s.paths)
        g = apply(s, g, route, {6: 1})
        seen = set()
        data = mouths(s, g, seen, [8, 6])
        self.assertEqual({r["start"] for r in data["contacts"][8]}, {-7, 9})
        self.assertTrue({7, 9} <= seen)
        with self.assertRaises(ValueError):
            mouths(s, g, seen, [9999])
        with self.assertRaises(ValueError):
            regroup(s, g, dict(items=[6], parts=[dict(item=6, pens="6,7")]), seen)

    def test_untried_turn(self):
        prefix = dict(trail=[-18], next={"23": [1, 2], "-23": [3, 4]})
        history = [dict(tool="advance", result=dict(steps=[prefix]))]
        rows = [dict(trail=[-18, -23, 9], rejected="断点")]
        alternatives_seen(history, rows)
        self.assertEqual(rows[0]["backtrack"], [[-18, 23]])
        self.assertNotIn("exit", rows[0])
        history.append(
            dict(
                tool="advance",
                result=dict(steps=[dict(trail=[-18, 23], exit=9, stops=[])]),
            )
        )
        retry = [dict(trail=[-18, -23])]
        alternatives_seen(history, retry)
        self.assertNotIn("backtrack", retry[0])
        self.assertEqual(retry[0]["previousExits"][0]["exit"], 9)

    def test_preserve_unused_leg(self):
        s, _, _ = example()
        first = dict(id="geo-0007", a=[120, 180], b=[160, 180], flow=False)
        second = dict(first, a=[160, 180], b=[200, 180])
        old = [first, second]
        directed = dict(second, flow=True)
        selected = merge_stems(s, old, [directed], {"geo-0007"})
        self.assertEqual(selected, [directed, first])
        self.assertFalse(second["flow"])
        with self.assertRaises(ValueError):
            merge_stems(s, old, [dict(directed, a=[120, 180])], {"geo-0007"})
        with self.assertRaises(ValueError):
            merge_stems(s, [first, directed], [directed], {"geo-0007"})

    def test_split_frame(self):
        s, _, _ = example()
        del s.paths[5]
        for j, (b, v) in enumerate(
            [
                ([470, 172, 494, 192], "M470 172 L470 188 L494 188 L494 192"),
                ([494, 168, 506, 192], "M494 192 L506 180 L494 168"),
                ([470, 172, 494, 172], "M470 172 L494 172"),
                ([494, 168, 494, 172], "M494 168 L494 172"),
            ],
            11,
        ):
            extra(s, j, b, v)
        bad = deepcopy(s)
        del bad.paths[14]
        self.assertNotIn(12, network(ink(bad)).frames)
        self.assertEqual(set(network(ink(s)).frames[12]), set(range(11, 15)))
