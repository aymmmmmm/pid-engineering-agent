"""工程图查询、端点校正及离线几何复核。"""

import unittest

from test_discovery import bench
from test_agent import fixture
from engineering import (
    actuator_contacts,
    branches,
    change_evidence,
    inspect_junction,
    inspect_object,
    repair_ops,
    trace_pipeline,
)
from program_review import review
from span_solver import span_options


class NetworkTest(unittest.TestCase):
    def test_endpoint_branch_and_unsplit_crossing(self):
        d = fixture()

        def edge(i, a, b):
            return dict(id=f"geo-{i:04d}", a=a, b=b, flow=False)

        d.s.lines.append(edge(4, (250, 60), (250, 120)))
        self.assertEqual(branches(d.s.lines, d.g["links"]), [])
        west, east = (160, 90), (360, 90)
        tee = (220, 90)
        d.s.lines = [edge(3, west, tee), edge(3, tee, east), edge(5, tee, (220, 130))]
        d.g["links"][0]["points"].insert(1, list(tee))
        d.g["delivery"][0]["points"][0].insert(1, list(tee))
        j, _ = inspect_junction(d.s, d.g, tee)
        self.assertEqual(len(j["arms"]), 3)
        self.assertEqual(j["routes"], [["E1", "E2"]])
        with self.assertRaises(ValueError):
            inspect_junction(d.s, d.g, [250, 90])

    def test_query_scope(self):
        d = fixture()
        o, _ = inspect_object(d.s, d.g, "E2")
        self.assertEqual(o["ports"][0]["point"], [360, 90])
        self.assertEqual(trace_pipeline(d.s, d.g, "E1")["delivery"][0]["pens"], [3])
        with self.assertRaises(ValueError):
            trace_pipeline(d.s, d.g, "E3")
        self.assertFalse(d.checks)

    def test_actuator_contact_is_not_process(self):
        d = fixture()
        valve = dict(
            kind="valve", actuator=[145, 85, 160, 95], bbox=[145, 107, 160, 117]
        )
        out = d.g["objects"][1]
        rows = actuator_contacts(d.s, {"E4": valve, "E2": out})
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["process"])
        self.assertEqual(rows[0]["offsetY"], 22)
        self.assertEqual(
            actuator_contacts(d.s, {"E4": valve, "E2": dict(out, ports=[])}), []
        )

    def test_ambiguous_port_is_not_silently_connected(self):
        d = fixture()
        d.g["objects"].append(
            dict(kind="valve", id="geo-0004", ports=[], bbox=[160, 80, 185, 100])
        )
        self.assertEqual(repair_ops(d.s, d.g, ["E4"])[0]["lines"], [3])
        d.s.lines.append(dict(d.s.lines[0], id="geo-0005"))
        with self.assertRaises(ValueError):
            repair_ops(d.s, d.g, ["E4"])
        with self.assertRaises(ValueError):
            repair_ops(d.s, d.g, ["E1"])

    def test_equal_route_counts_can_hide_replacement(self):
        d = fixture()
        after = dict(d.g, delivery=[dict(order=["geo-0001", "geo-0008"])])
        change = change_evidence(d.s, d.g, after, [])
        self.assertEqual(change["restored"], [["E1", "E8"]])
        self.assertEqual(change["removed"], [["E1", "E2"]])

    def glyphs(self):
        d = bench()
        for i, y in [(1, 39), (2, 52.5)]:
            d.s.words[i] = dict(id=f"word-{i}", text="o", bbox=[48, y, 52, y + 4.5])
        return d

    def test_glyphs_prevent_false_direct_link(self):
        d = self.glyphs()
        g, _ = review(d.s, d.g)
        self.assertFalse(g["instrumentLinks"])
        self.assertEqual(g["objects"][-1]["kind"], "glyphSpan")
        self.assertEqual(g["objects"][-1]["source"], "程序")
        self.assertEqual(g["delivery"], d.g["delivery"])
        self.assertEqual(review(d.s, g)[0], g)

    def test_ambiguous_or_missing_mark_rejected(self):
        d = self.glyphs()
        self.assertEqual(len(list(span_options(d.s, d.g))), 1)
        d.s.words[3] = dict(d.s.words[1], id="word-3")
        self.assertFalse(list(span_options(d.s, d.g)))
        del d.s.words[3], d.s.words[1]
        self.assertFalse(list(span_options(d.s, d.g)))
