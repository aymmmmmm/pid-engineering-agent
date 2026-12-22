"""验证接续框互指、管道流向、非工艺支路和闭合轮廓。"""

import unittest
from copy import deepcopy

from test_topology import edge, pen
from branch_edits import round_frame
from connectors import trace_pages, read_page, measurements
from diagram_lines import anchor_markers, between_terminals, inline_symbol, symbols
from diagram_taps import branch
from plant import rebuild
from types import SimpleNamespace


def page(sheet, peer, role):
    order = ["feed", "end"] if role == "out" else ["end", "zone"]
    return dict(
        sheet=sheet,
        sha256=sheet,
        page=1,
        ends=[
            dict(
                sheet=sheet,
                peer=peer,
                key="A",
                role=role,
                id="end",
                port=dict(point=[1, 0]),
            )
        ],
        routes=[dict(sheet=sheet, order=order, points=[[[1, 0], [1, 0]]])],
    )


class Connections(unittest.TestCase):
    def test_same_id_on_different_sheets(self):
        a, b = page("P01", "P02", "out"), page("P02", "P01", "in")
        result = trace_pages([b, a])
        self.assertEqual(
            result["chains"], [dict(keys=["A"], parts=a["routes"] + b["routes"])]
        )
        self.assertFalse(result["pending"])
        with self.assertRaises(ValueError):
            trace_pages([a, a])
        with self.assertRaises(ValueError):
            read_page(dict(sha256="a"), dict(source={"sha256": "b"}))

    def test_reject_guessing(self):
        a, b = page("P01", "P02", "out"), page("P02", "P01", "in")
        for change in [
            dict(peer="P03"),
            dict(key="B"),
            dict(role="out"),
            dict(port=None),
            dict(port=dict(point=[2, 0])),
        ]:
            t = deepcopy(b)
            t["ends"][0].update(change)
            result = trace_pages([a, t])
            self.assertTrue(result["pending"])
            self.assertFalse(result["routes"])
        a["ends"].append(a["ends"][0])
        self.assertFalse(trace_pages([a, b])["pairs"])

    def test_revisit_sheet_but_not_route(self):
        a, b = page("P01", "P02", "out"), page("P02", "P01", "in")
        a["ends"].append(dict(a["ends"][0], key="B", role="in", id="other"))
        b["ends"].append(dict(b["ends"][0], key="B", role="out", id="zone"))
        a["routes"].append(dict(a["routes"][0], order=["other", "sink"]))
        result = trace_pages([a, b])
        self.assertEqual([c["keys"] for c in result["chains"]], [["A", "B"]])
        a["ends"][1]["id"] = "feed"
        self.assertFalse(trace_pages([a, b])["chains"])

    def test_measurement_on_same_pen_outside_path(self):
        row = dict(paths=["p"], points=[[[0, 0], [10, 0]]])
        tap = dict(instrument="i", main="p", at=[5, 0])
        result = measurements(
            row,
            [tap, dict(tap, at=[20, 0]), dict(tap, main="q")],
            {"i": dict(tag="PT")},
        )
        self.assertEqual(result, [dict(tap, tag="PT")])


class Diagram(unittest.TestCase):
    def test_overlaid_arrow_and_gap(self):
        trunk = edge(1, (0, 0), (20, 0))
        anchor_markers([trunk], [edge(2, (22, 0), (20, 0))], 0.1)
        self.assertFalse(trunk["arrow"])
        anchor_markers([trunk], [edge(3, (3, 0), (0, 0))], 0.1)
        self.assertEqual(trunk["b"], (0, 0))
        with self.assertRaises(ValueError):
            anchor_markers([trunk], [edge(4, (17, 0), (20, 0))], 0.1)

    def test_missing_endpoint_is_pending(self):
        rows = [
            edge(1, (0, 0), (20, 0)),
            edge(2, (20, 0), (30, 0)),
            edge(3, (20, 0), (20, 30)),
        ]
        main, pending = between_terminals(rows, {(0, 0): "in", (30, 0): "out"})
        self.assertEqual(main, rows[:2])
        self.assertEqual(pending, rows[2:])

    def test_reducer_needs_consistent_size(self):
        p = pen(1, "M0 0 L0 8 L10 6 L10 2 L0 0", [0, 0, 10, 8])
        label = dict(id="t", bbox=[0, 9, 10, 13], text="12X8")
        self.assertEqual(inline_symbol(p, [label], 0.2)["kind"], "reducer")
        for words in ([], [dict(label, text="8X12")], [label, label]):
            self.assertIsNone(inline_symbol(p, words, 0.2))

    def test_rotated_valve_and_end_face(self):
        body = pen(1, "M4 0 L0 8 L4 8 L0 0", [0, 0, 4, 8])
        face = pen(2, "M0 0 L4 0", [0, 0, 4, 0])
        (obj,) = symbols([body, face], {"VALVE"}, [], 0.1)
        self.assertEqual(obj["evidence"]["faces"], [(2, 0), (2, 8)])
        self.assertEqual(obj["paths"], [body["id"], face["id"]])

    def test_circular_frame_and_missing_tap(self):
        p = pen(
            1,
            "M10 5 C10 7.76 7.76 10 5 10 C2.24 10 0 7.76 0 5 C0 2.24 2.24 0 5 0 C7.76 0 10 2.24 10 5",
            [0, 0, 10, 10],
        )
        self.assertTrue(round_frame(p, 0.1))
        self.assertFalse(
            round_frame(dict(p, commands=p["commands"].replace("7.76", "9.9")), 0.1)
        )
        self.assertIsNone(branch(p, [p], [], [], 0.1))

    def test_return_is_not_extra_delivery(self):
        # 入口经同一接点可到出口或绕阀返回该点。回流连接须留存。
        pts = [(0, 0), (5, 0), (10, 0), (5, 5), (10, 5)]
        lines = [
            dict(id=str(i), a=pts[a], b=pts[b], flow=True)
            for i, (a, b) in enumerate([(0, 1), (1, 2), (1, 3), (4, 1)])
        ]
        objects = [
            dict(id="a", kind="terminal", role="in", ports=[dict(point=pts[0])]),
            dict(id="z", kind="terminal", role="out", ports=[dict(point=pts[2])]),
            dict(id="v", kind="valve", ports=[dict(point=pts[3]), dict(point=pts[4])]),
        ]
        graph = rebuild(SimpleNamespace(lines=lines), objects)
        self.assertEqual([r["order"] for r in graph["delivery"]], [["a", "z"]])
        self.assertIn(("v", "z"), [(e["src"], e["dst"]) for e in graph["links"]])
