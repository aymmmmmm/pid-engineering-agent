"""用独立构图检查选笔、归属、管口、误接和撤销。"""

import unittest
from types import SimpleNamespace

from test_topology import pen
from compare_engineering import retained_edits
from branch_edits import assemble_branch, audit_labels, detail
from drawing_tools import Page, Desk, rebuild_all
from engineering import inspect_junction
from plant import paths


def page(reverse=False):
    start, end = (0, 100), (100, 100)
    if reverse:
        start, end = end, start
    main = dict(pen(1, "M0 100 L100 100", [0, 100, 100, 100]), layer="PIPE")
    s = SimpleNamespace(
        paths={1: main},
        words={},
        box=[0, 0, 2400, 1200],
        lines=[dict(id=main["id"], a=start, b=end, flow=True, inferred=True)],
    )
    objects = [
        dict(
            id=f"geo-{i:04d}",
            kind="terminal",
            role=role,
            paths=[],
            words=[],
            bbox=[point[0], 100, point[0], 100],
            ports=[dict(point=point, source=main["id"])],
        )
        for i, (point, role) in enumerate([(start, "in"), (end, "out")], 10)
    ]
    return s, rebuild_all(s, objects)


def edit(s, g, kind, pens, **kwargs):
    return assemble_branch(s, g, dict(kind=kind, pens=pens, **kwargs), set(s.paths))


class EditTests(unittest.TestCase):
    def test_raw_before_hints_and_undo(self):
        draft = dict(
            tool="draft",
            args=dict(ops=[dict(kind="motor", pens="2,3", owner="E4")]),
            result=dict(draft=True, results=["试装"]),
        )
        commit = dict(tool="decide", args=dict(choice="commit"), result=dict(version=1))
        read = dict(tool="read_area", args={}, result=dict(pens={"2": [], "3": []}))
        measure = dict(tool="measure", args={}, result=dict(choices={}))
        edits = retained_edits([read, draft, commit, measure])
        self.assertTrue(edits[0]["readAsRaw"])
        self.assertEqual(edits[0]["priorHints"], [])
        self.assertEqual(
            retained_edits([measure, read, draft, commit])[0]["priorHints"], ["measure"]
        )
        undo = dict(tool="decide", args=dict(choice="undo"), result=dict(version=2))
        self.assertEqual(retained_edits([read, draft, commit, undo]), [])

    def test_motor(self):
        s, g = page()
        s.paths.update(
            {
                2: pen(2, "M30 10 L50 10 L50 30 L30 30 L30 10", [30, 10, 50, 30]),
                3: dict(pen(3, "M40 30 L40 50", [40, 30, 40, 50]), layer="MECH"),
                4: pen(4, "M25 50 L55 50 L55 70", [25, 50, 55, 70]),
            }
        )
        s.words[6] = dict(id="word-6", text="M", bbox=[37, 15, 43, 25])
        s.words[7] = dict(id="word-7", text="M", bbox=[67, 15, 73, 25])
        g["objects"].append(
            dict(
                id="geo-0004",
                kind="pump",
                paths=["geo-0004"],
                bbox=[25, 50, 55, 70],
                ports=[],
            )
        )
        op = dict(kind="motor", owner="E4", pens="2,3")
        with self.assertRaises(ValueError):
            assemble_branch(s, g, op, {2})
        with self.assertRaises(ValueError):
            edit(s, g, "motor", "2,3", owner="E10")
        self.assertEqual(set(detail(s, g, [20, 8, 50, 60])["pens"]), {2, 3})
        after = assemble_branch(s, g, op, {2, 3})
        self.assertEqual(after["auxiliaryLinks"][0]["dst"], "geo-0004")
        self.assertEqual(audit_labels(s, after)["M"]["unassigned"], [[70, 20]])
        with self.assertRaises(ValueError):
            assemble_branch(s, after, op, {2, 3})
        s.paths[3]["commands"] = "M40 30 L40 49"
        with self.assertRaises(ValueError):
            assemble_branch(s, g, op, {2, 3})

    def test_measurement(self):
        s, g = page()
        s.words[1] = dict(id="word-1", text="PIT", bbox=[37, 15, 43, 25])
        s.paths.update(
            {
                2: pen(
                    2,
                    "M30 20 C30 14 34 10 40 10 C46 10 50 14 50 20 C50 26 46 30 40 30 C34 30 30 26 30 20",
                    [30, 10, 50, 30],
                ),
                3: pen(
                    3,
                    "M35 55 C35 52 37 50 40 50 C43 50 45 52 45 55 C45 58 43 60 40 60 C37 60 35 58 35 55",
                    [35, 50, 45, 60],
                ),
                4: pen(4, "M35 50 L45 50", [35, 50, 45, 50]),
                5: pen(5, "M35 60 L45 60", [35, 60, 45, 60]),
                6: dict(pen(6, "M40 30 L40 50", [40, 30, 40, 50]), layer="PIPE"),
                7: dict(pen(7, "M40 60 L40 100", [40, 60, 40, 100]), layer="PIPE"),
            }
        )
        updated = edit(s, g, "tap", "2-7", main=1)
        self.assertEqual(updated["delivery"], g["delivery"])
        self.assertEqual(
            inspect_junction(s, updated, [40, 100])[0]["mainRoutes"], paths(g)
        )
        with self.assertRaises(ValueError):
            edit(s, g, "tap", "2-7", main=7)
        s.paths[7]["commands"] = "M40 60 L40 99"
        with self.assertRaises(ValueError):
            edit(s, g, "tap", "2-7", main=1)

    def test_splice_and_undo(self):
        for reverse in (False, True):
            s, g = page(reverse)
            s.paths[2] = pen(
                2, "M40 97.5 L40 102.5 L50 97.5 L50 102.5", [40, 97.5, 50, 102.5]
            )
            s.words[1] = dict(id="word-1", text="XV-1", bbox=[39, 107, 51, 112])
            d = Desk(s, g)
            d.draft = edit(s, g, "splice", "2", main=1)
            self.assertEqual(paths(d.current), [["E10", "E2", "E11"]])
            self.assertFalse(Page.ports(s, d.current)["E2"]["conflict"])
            d.decide(dict(tool="commit", why="核对进出端面"))
            self.assertEqual(d.g, rebuild_all(s, d.g["objects"]))
            d.decide(dict(tool="undo", why="检查撤销后主管"))
            self.assertEqual(d.g, g)
            self.assertEqual(len(s.lines), 1)
            orig = s.lines[0]
            s.lines = [dict(orig, b=(45, 100)), dict(orig, a=(45, 100))]
            with self.assertRaises(ValueError):
                edit(s, g, "splice", "2", main=1)
