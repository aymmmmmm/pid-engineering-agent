"""目标页隔离、继承知识与原笔重建的约束。"""

import sys
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase
import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from project_learning import study_input, compare_views, bindings, affected
from project_book import Book, attach, apply_example
from vision import digest, read, save
from port_repair import separate_runs
from pen_parts import parent
from journey import unequal_faces


class TestProjectLearning(TestCase):
    def setUp(self):
        base = TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.p = Path(base.name)
        self.pdf = self.p / "album.pdf"
        with fitz.open() as doc:
            for text in ["VALVE SYMBOLS", "HIDDEN PID", "METERING PUMP"]:
                doc.new_page().insert_text((20, 40), text)
            doc.save(self.pdf)
        study_input(self.p, self.pdf, 2)
        self.book = Book(self.p)
        self.sent = set()
        self.workspace = SimpleNamespace(
            root=self.p, history=[], delivered=lambda: self.sent
        )

    def view(self, n):
        args = dict(page=n, rect=[0, 0, 100, 100])
        info, image = self.book.invoke(self.workspace, "plate", args)
        name = f"{n}.png"
        (self.p / name).write_bytes(image)
        self.sent.add(digest(image))
        self.workspace.history.append(
            dict(tool="plate", args=args, result=info, image=digest(image), file=name)
        )

    def record(self):
        self.view(1)
        self.book.learn(
            [dict(name="阀门", rule="对夹", state="图例", steps=[1])],
            self.workspace.history,
            self.sent,
        )

    def test_mask(self):
        with fitz.open(self.p / "book.pdf") as book:
            self.assertFalse(book[1].get_text())
            self.assertIn("PUMP", book[2].get_text())
        for name, args in [
            ("catalog", dict(query="", offset=0)),
            ("atlas", dict(start=1)),
        ]:
            result, _ = self.book.invoke(self.workspace, name, args)
            self.assertNotIn(
                2, [r if isinstance(r, int) else r["page"] for r in result["pages"]]
            )
        with self.assertRaises(ValueError):
            self.view(2)

    def test_compare(self):
        self.view(1)
        self.view(3)
        v, image = compare_views(self.workspace, [1, 2])
        self.assertEqual([q["page"] for q in v["sources"]], [1, 3])
        self.assertTrue(image.startswith(b"\x89PNG"))
        self.sent.clear()
        with self.assertRaises(ValueError):
            compare_views(self.workspace, [1, 2])

    def test_evidence(self):
        self.view(3)
        for state, rule in [("图例", "带圆壳"), ("推断", "蓝色管线")]:
            with self.assertRaises(ValueError):
                self.book.learn(
                    [dict(name="泵体", rule=rule, state=state, steps=[1])],
                    self.workspace.history,
                    self.sent,
                )
        self.assertEqual(self.book.recall(), [])

    def test_read_only(self):
        self.record()
        root = self.p / "run"
        root.mkdir()
        prior = self.p / "knowledge.json"
        with self.assertRaises(ValueError):
            attach(root, self.pdf, 3, self.pdf, 3, prior)
        attach(root, self.pdf, 2, self.pdf, 2, prior)
        save(root / "book.json", dict(read(root / "book.json"), readOnly=True))
        book = Book(root)
        op = dict(kind="symbol", item=7, basis="阀门")
        self.assertTrue(bindings(book, op)[0]["inherited"])
        with self.assertRaises(ValueError):
            book.learn([], [], set())
        with self.assertRaises(ValueError):
            apply_example(book, [], op)
        selected, _ = apply_example(
            book,
            [
                dict(
                    tool="patterns",
                    image="new",
                    result=dict(items={7: dict(pens=[7, 9], ports=[12])}),
                )
            ],
            op,
        )
        self.assertEqual(selected["pens"], [7, 9])

    def test_recheck(self):
        item = dict(name="泵", version=1)
        h = [
            dict(
                tool="draft",
                result=dict(
                    draft=True, citations=[dict(accepted=True, rules=[item], item=7)]
                ),
            )
        ]
        changes = [["泵", 2]]
        self.assertFalse(affected(h, changes))
        h.append(dict(tool="decide", args=dict(choice="commit"), result={}))
        self.assertEqual(affected(h, changes)[0]["item"], 7)
        h.append(dict(tool="decide", args=dict(choice="undo"), result={}))
        self.assertFalse(affected(h, changes))

    def test_paths(self):
        p = dict(
            id="geo-0001",
            commands="M10 10 L100 10 M205 10 L225 10",
            dash=[],
            fill="none",
            strokeWidth=1,
        )
        m = SimpleNamespace(
            tol=1, span=1000, s=SimpleNamespace(paths={1: p}, excluded_regions=[])
        )
        runs = list(separate_runs(m))
        self.assertEqual(
            [(parent(j), i, a[0], b[0]) for j, _, i, a, b in runs],
            [(1, 1, 10, 100), (1, 2, 205, 225)],
        )
        p["dash"] = [1, 1]
        self.assertFalse(list(separate_runs(m)))

    def test_faces(self):
        m = SimpleNamespace(
            tol=1,
            v={1: [(0, -9), (0, 9)], 2: [(20, -9), (20, 9)], 3: [(0, -1), (0, 1)]},
        )
        row = ("gap", [1, 2, 3], (0, 0), (20, 0))
        self.assertFalse(unequal_faces(m, row))
        m.v[2] = [(20, -4), (20, 4)]
        self.assertTrue(unequal_faces(m, row))
