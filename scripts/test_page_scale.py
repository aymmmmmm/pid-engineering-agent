"""比例归一化和公开真值评分的用例。全部使用现场生成的图。"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from convert import convert  # noqa: E402
from page_scale import restore  # noqa: E402
from score_public import load_truth, render_scale, score  # noqa: E402


def create(path, s=1.0, pipe=2.0, thin=1.0):
    """README 示例图按比例 s 绘制，线宽单独给定。"""
    with pymupdf.open() as doc:
        page = doc.new_page(width=500 * s, height=180 * s)

        def q(*t):
            return tuple(v * s for v in t)

        for left, text, pos in [(90, "FEED", 38), (360, "OUT", 438)]:
            page.draw_polyline(
                [
                    q(left, 80),
                    q(left + 60, 80),
                    q(left + 70, 90),
                    q(left + 60, 100),
                    q(left, 100),
                    q(left + 10, 90),
                    q(left, 80),
                ],
                width=thin,
            )
            page.insert_text(q(pos, 94), text, fontsize=10 * s)
        page.draw_line(q(160, 90), q(370, 90), width=pipe)
        page.draw_line(q(230, 30), q(230, 150), width=pipe)
        doc.save(path)


def run(folder, *args):
    pdf = Path(folder) / "page.pdf"
    create(pdf, *args)
    with contextlib.redirect_stdout(io.StringIO()):
        return convert(pdf, 1, Path(folder) / "out")


class Scale(unittest.TestCase):
    def test_reference_scale_is_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            graph = run(folder)
        self.assertNotIn("scale", graph["source"])
        self.assertEqual(graph["links"][0]["points"], [[160.0, 90.0], [370.0, 90.0]])

    def test_same_drawing_at_other_scales(self):
        for s, pipe, thin in [
            (0.25, 0.5, 0.25),
            (0.5, 1.0, 0.5),
            (0.75, 1.4, 0.7),
            (2.0, 4.0, 2.0),
            (3.0, 6.0, 3.0),
        ]:
            with self.subTest(s=s), tempfile.TemporaryDirectory() as folder:
                graph = run(folder, s, pipe, thin)
                self.assertEqual(
                    [len(graph[k]) for k in ("objects", "links", "delivery")], [2, 1, 1]
                )
                self.assertAlmostEqual(graph["source"]["scale"], 2 / pipe, places=3)
                self.assertEqual(
                    [o["name"] for o in graph["objects"]], ["FEED", "OUT"]
                )
                # 结果仍是原图的 PDF 点坐标。
                for got, want in zip(
                    graph["links"][0]["points"], [[160 * s, 90 * s], [370 * s, 90 * s]]
                ):
                    for a, b in zip(got, want):
                        self.assertAlmostEqual(a, b, delta=0.01)
                self.assertAlmostEqual(graph["source"]["width"], 500 * s, places=3)
                self.assertTrue((Path(folder) / "out" / "reconstructed.svg").exists())

    def test_thin_pipes_at_full_size(self):
        with tempfile.TemporaryDirectory() as folder:
            graph = run(folder, 1.0, 1.2, 0.6)
        self.assertEqual(len(graph["delivery"]), 1)
        self.assertAlmostEqual(graph["source"]["scale"], 2 / 1.2, places=3)

    def test_restore_leaves_scalars_alone(self):
        got = restore(dict(dx=1, page=1, bbox=[2.0, 4.0, 6.0, 8.0], ids=[1, 2]), 2)
        self.assertEqual(got, dict(dx=1, page=1, bbox=[1.0, 2.0, 3.0, 4.0], ids=[1, 2]))


class Score(unittest.TestCase):
    def truth(self, folder, graph, extra=()):
        s = render_scale(graph["source"]["width"], graph["source"]["height"])
        nodes = [
            dict(
                id="n-" + o["name"],
                kind="opc",
                label=o["name"],
                bbox_global=dict(
                    x=o["bbox"][0] * s,
                    y=o["bbox"][1] * s,
                    w=(o["bbox"][2] - o["bbox"][0]) * s,
                    h=(o["bbox"][3] - o["bbox"][1]) * s,
                ),
            )
            for o in graph["objects"]
        ]
        nodes.extend(extra)
        edges = [
            dict(
                from_node="n-FEED",
                to_node="n-OUT",
                line_type="process",
                polyline_global=[[160 * s, 90 * s], [370 * s, 90 * s]],
            )
        ]
        file = Path(folder) / "truth.json"
        file.write_text(json.dumps(dict(nodes=nodes, edges=edges)))
        return load_truth(file, graph["source"]["width"], graph["source"]["height"])

    def test_perfect_match(self):
        with tempfile.TemporaryDirectory() as folder:
            graph = run(folder)
            raw = json.loads((Path(folder) / "out" / "raw-paths.json").read_text())
            result = score(graph, *self.truth(folder, graph), raw)
        self.assertEqual(result["nodes"]["opc"]["recall"], 1.0)
        self.assertEqual(result["nodes"]["opc"]["precision"], 1.0)
        self.assertEqual(result["edges"]["f1"], 1.0)
        self.assertEqual(result["direction"], dict(compared=1, agree=1, share=1.0))
        self.assertEqual(result["extraction"]["words"], 2)

    def test_missing_node_and_empty_graph(self):
        pump = dict(
            id="n-P1",
            kind="equipment",
            label="P-101",
            bbox_global=dict(x=10, y=10, w=40, h=40),
        )
        with tempfile.TemporaryDirectory() as folder:
            graph = run(folder)
            truth, edges = self.truth(folder, graph, [pump])
            result = score(graph, truth, edges)
            self.assertEqual(result["nodes"]["equipment"]["recall"], 0.0)
            self.assertIsNone(result["nodes"]["equipment"]["precision"])
            empty = score(dict(graph, objects=[], links=[]), truth, edges)
        self.assertEqual(empty["edges"]["recall"], 0.0)
        self.assertEqual(empty["nodes"]["opc"]["matched"], 0)


if __name__ == "__main__":
    unittest.main()
