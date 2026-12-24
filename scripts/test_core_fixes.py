"""程序核心修复的回归用例。全部使用现场生成的图或直接调用，不依赖工程图。"""

import contextlib
import io
import random
import subprocess
import sys
import tempfile
import unittest
from math import dist
from pathlib import Path

import pymupdf
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import field_solver  # noqa: E402
from connectors import measurements  # noqa: E402
from convert import convert  # noqa: E402
from extract_pdf import extract_pdf  # noqa: E402
from field_geometry import infrastructure, near, pieces  # noqa: E402
from inspect_raw_pdf import describe_svg, white  # noqa: E402
from plant import jump  # noqa: E402
from runtime import point_on  # noqa: E402
from sheet import hits  # noqa: E402


def terminal(page, left, text, pos, y=90, twice=False):
    points = [
        (left, y - 10),
        (left + 60, y - 10),
        (left + 70, y),
        (left + 60, y + 10),
        (left, y + 10),
        (left + 10, y),
        (left, y - 10),
    ]
    for _ in range(2 if twice else 1):
        page.draw_polyline(points, width=1)
    page.insert_text((pos, y + 4), text, fontsize=10)


def ends(page, y=90):
    terminal(page, 90, "FEED", 38, y)
    terminal(page, 360, "OUT", 438, y)


def append(doc, page, stream):
    xref = page.get_contents()[-1]
    doc.update_stream(xref, doc.xref_stream(xref) + stream)


