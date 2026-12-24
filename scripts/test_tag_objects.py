"""位号驱动识别和回归指纹的用例。全部使用现场构造的笔画和现场生成的图。"""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from tag_objects import build, recognise  # noqa: E402


def pen(n, d, width=1.0, fill="none", stroke="rgb(0%, 0%, 0%)", dash=None):
    return dict(
        id=f"geo-{n:04d}",
        kind="path",
        commands=d,
        strokeWidth=width,
        fill=fill,
        stroke=stroke,
        dash=dash or [],
        bbox=[0, 0, 0, 0],
    )


def word(n, text, x, y, w, h=6):
    return dict(id=f"word-{n}", text=text, bbox=[x, y, x + w, y + h], source="PDF text")


BLACK = "rgb(0%, 0%, 0%)"


def sheet(paths, words):
    return dict(width=600, height=400, paths=paths, texts=words)


def plant():
    """来料箭头、带位号的阀、带位号的容器、去向箭头，另有一个上下两行字的仪表框。"""
    paths = [
        pen(1, "M10 95 L30 95 L40 100 L30 105 L10 105 Z", 0.3),
        pen(2, "M40 100 L80 100"),
        pen(3, "M80 96 L80 104 L90 96 L90 104 Z", 0.3),
        pen(4, "M90 100 L134 100"),
        pen(5, "M134 97 L134 103 L140 100 Z", None, BLACK, "none"),
        pen(6, "M140 80 L180 80 C185 90 185 110 180 120 L140 120 Z", 0.5),
        pen(7, "M185 100 L230 100"),
        pen(8, "M230 95 L250 95 L260 100 L250 105 L230 105 Z", 0.3),
        pen(9, "M94 58 L114 58 L114 76 L94 76 Z", 0.5),
        # 页面上其余的管线，使管线画法占到足够的长度。
        pen(10, "M40 200 L300 200"),
        pen(11, "M300 200 L300 300"),
    ]
    words = [
        word(1, "FEED", 12, 97, 14),
        word(2, "V-101", 78, 106, 16),
        word(3, "T-200", 150, 97, 18),
        word(4, "OUT", 232, 97, 12),
        word(5, "FI", 100, 60, 8),
        word(6, "101", 98, 68, 12),
    ]
    return sheet(paths, words)


