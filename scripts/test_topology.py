"""独立构图检验跨支路、反向箭头、连续管段和阀口的判定。"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pipe_network import split, orient, arrowheads
from overlay import marker, overlay
from drawing_tools import Page, rebuild_all
from adaptive_lines import merge
from inline_symbols import terminal


def edge(i, a, b, arrow=False):
    return dict(id=f"geo-{i:04d}", a=a, b=b, arrow=arrow, width=1, layer="PIPE")


def pen(i, cmd, bbox):
    return dict(
        id=f"geo-{i:04d}",
        commands=cmd,
        bbox=bbox,
        strokeWidth=1,
        fill="none",
        layer="VALVE",
        dash=[],
    )


class TopologyTest(unittest.TestCase):
    def test_true_branch_and_crossing(self):
        trunk = edge(1, (0, 0), (100, 0))
        branch = edge(2, (20, 0), (20, 30))
        crossing = edge(3, (50, -10), (50, 10))
        parts = split([trunk, branch, crossing], 0.4)
        self.assertEqual(len(parts), 4)
        self.assertEqual(parts[0]["b"], (20, 0))
        self.assertFalse(any((50, 0) in (p["a"], p["b"]) for p in parts))

    def test_conflicting_arrows_and_roles(self):
        e = edge(1, (0, 0), (10, 0), True)
        for links, roles in [
            ([e], {(0, 0): "out"}),
            ([e, edge(2, (20, 0), (10, 0), True)], {}),
        ]:
            with self.assertRaises(ValueError):
                orient(links, roles)

    def test_split_flow_requires_evidence(self):
        e = edge(1, (0, 0), (10, 0), True)
        t = edge(2, (10, 0), (20, 0))
        v = edge(3, (10, 0), (10, 20))
        with self.assertRaises(ValueError):
            orient([e, t, v], {})
        # 两条已知流出支管可证明汇入方向，单支证据不够。
        e["arrow"] = False
        t["arrow"] = v["arrow"] = True
        d = orient([e, t, v], {})
        self.assertTrue(d[0]["inferred"])
        self.assertEqual(d[0]["a"], (0, 0))
        self.assertFalse(d[1]["inferred"])

    def test_arrow_cannot_bridge_gap(self):
        p = pen(2, "M10 -2 L18 0 L10 2 L10 -2", [10, -2, 18, 2])
        s = SimpleNamespace(paths={2: p})
        self.assertFalse(list(arrowheads(s, [edge(1, (0, 0), (9, 0))], 0.4)))
        self.assertEqual(len(list(arrowheads(s, [edge(1, (0, 0), (10, 0))], 0.4))), 1)

    def test_title_is_not_terminal(self):
        s = SimpleNamespace(words={1: dict(text="TO", bbox=[1, 2, 9, 14])})
        self.assertIsNone(terminal(s, (0, 0), (-5, 0), 0.3))

    def test_outlet_label_cannot_fill_missing_arrow(self):
        s = SimpleNamespace(
            words={1: dict(id="word-1", text="TO", bbox=[2, -4, 14, 4])}
        )
        self.assertIsNone(terminal(s, (0, 0), (-10, 0), 0.3))
        self.assertEqual(
            terminal(s, (0, 0), (-10, 0), 0.3, arrow_tip=True)["role"], "out"
        )

    def test_concave_marker(self):
        self.assertIsNone(marker({"commands": "M0 0 L2 0 L2 2 L0 2 L0 0"}))
        self.assertIsNone(marker({"commands": "M0 0 L4 0 L3 4 L1 4 L0 0"}))

    def test_continuous_line_and_missing_valve(self):
        p = pen(2, "M96 -2 L100 0 L96 2 L97 0 L96 -2", [96, -2, 100, 2])
        p["layer"] = "PIPE"
        s = SimpleNamespace(paths={2: p}, words={}, lines=[], recognition={})
        for j, x in enumerate([20, 45, 70]):
            s.paths[3 + j] = pen(
                3 + j,
                f"M{x - 5} -2.5 L{x - 5} 2.5 L{x + 5} -2.5 L{x + 5} 2.5",
                [x - 5, -2.5, x + 5, 2.5],
            )
            s.words[j] = dict(
                text=f"XV-{j}", id=f"word-{j}", bbox=[x - 6, 7, x + 6, 12]
            )
        stroke = edge(1, (0, 0), (100, 0))
        net = overlay(s, [stroke], 0.3)
        s.recognition = dict(network=net, bodies=[], contacts=[])
        s.lines = net["lines"]
        g = rebuild_all(s, merge(s, dict(objects=[], links=[]), []))
        self.assertEqual(
            [(e["src"], e["dst"]) for e in g["links"]],
            [("geo-0003", "geo-0004"), ("geo-0004", "geo-0005")],
        )
        self.assertFalse(g["delivery"])
        self.assertFalse(any(v["conflict"] for v in Page.ports(s, g).values()))
        ports = g["objects"][0]["ports"]
        ports[1] = ports[0]
        self.assertTrue(Page.ports(s, g)["E3"]["conflict"])
        del s.words[1]
        with self.assertRaises(ValueError):
            overlay(s, [stroke], 0.3)