class Pages(unittest.TestCase):
    def run_page(self, build, width=500, height=180):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        with pymupdf.open() as doc:
            page = doc.new_page(width=width, height=height)
            build(doc, page)
            doc.save(folder / "page.pdf")
        with contextlib.redirect_stdout(io.StringIO()):
            return convert(folder / "page.pdf", 1, folder / "out")

    def counts(self, graph):
        return [len(graph[k]) for k in ("objects", "links", "delivery")]

    def test_baseline(self):
        def build(doc, page):
            ends(page)
            page.draw_line((160, 90), (370, 90), width=2)

        self.assertEqual(self.counts(self.run_page(build)), [2, 1, 1])

    def test_slightly_anisotropic_scale_keeps_width(self):
        def build(doc, page):
            ends(page)
            append(
                doc, page, b"\nq 1 0 0 1.02 0 0 cm 2 w 160 88.235 m 370 88.235 l S Q\n"
            )

        self.assertEqual(self.counts(self.run_page(build)), [2, 1, 1])

    def test_white_stroke_is_not_pipe(self):
        def build(doc, page):
            ends(page)
            page.draw_line((160, 90), (370, 90), width=2, color=(1, 1, 1))

        self.assertEqual(self.counts(self.run_page(build)), [0, 0, 0])

    def test_clipped_pipe_does_not_reach_outlet(self):
        def build(doc, page):
            ends(page)
            append(doc, page, b"\nq 0 0 200 180 re W n 2 w 160 90 m 370 90 l S Q\n")

        graph = self.run_page(build)
        self.assertEqual(graph["delivery"], [])
        self.assertEqual(graph["links"], [])

    def test_line_followed_by_close(self):
        def build(doc, page):
            ends(page)
            shape = page.new_shape()
            shape.draw_line((160, 90), (370, 90))
            shape.finish(width=2, closePath=True)
            shape.commit()

        self.assertEqual(self.counts(self.run_page(build)), [2, 1, 1])

    def test_two_subpaths_in_one_stroke(self):
        def build(doc, page):
            ends(page)
            append(doc, page, b"\nq 2 w 160 90 m 250 90 l 250 90 m 370 90 l S Q\n")

        self.assertEqual(self.counts(self.run_page(build)), [2, 1, 1])

    def test_three_segment_pipe(self):
        def build(doc, page):
            terminal(page, 90, "FEED", 38, 60)
            terminal(page, 360, "OUT", 438, 120)
            page.draw_polyline(
                [(160, 60), (260, 60), (260, 120), (370, 120)], width=2
            )

        graph = self.run_page(build)
        self.assertEqual(self.counts(graph), [2, 1, 1])

    def test_open_tank_outline_is_still_not_pipe(self):
        row = dict(
            id="geo-0001",
            kind="path",
            commands="M100 100 L100 200 L200 200 L200 100",
            bbox=[100, 100, 200, 200],
            strokeWidth=2,
            dash=[],
            fill="none",
        )
        self.assertEqual(list(pieces([row])), [])

    def test_overdrawn_outline_gives_one_object(self):
        def build(doc, page):
            terminal(page, 90, "FEED", 38)
            terminal(page, 360, "OUT", 438, twice=True)
            page.draw_line((160, 90), (370, 90), width=2)

        self.assertEqual(self.counts(self.run_page(build)), [2, 1, 1])

    def test_text_only_page_message(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        pdf = Path(temp.name) / "text.pdf"
        with pymupdf.open() as doc:
            doc.new_page(width=300, height=200).insert_text((40, 80), "NOTES")
            doc.save(pdf)
        with self.assertRaises(ValueError) as caught:
            extract_pdf(pdf, 1)
        self.assertIn("没有可解析的矢量绘图路径", str(caught.exception))
        self.assertNotIn("扫描", str(caught.exception))

    def test_route_enumeration_is_capped(self):
        def build(doc, page):
            width = page.rect.width
            terminal(page, 20, "FEED", 2, 50)
            page.draw_line((90, 50), (width - 60, 50), width=2)
            page.draw_line((150, 250), (width - 100, 250), width=2)
            terminal(page, width - 90, "OUT", width - 18, 250)
            for i in range(6):
                x = 200 + 100 * i
                page.draw_rect(pymupdf.Rect(x - 15, 130, x + 15, 170), width=1)
                page.insert_text((x + 20, 185), "PUMP", fontsize=8)
                page.draw_line((x, 50), (x, 130), width=2)
                page.draw_line((x, 170), (x, 250), width=2)

        limit = field_solver.ROUTE_LIMIT
        self.addCleanup(setattr, field_solver, "ROUTE_LIMIT", limit)
        field_solver.ROUTE_LIMIT = 300
        graph = self.run_page(build, 900, 320)
        self.assertEqual(len(graph["routes"]), 300)
        self.assertEqual(graph["routesTruncated"], 300)

    def test_small_graph_has_no_truncation_flag(self):
        def build(doc, page):
            ends(page)
            page.draw_line((160, 90), (370, 90), width=2)

        self.assertNotIn("routesTruncated", self.run_page(build))


class Styles(unittest.TestCase):
    SVG = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<path id="geo-0001" {} d="M 10 10 L 90 10"/></svg>'
    )
    ROW = dict(
        id="geo-0001",
        kind="path",
        layer="",
        d="M 10 10 L 90 10",
        style="",
        bbox=[10, 10, 90, 10],
    )

    def read(self, attributes, style=""):
        root = etree.fromstring(self.SVG.format(attributes))
        return describe_svg(root, [dict(self.ROW, style=style)])[0]

    def test_presentation_attributes(self):
        row = self.read(
            'fill="none" stroke-width="2" stroke="rgb(0%, 0%, 0%)" '
            'stroke-dasharray="3 1"'
        )
        self.assertEqual(row["strokeWidth"], 2)
        self.assertEqual(row["dash"], [3, 1])
        self.assertEqual(row["fill"], "none")
        self.assertNotIn("hidden", row)
        self.assertNotIn("clip", row)

    def test_style_attribute_unchanged(self):
        style = "fill:none;stroke-width:2;stroke:rgb(0%,0%,0%)"
        row = self.read(f'style="{style}"', style)
        self.assertEqual(row["strokeWidth"], 2)
        self.assertEqual(row["nativeStyle"], style)
        self.assertEqual(
            list(row),
            [
                "id",
                "kind",
                "layer",
                "shape",
                "bbox",
                "commands",
                "subpaths",
                "strokeWidth",
                "dash",
                "fill",
                "stroke",
                "nativeD",
                "transform",
                "nativeStyle",
            ],
        )

    def test_white(self):
        self.assertTrue(white("rgb(100%, 100%, 100%)"))
        self.assertTrue(white("rgb(255,255,255)"))
        self.assertTrue(white("#FFFFFF"))
        self.assertFalse(white("rgb(100%, 100%, 0%)"))
        self.assertFalse(white("none"))
        self.assertTrue(self.read('stroke="rgb(100%, 100%, 100%)"')["hidden"])