class TagObjects(unittest.TestCase):
    def test_objects_come_from_tags(self):
        graph = build(plant())
        found = {o["tag"] or o["name"]: o for o in graph["objects"]}
        self.assertEqual(set(found), {"FEED", "OUT", "V-101", "T-200", "FI-101"})
        self.assertEqual(found["V-101"]["kind"], "valve")
        self.assertEqual(found["T-200"]["kind"], "tank")
        self.assertEqual(found["T-200"]["kindBasis"], "位号前缀默认表")
        self.assertEqual(found["FI-101"]["kind"], "instrument")
        self.assertEqual(found["FEED"]["role"], "in")
        self.assertEqual(found["OUT"]["role"], "out")
        self.assertTrue(all(o["source"] == "位号" for o in graph["objects"]))

    def test_links_follow_strokes_and_arrowheads(self):
        graph = build(plant())
        name = {o["id"]: o["tag"] or o["name"] for o in graph["objects"]}
        links = {(name[x["src"]], name[x["dst"]]): x for x in graph["links"]}
        self.assertEqual(
            {frozenset(k) for k in links},
            {
                frozenset(("FEED", "V-101")),
                frozenset(("V-101", "T-200")),
                frozenset(("T-200", "OUT")),
            },
        )
        # 实心三角给出流向，连接记下经过的原笔。
        self.assertIn(("V-101", "T-200"), links)
        self.assertTrue(links[("V-101", "T-200")]["flow"])
        self.assertEqual(links[("V-101", "T-200")]["paths"], ["geo-0004", "geo-0005"])

    def test_ports_record_the_stroke_they_come_from(self):
        graph = build(plant())
        valve = next(o for o in graph["objects"] if o["tag"] == "V-101")
        self.assertEqual(
            sorted((p["point"], p["source"]) for p in valve["ports"]),
            [([80.0, 100.0], "geo-0002"), ([90.0, 100.0], "geo-0004")],
        )

    def test_same_drawing_at_another_scale(self):
        raw = plant()
        from page_scale import scaled

        big = build(scaled(raw, 3.0))
        self.assertEqual(
            sorted(o["tag"] or o["name"] for o in big["objects"]),
            sorted(o["tag"] or o["name"] for o in build(raw)["objects"]),
        )
        self.assertEqual(len(big["links"]), 3)

    def test_pipe_drawn_through_a_valve_is_cut_there(self):
        paths = [
            pen(1, "M20 100 L200 100"),
            pen(2, "M100 96 L100 104 L110 96 L110 104 Z", 0.3),
            pen(3, "M105 100 L105 88", 0.3),
            pen(4, "M10 95 L20 100 L10 105 L0 105 L0 95 Z", 0.3),
            pen(5, "M200 95 L215 95 L222 100 L215 105 L200 105 Z", 0.3),
        ]
        words = [
            word(1, "PV", 96, 108, 8),
            word(2, "12.01", 105, 108, 14),
            word(3, "A", 3, 97, 4),
            word(4, "B", 204, 97, 4),
        ]
        graph = build(sheet(paths, words))
        valve = next(o for o in graph["objects"] if o["tag"] == "PV12.01")
        self.assertEqual(valve["kind"], "valve")
        self.assertEqual(
            sorted(p["point"] for p in valve["ports"]), [[100.0, 100.0], [110.0, 100.0]]
        )
        name = {o["id"]: o["tag"] or o["name"] for o in graph["objects"]}
        self.assertEqual(
            {frozenset((name[x["src"]], name[x["dst"]])) for x in graph["links"]},
            {frozenset(("A", "PV12.01")), frozenset(("PV12.01", "B"))},
        )

    def test_untagged_inline_symbol_does_not_break_the_line(self):
        raw = plant()
        raw["texts"] = [t for t in raw["texts"] if t["text"] != "V-101"]
        graph = build(raw)
        name = {o["id"]: o["tag"] or o["name"] for o in graph["objects"]}
        self.assertNotIn("V-101", name.values())
        self.assertIn(
            frozenset(("FEED", "T-200")),
            {frozenset((name[x["src"]], name[x["dst"]])) for x in graph["links"]},
        )
        self.assertEqual(len(graph["anonymous"]), 1)

    def test_pipe_corner_on_a_body_outline_is_not_a_nozzle(self):
        raw = plant()
        raw["paths"] += [pen(12, "M100 120 L140 120"), pen(13, "M140 120 L140 160")]
        tank = next(o for o in build(raw)["objects"] if o["tag"] == "T-200")
        self.assertNotIn([140.0, 120.0], [p["point"] for p in tank["ports"]])

    def test_nothing_without_tags(self):
        raw = plant()
        raw["texts"] = []
        self.assertEqual(recognise(raw), ([], [], []))
        self.assertIsNone(build(raw))


class Fingerprint(unittest.TestCase):
    def test_run_and_diff(self):
        from test_page_scale import create

        tool = [sys.executable, str(ROOT / "scripts" / "fingerprint.py")]
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "a").mkdir()
            (folder / "b").mkdir()
            create(folder / "a" / "one.pdf")
            create(folder / "b" / "one.pdf", pipe=0.2)
            for name in "ab":
                done = subprocess.run(
                    [*tool, "run", str(folder / name), "--out", str(folder / f"{name}.tsv")],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(done.returncode, 0, done.stderr)
            rows = (folder / "a.tsv").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 3)
            first = dict(zip(rows[0].split("\t"), rows[1].split("\t")))
            self.assertEqual(
                [first[k] for k in ("page", "mode", "objects", "links", "delivery")],
                ["1", "default", "2", "1", "1"],
            )
            self.assertTrue(rows[2].startswith("TOTAL\t1 files"))
            same = subprocess.run(
                [*tool, "diff", str(folder / "a.tsv"), str(folder / "a.tsv")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(same.returncode, 0)
            self.assertIn("0 行不同", same.stdout)

    def test_diff_reports_changed_rows(self):
        from fingerprint import COLUMNS, diff

        def table(path, objects):
            row = dict.fromkeys(COLUMNS, "")
            row.update(sha256="abc", file="x.pdf", page="1", mode="default")
            row.update(objects=str(objects), objectsDigest=f"d{objects}")
            path.write_text(
                "\t".join(COLUMNS) + "\n" + "\t".join(row[k] for k in COLUMNS) + "\n",
                encoding="utf-8",
            )

        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder) / "a.tsv", Path(folder) / "b.tsv"
            table(a, 2)
            table(b, 3)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = diff(type("Args", (), dict(before=a, after=b)))
            self.assertEqual(code, 1)
            self.assertIn("objects 2→3", out.getvalue())


if __name__ == "__main__":
    unittest.main()
