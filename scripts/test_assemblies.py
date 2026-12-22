"""不依赖项目图纸，验证立式泵选笔、流向和设备归属。"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from native_assembly import detect
from outline_objects import create
from header_network import band_arrows, gap_symbol
from unlayered import direct


def equipment():
    s = SimpleNamespace(
        box=[0, 0, 1500, 1000],
        paths={},
        words={},
        raw={"adaptive": {"assemblies": True}},
    )

    def pen(k, pts, layer="parts"):
        xs, ys = zip(*pts)
        s.paths[k] = dict(
            id=f"geo-{k:04d}",
            bbox=[min(xs), min(ys), max(xs), max(ys)],
            layer=layer,
            strokeWidth=0.5,
            dash=[],
            fill="none",
            commands="M" + " L".join(f"{x} {y}" for x, y in pts),
        )

    pen(1, [(300, 500), (360, 500), (360, 620), (300, 620), (300, 500)])
    pen(2, [(350, 460), (350, 450), (340, 450), (340, 440), (320, 440), (320, 500)])
    pen(3, [(340, 500), (340, 460), (350, 460)])
    pen(4, [(240, 590), (300, 590)], "local-water")
    pen(5, [(350, 455), (440, 455)], "local-water")
    for i, text in enumerate(["P-801", "PUMP", "(FUTURE)"]):
        s.words[i] = dict(
            id=f"word-{i}", text=text, bbox=[220, 445 + 15 * i, 265, 458 + 15 * i]
        )
    return s


class AssemblyTests(unittest.TestCase):
    def test_pump(self):
        s = equipment()
        o = detect(s)[0][0]
        self.assertEqual(set(o["paths"]), {"geo-0001", "geo-0002", "geo-0003"})
        self.assertEqual(o["tag"], "P-801")
        self.assertTrue(o["evidence"]["future"])
        self.assertEqual(o["evidence"]["faces"], [(300, 590), (350, 455)])

    def test_missing_evidence(self):
        for k in range(1, 6):
            s = equipment()
            del s.paths[k]
            self.assertFalse(detect(s)[0])

    def test_ambiguity(self):
        s = equipment()
        s.words[6] = dict(s.words[0], text="P-802")
        self.assertFalse(detect(s)[0])
        s = equipment()
        s.paths[5]["layer"] = "control-signal"
        self.assertFalse(detect(s)[0])

    def test_agent_raw_choice(self):
        s = equipment()
        g = {"objects": []}
        op = dict(pens="1,2", type="pump")
        self.assertEqual(create(s, g, op, {1, 2}, set())["source"], "Agent")
        for spec, seen, used in [
            ("1", {1}, set()),
            ("1,2", {1}, set()),
            ("1,2", {1, 2}, {3}),
            ("1,1", {1}, set()),
            ("2,1", {1, 2}, set()),
        ]:
            with self.assertRaises(ValueError):
                create(s, g, dict(op, pens=spec), seen, used)

    def test_no_gap_filling(self):
        self.assertIsNone(gap_symbol(equipment(), (52, 190), (65, 190), 0.4))

    def test_band_arrow(self):
        bands = [
            dict(
                id=str(y),
                bbox=[10, min(y, 20), 20, max(y, 20)],
                commands=f"M10 20 L20 20 L17 {y} L10 {y} Z",
            )
            for y in (19, 21)
        ]
        edge = dict(a=(0, 20), b=(50, 20))
        self.assertEqual(list(band_arrows(bands, edge, 0.5)), [(1, ["19", "21"])])
        self.assertFalse(list(band_arrows(bands[:1], edge, 0.5)))
        with self.assertRaises(ValueError):
            direct([dict(edge, markers=["19", "21"], sign=1)], (50, 20), (0, 20))