class Geometry(unittest.TestCase):
    def test_hits_does_not_join_subpaths(self):
        row = dict(commands="M0 0 L10 0 M50 50 L60 50", bbox=[0, 0, 60, 50])
        self.assertFalse(hits((30, 25), row))
        self.assertTrue(hits((5, 0), row))
        self.assertTrue(hits((55, 50), row))

    def test_hits_closing_edge(self):
        for commands in (
            "M0 0 L10 0 L10 10 L0 10 Z",
            "M0 0 L10 0 L10 10 L0 10 Z M0 0",
        ):
            row = dict(commands=commands, bbox=[0, 0, 10, 10])
            self.assertTrue(hits((0, 5), row), commands)
            self.assertFalse(hits((5, 5), row), commands)

    def test_endpoint_index_matches_pairwise_merge(self):
        """网格索引的端点合并和切分，与原先逐个比较的写法逐项相同。"""
        rng = random.Random(7)
        grid = [round(rng.uniform(0, 300), 2) for _ in range(30)]
        paths = []
        for n in range(400):
            x, y = rng.choice(grid), rng.choice(grid)
            jitter = rng.choice([0, 0, 0.2, -0.3, 0.45])
            if rng.random() < 0.5:
                a, b = (x + jitter, y), (rng.choice(grid), y)
            else:
                a, b = (x, y + jitter), (x, rng.choice(grid))
            paths.append(
                dict(
                    id=f"geo-{n + 1:04d}",
                    kind="path",
                    commands=f"M{a[0]} {a[1]} L{b[0]} {b[1]}",
                    bbox=[min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])],
                    strokeWidth=2,
                    dash=[],
                    fill="none",
                )
            )
        lines = list(pieces(paths))
        merged = []
        for e in lines:
            for k in "ab":
                if not any(near(e[k], t) for t in merged):
                    merged.append(e[k])
        expected = []
        for e in lines:
            a, b = e["a"], e["b"]
            cut = sorted(
                [
                    t
                    for t in merged
                    if point_on(t, a, b, 0.46) or near(a, t) or near(b, t)
                ],
                key=lambda t: dist(a, t),
            )
            expected += [
                dict(e, a=t, b=q) for t, q in zip(cut, cut[1:]) if dist(t, q) > 0.5
            ]
        _, edges = infrastructure(dict(paths=paths, texts=[]))
        self.assertGreater(len(expected), len(lines))
        self.assertEqual(edges, expected)

    def test_measurements_without_one_pen_per_segment(self):
        row = dict(
            paths=["geo-0002"], points=[[[0, 0], [10, 0]], [[10, 0], [20, 0]]]
        )
        tap = dict(main="geo-0002", at=[15, 0], instrument="i")
        found = measurements(row, [tap], dict(i=dict(tag="PIT-1")))
        self.assertEqual([t["tag"] for t in found], ["PIT-1"])
        row = dict(paths=["geo-0002"], points=[[[0, 0]], [[10, 0]]])
        self.assertEqual(measurements(row, [tap], dict(i=dict(tag="PIT-1"))), [])

    def test_jump_uses_given_page(self):
        self.assertEqual(jump([0, 0, 50, 50]), [0, 0, 1224, 792])
        self.assertEqual(jump([0, 0, 50, 50], [0, 0, 1000, 800]), [0, 0, 500, 400])


class Forms(unittest.TestCase):
    def test_page_embedded_as_form_is_expanded(self):
        """整页内容放在表单对象里时，仍应得到示例图的对象和路线。"""
        from example import create

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            create(tmp / "plain.pdf")
            with pymupdf.open(tmp / "plain.pdf") as src, pymupdf.open() as doc:
                page = doc.new_page(width=500, height=180)
                page.show_pdf_page(page.rect, src, 0)
                # 透明组使 Cairo 把整组内容写入 defs，页面只留一个引用。
                for item in page.get_xobjects():
                    doc.xref_set_key(
                        item[0], "Group", "<</S/Transparency/CS/DeviceRGB>>"
                    )
                doc.save(tmp / "form.pdf")
            svg = subprocess.run(
                ["pdftocairo", "-svg", str(tmp / "form.pdf"), "-"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
            self.assertIn('href="#source-', svg)
            with contextlib.redirect_stdout(io.StringIO()):
                graph = convert(tmp / "form.pdf", 1, tmp / "out")
        self.assertEqual(len(graph["objects"]), 2)
        self.assertEqual(len(graph["delivery"]), 1)


if __name__ == "__main__":
    unittest.main()
