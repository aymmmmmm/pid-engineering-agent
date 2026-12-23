"""验证隔离页、规则修订、断点调查及工程图框边界。"""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from transfer import mask, promote
from project_learning import contrast, validate_rule
from project_book import Book, attach
from vision import save
from dsh_transport import repeated_call
from port_repair import taper_junctions


class TestTransfer(TestCase):
    def test_multiword_definition(self):
        from legend_rows import conflicts

        rows = [
            dict(code="ABC-XXXX", value="PUMP - METERING"),
            dict(code="XX", value="PANEL"),
        ]
        self.assertFalse(list(conflicts(rows, "ABC-XXXX=PUMP - METERING XX=PANEL")))
        self.assertEqual(len(list(conflicts(rows, "ABC=PUMP - OTHER；XX=PUMP"))), 2)

    def test_legend_cell_conflict(self):
        from legend_rows import pair_rows, select_rows, citations

        words = [
            (2, 5, 9, 10, "ABC"),
            (22, 5, 40, 10, "MOTOR"),
            (2, 12, 9, 17, "XYZ"),
            (22, 12, 40, 17, "PANEL"),
        ]
        data = "PDF", pair_rows(words, 100, 100)
        table = select_rows(data, [0, 0, 70, 11])
        self.assertEqual([r["value"] for r in table["rows"]], ["MOTOR"])
        viewed = {1: dict(result=dict(table=table))}
        refs = [dict(step=1, page=8)]
        with self.assertRaisesRegex(ValueError, "MOTOR"):
            citations(refs, viewed, "原文ABC=PANEL", "图例")
        result = citations(refs, viewed, "原文ABC=MOTOR", "图例")
        self.assertEqual(result[0]["page"], 8)
        self.assertEqual(result[0]["box"], [2, 5, 40, 10])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.p = Path(temp.name)
        self.source = self.p / "doc.pdf"
        with fitz.open() as d:
            for i in range(1, 5):
                d.new_page().insert_text((20, 40), "SHEET " + str(i))
            d.save(self.source)

    def test_reserved_page(self):
        for n in (1, 3, 4):
            with fitz.open(stream=mask(self.source, n), filetype="pdf") as d:
                self.assertEqual(
                    ["" if j == n else "SHEET " + str(j) for j in range(1, 5)],
                    [p.get_text().strip() for p in d],
                )

    def test_promotion(self):
        doc = self.p / "masked.pdf"
        doc.write_bytes(mask(self.source, 3))
        root = self.p / "session"
        root.mkdir()
        attach(root, doc, 2, doc, 2)
        book = Book(root)
        save(
            root / "dsh.json",
            dict(project=book.conf, finish="completed", submitted=True),
        )
        history = [dict(tool="plate", image="one", args={}, result=dict(page=1))]
        book.learn(
            [dict(name="规则", state="推断", rule="按页编号", steps=[1])],
            history,
            {"one"},
        )
        out = self.p / "export.json"
        save(out, promote(self.source, 3, root))
        dest = self.p / "next"
        dest.mkdir()
        with self.assertRaises(ValueError):
            attach(dest, self.source, 4, self.source, 4, out)
        attach(dest, self.source, 3, self.source, 3, out)
        self.assertEqual(Book(dest).recall(), book.recall())
        with self.assertRaises(ValueError):
            promote(self.source, 2, root)
        book.memory["history"][0]["evidence"][0]["page"] = 3
        book.write()
        with self.assertRaises(ValueError):
            promote(self.source, 3, root)

    def test_comparison_and_partial(self):
        attach(self.p, self.source, 2, self.source, 2)
        book = Book(self.p)
        history = [
            dict(tool="plate", image=str(i), args={}, result=dict(page=i))
            for i in [1, 2]
        ]
        history.append(
            dict(
                tool="compare_views",
                image="both",
                result=dict(sources=[dict(step=1), dict(step=2)]),
            )
        )
        ws = SimpleNamespace(history=history, delivered=lambda: {"1", "2", "both"})
        changes = [
            dict(name="同形", state="推断", rule="水平接入", steps=[3]),
            dict(name="无证据", state="推断", rule="忽略", steps=[66]),
        ]
        out, _ = book.invoke(ws, "learn", dict(changes=changes))
        self.assertEqual(out["saved"], [["同形", 1]])
        self.assertEqual(out["unsaved"][0]["index"], 2)
        self.assertEqual(book.recall()[0]["pages"], [1, 2])
        history.append(dict(tool="plate", image="new", args={}, result=dict(page=4)))
        book.imported = {"同形": 1}
        book.learn(
            [
                dict(
                    name="例外",
                    revises="同形",
                    state="推断",
                    rule="带竖管时例外",
                    steps=[4],
                )
            ],
            history,
            {"new"},
        )
        self.assertTrue(book.current()["同形"]["replacesImported"])
        self.assertEqual(book.recall()[0]["version"], 2)

    def test_legend(self):
        view = {1: dict(result=dict(legendText=True, detail=False))}
        args = ("泵 01–09", "图例", [dict(tool="plate", step=1)], view)
        with self.assertRaises(ValueError):
            validate_rule(*args)
        view[1]["result"]["detail"] = True
        validate_rule(*args)
        b = SimpleNamespace(
            imported={"泵": 1},
            recall=lambda: [dict(name="泵", state="图例", version=1, rule="01–09")],
        )
        result = contrast(b, {1: dict(ports=[2], text=["P-1202", "P-1210"])})
        self.assertEqual(result["prior"][0]["checkSuffix"][0]["other"], ["P-1210"])

    def test_loop(self):
        h = dict(
            tool="advance", version=1, result=dict(steps=[dict(rejected="无分支")])
        )
        bad = dict(tool="learn", version=1, result=dict(rejected="未核对"))
        self.assertEqual(repeated_call([bad, bad]), "mcp__pid__learn")
        self.assertEqual(repeated_call([h, h]), "mcp__pid__advance")
        self.assertIsNone(repeated_call([h, dict(h, version=2)]))

    def test_taper(self):
        a = [(-2, 10), (2, 10), (5, 0), (-5, 0), (-2, 10)]
        m = SimpleNamespace(v={1: a}, box={1: [-5, 0, 5, 10]}, tol=1, span=1000)
        net = SimpleNamespace(
            m=m,
            e=0.8,
            grid=lambda p: p,
            runs=[(4, (-20, 0), (20, 0))],
            contact=lambda p: [(2, (0, 30))] if p[1] == 10 else [],
        )
        self.assertEqual(len(taper_junctions(net)[(0, 10)]), 2)
        net.runs = [(4, (-20, -2), (20, -2))]
        self.assertFalse(taper_junctions(net))
