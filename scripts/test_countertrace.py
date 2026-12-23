"""临时接管、双向核对与知识更新的边界。"""

from types import SimpleNamespace
from unittest import TestCase
from test_journey import example
from drawing_tools import rebuild_all
from corridor import network
from countertrace import confirm, selected, reverse
from ink_view import ink
from navigate import follow, starts
from port_repair import activate, selectable
from sketch import save
from journey import apply


class TestCountertrace(TestCase):
    def test_scoped_port(self):
        s, body, _ = example()
        s.paths[7].update(
            commands="M120 180 L130 180 L130 170 L140 170 L140 180",
            bbox=[120, 170, 140, 180],
            layer="PIPE",
        )
        s.paths[11] = dict(
            s.paths[7],
            id="geo-0011",
            commands="M140 180 L200 180",
            bbox=[140, 180, 200, 180],
        )
        net = network(ink(s))
        self.assertIn(7, net.detached)
        original = list(net.runs)
        self.assertTrue(any(k == 7 for k, p, q in starts(net, [6], s.paths[6]["bbox"])))
        self.assertNotEqual(activate(net, [7]).runs, original)
        self.assertEqual(original, net.runs)
        path, _ = follow(net, [7])
        self.assertEqual(path[-1][0], "end")
        g = save(s, rebuild_all(s, []), body, s.paths)
        op = dict(kind="journey", item=6, trail=[7], types=["valve"])
        with self.assertRaises(ValueError):
            apply(s, g, op, {}, set())
        done = apply(s, g, op, {}, {(7,)})
        self.assertEqual(len(done["delivery"]), 1)
        self.assertEqual(len(done["objects"][0]["restoredSegments"]), 4)
        self.assertEqual(done, rebuild_all(s, done["objects"]))
        self.assertEqual(original, net.runs)

    def test_exclude_annotation_and_dash(self):
        for field, value in [
            ("dash", [1, 2]),
            ("layer", "INSTR-SIGNAL"),
            ("layer", "DI-ANNO"),
        ]:
            s, _, _ = example()
            s.paths[7].update(
                commands="M120 180 L130 180 L130 170",
                bbox=[120, 170, 130, 180],
                **{field: value},
            )
            self.assertFalse(selectable(ink(s), 7))

    def test_reverse(self):
        s, _, _ = example()
        net = network(ink(s))
        net.frames[5] = [5]
        path, _ = follow(net, [7])
        backward, _ = reverse(net, 5, [])
        self.assertEqual(backward[0][1], 9)
        arg = dict(terminal=5, choices=[])
        confirm(net, path, arg)
        with self.assertRaises(ValueError):
            confirm(net, path, dict(arg, terminal=99))
        with self.assertRaises(ValueError):
            confirm(net, path[1:], arg)
        with self.assertRaises(ValueError):
            reverse(net, 5, [999])

    def test_revision(self):
        rule = dict(version=1, state="推断")
        ws = SimpleNamespace(
            history=[
                dict(
                    tool="backtrace",
                    result=dict(terminal=8, choices=[], basis="出口", version=1),
                )
            ],
            book=SimpleNamespace(current=lambda: {"出口": rule}),
        )
        self.assertEqual(selected(ws)["terminal"], 8)
        rule["version"] = 2
        with self.assertRaises(ValueError):
            selected(ws)
        rule.update(version=1, state="撤回")
        with self.assertRaises(ValueError):
            selected(ws)
