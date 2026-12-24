"""图册隔离、证据归属、修订与原笔接触。"""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from types import SimpleNamespace
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from project_book import Book, attach, index_book, lookup, show_page, label_index
from ink_view import Ink
from dsh_transport import repeated_call


class TestBook(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        self.book = self.p / "album.pdf"
        self.one = self.p / "one.pdf"
        with fitz.open() as d:
            d.new_page().insert_text((60, 60), "P&ID LEGEND P-101")
            d.new_page().insert_text((60, 60), "P-101 P-102")
            d.save(self.book)
            d.select([1])
            d.save(self.one)
        self.root = self.p / "run"
        self.root.mkdir()
        self.step = dict(
            tool="plate",
            args=dict(rect=[0, 0, 100, 100]),
            result=dict(page=1, legendText=True),
            image="a",
        )
        self.row = dict(name="泵", rule="原图中的外框", state="图例", steps=[1])

    def test_index(self):
        rows = index_book(self.book)
        self.assertEqual(lookup(rows, 2, "LEGEND", 0)["pages"][0]["page"], 1)
        self.assertEqual(label_index(rows, 2), {"P-101": [1]})
        self.assertEqual(lookup(index_book(self.one), 1, "LEGEND", 0)["hits"], 0)
        info, png = show_page(self.book, 1, [0, 0, 100, 100])
        self.assertIn("LEGEND", info["text"])
        self.assertTrue(png.startswith(b"\x89PNG"))
        for rect in [[0, 0, 101, 100], [2, 5, 1, 10]]:
            with self.assertRaises(ValueError):
                show_page(self.book, 1, rect)

    def test_isolation(self):
        with self.assertRaises(ValueError):
            attach(self.root, self.one, 1, self.book, 1)
        with self.assertRaises(ValueError):
            attach(self.root, self.book, 1)
        attach(self.root, self.one, 1, self.book, 2)
        a = Book(self.root)
        self.assertEqual(a.conf["target"], 2)
        a.learn([self.row], [self.step], {"a"})
        other = self.p / "other"
        other.mkdir()
        with self.assertRaises(ValueError):
            attach(other, self.one, 1, self.one, 1, self.root / "knowledge.json")
        # 目标会话直接写出的知识没有隔离来源标记，换目标页也不能导入。
        with self.assertRaises(ValueError):
            attach(other, self.book, 1, self.book, 1, self.root / "knowledge.json")

    def test_revision(self):
        attach(self.root, self.one, 1, self.book, 2)
        a = Book(self.root)
        for steps, sent in [([1], set()), ([2], {"a"}), ([0], {"a"})]:
            with self.assertRaises(ValueError):
                a.learn([dict(self.row, steps=steps)], [self.step], sent)
        a.learn([self.row], [self.step], {"a"})
        edit = dict(self.row, rule="只有下方带位号的实例", state="推断", steps=[2])
        hist = [self.step, dict(self.step, tool="patterns", result={}, image="b")]
        with self.assertRaises(ValueError):
            a.learn([edit, dict(edit, name="阀", steps=[3])], hist, {"a", "b"})
        with self.assertRaises(ValueError):
            a.learn([dict(edit, steps=[1])], hist, {"a"})
        a.learn([edit], hist, {"a", "b"})
        self.assertEqual(a.recall()[0]["pages"], [2])
        self.assertEqual(a.recall()[0]["version"], 2)
        self.assertEqual(a.memory["history"][0]["state"], "图例")
        a.learn([dict(edit, state="撤回")], hist, {"a", "b"})
        self.assertEqual(a.recall()[0]["state"], "撤回")

    def test_unambiguous_pair(self):
        for count in [1, 2]:
            keys = list(range(1, count + 2))
            m = SimpleNamespace(
                s=SimpleNamespace(
                    paths={k: dict(commands="C" if k == 1 else "L") for k in keys}
                ),
                tol=1,
                groups={k: [k] for k in keys},
                v={k: [(0, 0), (k, k), (6, 1)] for k in keys},
            )
            Ink.close_pairs(m)
            self.assertEqual(m.groups[1], [1, 2] if count == 1 else [1])

    def test_repeated_exit(self):
        r = dict(
            tool="advance",
            version=1,
            result=dict(steps=[dict(previousExits=[dict(exit=9)])]),
        )
        self.assertEqual(repeated_call([r, r]), "mcp__pid__advance")
        self.assertIsNone(repeated_call([r, dict(r, version=2)]))

    def test_tools_after_reading(self):
        from dsh_transport import Gateway
        from unittest.mock import patch
        from vision import save

        g = Gateway(
            self.root,
            "http://localhost",
            {"catalog", "plate", "patterns", "learn", "draft"},
            40,
            60,
        )
        save(
            self.root / "state.json",
            dict(
                zonesToInspect=[],
                pendingDraft=False,
                traceRequired=True,
                measureRequired=True,
            ),
        )
        all_tools = g.tools.copy()
        history = []
        for expected in ["plate", "learn", "patterns", "draft"]:
            history.append(
                dict(
                    tool={
                        "plate": "catalog",
                        "learn": "plate",
                        "patterns": "learn",
                        "draft": "patterns",
                    }[expected],
                    result={},
                    version=0,
                )
            )
            save(self.root / "history.json", history)
            with patch("dsh_transport.convert", side_effect=StopIteration) as convert:
                with self.assertRaises(StopIteration):
                    g.forward({})
                self.assertIn("mcp__pid__" + expected, convert.call_args.args[1])
                self.assertEqual(g.tools, all_tools)
