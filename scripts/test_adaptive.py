"""构造可缩放的双容器图，独立核验本体、接触和流向。"""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from adaptive_input import words
from adaptive_lines import merge
from drawing_tools import Desk, Page, rebuild_all
from engineering import inspect_object
from program_review import review


def sheet(scale=1, fault=None):
    paths = []
    texts = []

    def stroke(pts, width):
        xs, ys = zip(*pts)
        paths.append(
            dict(
                kind="path",
                id=f"geo-{len(paths) + 1:04d}",
                fill="none",
                dash=[],
                strokeWidth=width * scale,
                commands="M" + " L".join(f"{x * scale} {y * scale}" for x, y in pts),
                bbox=[v * scale for v in (min(xs), min(ys), max(xs), max(ys))],
            )
        )

    for i, x in enumerate((100, 300)):
        stroke([(x, 100), (x + 100, 100), (x + 100, 200), (x, 200), (x, 100)], 0.4)
        texts.append(
            dict(
                id=f"word-{i + 1:04d}",
                text="FILTER",
                source="PDF text",
                bbox=[v * scale for v in (x + 32, 140, x + 68, 160)],
            )
        )
    if fault != "missing":
        stroke(
            [(202 if fault == "gap" else 200, 150), (300, 150)],
            0.3 if fault == "thin" else 1.1,
        )
        if fault == "dash":
            paths[-1]["dash"] = [2, 4]
        if fault == "signal":
            paths[-1]["layer"] = "CONTROL"
        if fault == "branch":
            stroke([(250, 150), (250, 300)], 0.8)
        if fault == "cross":
            stroke([(250, 50), (250, 300)], 0.8)
    return Page(
        dict(
            width=2400 * scale,
            height=1600 * scale,
            texts=texts,
            paths=paths,
            adaptive=dict(version=1, vector=True, ocr=False, words=[]),
        )
    )


class AdaptiveTest(unittest.TestCase):
    def test_recognition_scale_and_replay(self):
        for k in (0.35, 1, 3):
            s = sheet(k)
            initial = rebuild_all(s, [])
            g, attempts = review(s, initial)
            self.assertEqual((g, attempts), review(s, initial))
            self.assertEqual(len(g["objects"]), 2)
            self.assertEqual(len(g["links"]), 2)
            self.assertFalse(g["delivery"])
            self.assertTrue(
                all(not e["flow"] and e["paths"] == ["geo-0003"] for e in g["links"])
            )
            data, _ = inspect_object(s, g, "E1")
            self.assertEqual(data["evidence"]["topology"], "adjacent")
            self.assertTrue(Desk(s, g).audit()["limits"])

    def test_reject_unproven_connections(self):
        for fault in ("missing", "dash", "gap", "branch", "thin", "signal"):
            with self.subTest(fault=fault):
                s = sheet(fault=fault)
                g, _ = review(s, rebuild_all(s, []))
                self.assertEqual(len(g["objects"]), 2)
                self.assertFalse(g["links"])
                self.assertFalse(any(o["ports"] for o in g["objects"]))

    def test_unsplit_crossing(self):
        s = sheet(fault="cross")
        self.assertEqual([v["id"] for v in s.recognition["contacts"]], ["geo-0003"])

    def test_occupied_outline(self):
        s = sheet()
        occupied = dict(s.recognition["bodies"][0], kind="panel")
        attempts = []
        objects = merge(s, rebuild_all(s, [occupied]), attempts)
        self.assertEqual([o["kind"] for o in objects], ["panel", "filter"])
        self.assertFalse(any(o["ports"] for o in objects))
        self.assertFalse(attempts[0]["kept"])

    def test_ocr_coordinates(self):
        row = "5\t1\t1\t1\t1\t1\t20\t10\t40\t20\t69.2\tAC-9"
        self.assertEqual(words(row, 2, 400, True)[0]["bbox"], [185, 10, 195, 30])
        self.assertEqual(words(row, 2, 400, False)[0]["bbox"], [10, 5, 30, 15])

    def test_page_without_paths(self):
        import pymupdf
        from convert import convert
        from vision import read

        with TemporaryDirectory() as d:
            root = Path(d)
            with pymupdf.open() as doc:
                doc.new_page()
                doc.save(root / "blank.pdf")
            g = convert(root / "blank.pdf", 1, root, adaptive=True)
            self.assertFalse(g["objects"] or g["links"] or g["delivery"])
            self.assertEqual(
                read(root / "recognition.json")["status"], "noVectorGeometry"
            )


if __name__ == "__main__":
    unittest.main()
