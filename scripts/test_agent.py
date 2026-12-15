"""不需要模型或工程资料的状态与决策测试。"""

import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent import run
from decision import Notebook
from drawing_tools import Desk, Page
from plant import paths
from vision import read


def fixture():
    def pen(i, box, cmd, width=1):
        return dict(
            kind="path",
            id=f"geo-{i:04d}",
            bbox=box,
            commands=cmd,
            strokeWidth=width,
            dash=[],
            fill="none",
        )

    raw = dict(
        width=500,
        height=180,
        texts=[],
        paths=[
            pen(
                1,
                [100, 80, 160, 100],
                "M100 80 L150 80 L160 90 L150 100 L100 100 L110 90 Z",
            ),
            pen(
                2,
                [350, 80, 410, 100],
                "M350 80 L400 80 L410 90 L400 100 L350 100 L360 90 Z",
            ),
            pen(3, [160, 90, 360, 90], "M160 90 L360 90", 2),
        ],
    )

    def obj(i, role, x):
        k = raw["paths"][i - 1]
        return dict(
            id=k["id"],
            bbox=k["bbox"],
            role=role,
            kind="terminal",
            name=role,
            paths=[k["id"]],
            ports=[dict(source="geo-0003", point=[x, 90])],
        )

    return Desk(Page(raw), dict(objects=[obj(1, "in", 160), obj(2, "out", 360)]))


def mark_fixture():
    d = fixture()
    d.s.paths[4] = dict(
        kind="path",
        id="geo-0004",
        commands="M45 50 L55 50 L50 59 L45 50",
        bbox=[45, 50, 55, 59],
        strokeWidth=1,
        dash=[],
        fill="none",
    )
    d.g["objects"].append(
        dict(
            id="geo-0005",
            kind="instrument",
            bbox=[40, 30, 60, 50],
            paths=[],
            ports=[],
            name="LT",
        )
    )
    return d


def action(tool, **kw):
    return dict(tool=tool, plan="按原图取证", why="检查原笔", **kw)


MARK = dict(kind="mark", owner="E5", body=[4], tip="down", fill="open")


class AgentTests(unittest.TestCase):
    def test_reorder_and_accept(self):
        for order in [
            ["trace", "forms", "residual", "ports"],
            ["ports", "residual", "trace", "forms"],
        ]:
            d = fixture()
            b = Notebook("原图核对")
            self.assertNotIn("submit", b.menu(d))
            for tool in order:
                b.act(d, action(tool))
                self.assertNotIn(tool, b.menu(d))
            self.assertEqual(paths(d.g), [["E1", "E2"]])
            b.act(d, action("submit", verdict="通过", routes=paths(d.g), remaining=[]))
            self.assertEqual(d.audit()["sheet"], "通过")

    def test_wrong_claim(self):
        d = fixture()
        d.decide(action("trace"))
        with self.assertRaises(ValueError):
            d.decide(
                action(
                    "submit", verdict="待核", routes=[["E2", "E1"]], remaining=["待核"]
                )
            )
        with self.assertRaises(ValueError):
            d.decide(action("submit", verdict="通过", routes=paths(d.g), remaining=[]))
        self.assertFalse(d.finished)

    def test_rollback_and_invalidation(self):
        d = mark_fixture()
        b = Notebook("复查仪表")
        b.act(d, action("trace"))
        b.act(d, action("strokes"))
        old = d.g
        with self.assertRaises(ValueError):
            b.act(d, action("draft", ops=[MARK, MARK]))
        self.assertIs(d.current, old)
        for decision in ["discard", "commit"]:
            if not b.raw:
                b.act(d, action("strokes"))
            b.act(d, action("draft", ops=[MARK]))
            self.assertIsNot(d.current, old)
            self.assertNotIn("submit", b.menu(d))
            b.act(d, action(decision))
        self.assertEqual(len(d.g["objects"]), 4)
        self.assertNotIn("submit", b.menu(d))
        self.assertIn("trace", b.menu(d))
        b.act(d, action("undo"))
        self.assertEqual(d.g, old)
        self.assertFalse(d.audit()["acceptedScope"])

    def test_selection_requires_current_evidence(self):
        d = mark_fixture()
        b = Notebook("检查")
        self.assertNotIn("select", b.menu(d))
        b.act(d, action("residual"))
        with self.assertRaises(ValueError):
            b.act(d, action("select", ids=[0]))
        b.act(d, action("select", ids=[1]))
        self.assertEqual(d.current["objects"][-1]["paths"], ["geo-0004"])
        b.act(d, action("commit"))
        self.assertNotIn("select", b.menu(d))
        with self.assertRaises(ValueError):
            b.act(d, action("select", ids=[1]))

    def test_budget_never_commits_draft(self):
        class Script:
            def next(self, picture, prompt, step, visual):
                return action("strokes") if step == 0 else action("draft", ops=[MARK])

        d = mark_fixture()
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            report = run(
                d, Image.new("RGB", (1500, 540), "white"), Script(), folder, 2, "复核"
            )
            self.assertEqual(report["stop"], "budget")
            self.assertTrue(report["pendingDraft"])
            self.assertEqual(len(read(folder / "final.json")["objects"]), 3)
            self.assertEqual(len(read(folder / "step-1.json")["objects"]), 4)


if __name__ == "__main__":
    unittest.main()
