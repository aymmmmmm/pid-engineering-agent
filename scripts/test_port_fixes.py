"""切向和偏心管口、细线引线、位号写法、占用检查与项目知识隔离。"""

import math
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_field_survey import sheet
from drawing_tools import rebuild_all
from ink_route import apply, body, compact, pump_labels, standalone
from ink_view import ink
from ink_control import anchors, run
from part_graph import category, geometry, labels
from port_contact import departs, hairline, nozzle_contacts
from project_book import Book, attach
from project_learning import validate_rule
from tags import compact_tag, normalize_tag
import sketch

CX, CY, R = 110, 180, 10.2


def circle():
    v = [
        (
            round(CX + R * math.cos(2 * math.pi * k / 24), 3),
            round(CY + R * math.sin(2 * math.pi * k / 24), 3),
        )
        for k in range(24)
    ]
    return v + [v[0]]


def page(extra=(), tag="P-71"):
    """圆壳泵。7 顶部切向出口，8 左侧吸入，9 右侧径向，10 偏心管嘴。"""
    s = sheet(
        [
            circle(),
            [(CX, CY - R), (200, CY - R)],
            [(40, CY), (CX - R, CY)],
            [(CX + R, CY), (CX + R + 40, CY)],
            [(CX - R * math.cos(math.pi / 6), CY - R * 0.5), (60, CY - R * 0.5)],
            *extra,
        ]
    )
    for k in (1, 2, 3, 4, 5):
        del s.paths[k]
    s.box[2] = 1192
    s.raw["adaptive"]["words"].append(dict(text=tag, bbox=[98, 192, 119, 202]))
    return s


class TestNozzle(TestCase):
    def test_tangential_top_discharge(self):
        s = page()
        g = rebuild_all(s, [])
        m = ink(s)
        # 外框中线判定差一个半径，文档记录为 10.199 对 0.701。
        self.assertAlmostEqual(m.tol, 0.701, 3)
        got = standalone(s, g, dict(item=6, out=7, tag="P-71"), set(s.paths))
        pump = got["objects"][0]
        self.assertEqual(
            pump["ports"],
            [dict(source="geo-0007", point=[CX, CY - R], direction="out")],
        )
        self.assertEqual(pump["directionBasis"], "contactOnly")

    def test_old_face_contacts_keep_their_points(self):
        s = page()
        g = rebuild_all(s, [])
        for out, point in [(8, [CX - R, CY]), (9, [CX + R, CY])]:
            got = standalone(s, g, dict(item=6, out=out, tag="P-71"), set(s.paths))
            self.assertEqual(got["objects"][0]["ports"][0]["point"], point)

    def test_off_centre_nozzle(self):
        s = page()
        got = standalone(
            s, rebuild_all(s, []), dict(item=6, out=10, tag="P-71"), set(s.paths)
        )
        x, y = got["objects"][0]["ports"][0]["point"]
        self.assertAlmostEqual(math.hypot(x - CX, y - CY), R, 2)

    def test_rejects_internal_crossing_and_detached(self):
        shell = [circle()]
        box = [CX - R, CY - R, CX + R, CY + R]
        for axis in [
            (0, CY, CX - R, CX + R),  # 弦，两端都在壳上
            (0, CY, CX - R, 160),  # 从左壁穿过壳体
            (0, CY - 3, CX - 9.75, CX + 2),  # 一端在壳上，另一端在壳内
            (1, CX, CY - R - 30, CY - R - 3),  # 未接触
            (0, CY - R - 3, CX, 200),  # 平行错开
        ]:
            self.assertEqual(nozzle_contacts(shell, box, axis, 0.7), [], axis)
        square = [[(0, 0), (20, 0), (20, 20), (0, 20), (0, 0)]]
        # 沿直边重描后伸出外框的笔不是管嘴。
        self.assertFalse(departs((10, 0), (40, 0), square, 0.5, [0, 0, 20, 20]))
        self.assertEqual(nozzle_contacts(square, [0, 0, 20, 20], (0, 0, 10, 40), 0.5), [])

    def test_control_script_shares_the_predicate(self):
        s = page()
        m = ink(s)
        pump = body(m, 6, "pump", "P-71")
        box = pump["bbox"]
        self.assertNotIn(7, set(anchors(m, box, True)))
        self.assertEqual(set(anchors(m, box, True, [6])), {7, 8, 9, 10})

    def test_part_graph_contacts(self):
        s = page()
        found = dict(geometry(s).contacts(6))
        self.assertIn(7, found)
        self.assertTrue({8, 9} <= set(found))

    def test_route_from_tangential_outlet(self):
        s = sheet(
            [
                circle(),
                [(CX, CY - R), (160, CY - R)],
                [(160, CY - R), (160, CY)],
                [(160, CY), (200, CY)],
                [(200, 175), (200, 185), (215, 175), (215, 185), (200, 175)],
                [(215, CY), (470, CY)],
            ]
        )
        for k in (1, 2, 3, 4):
            del s.paths[k]
        s.box[2] = 1500
        s.raw["adaptive"]["words"].append(dict(text="P-71", bbox=[98, 192, 119, 202]))
        op = dict(
            kind="ink", bodies=[6, 10, 5], axes=[7, 8, 9], types=["valve"], tag="P-71"
        )
        g = rebuild_all(s, [])
        got = apply(s, g, op, set(s.paths))
        self.assertEqual(len(got["delivery"]), 1)
        pump = next(o for o in got["objects"] if o["kind"] == "pump")
        self.assertEqual(pump["ports"][0]["point"], [CX, CY - R])
        self.assertEqual(run(s, g, [])["delivery"], got["delivery"])


class TestDirectionEvidence(TestCase):
    def test_hairline_lead_is_not_an_outlet(self):
        s = page([[(CX, CY - R), (CX, CY - R - 60)]])
        s.paths[11]["strokeWidth"] = 0.1
        g = rebuild_all(s, [])
        self.assertEqual(hairline(s.paths, ink(s).axes, 11), (0.1, 1.0))
        with self.assertRaisesRegex(ValueError, "线宽"):
            standalone(s, g, dict(item=6, out=11, tag="P-71"), set(s.paths))
        s.paths[11]["strokeWidth"] = 0.5
        standalone(s, g, dict(item=6, out=11, tag="P-71"), set(s.paths))
        s.paths[11]["strokeWidth"] = None
        standalone(s, g, dict(item=6, out=11, tag="P-71"), set(s.paths))


class TestTags(TestCase):
    def test_normalize(self):
        for raw in ["PMP—01200", "PMP–01200", "pmp−01200", " PMP‐01200 ", "ＰＭＰ-01200"]:
            self.assertEqual(normalize_tag(raw), "PMP-01200")
            self.assertEqual(compact(raw), "PMP01200")
        self.assertEqual(compact_tag("P 71"), "P71")
        for bad in [71, None, ["P-71"]]:
            with self.assertRaises(ValueError):
                compact(bad)

    def test_dash_variants_are_stored_once(self):
        s = page(tag="P—71")
        g = rebuild_all(s, [])
        got = standalone(s, g, dict(item=6, out=7, tag="P-71"), set(s.paths))
        pump = got["objects"][0]
        self.assertEqual((pump["tag"], pump["name"]), ("P-71", "P—71"))
        made = sketch.make(ink(s), dict(item=6, type="pump", tag="P–71"))
        self.assertEqual((made["tag"], made["name"]), ("P-71", "P—71"))

    def test_non_string_tag_is_a_readable_rejection(self):
        s = page()
        g = rebuild_all(s, [])
        for bad in [71, ["P-71"], None]:
            with self.assertRaises(ValueError):
                standalone(s, g, dict(item=6, out=7, tag=bad), set(s.paths))
        for bad in [71, ["P-71"]]:
            with self.assertRaises(ValueError):
                sketch.make(ink(s), dict(item=6, type="pump", tag=bad))

    def test_pump_prefixes(self):
        s = page(tag="PPC-6100")
        self.assertIn("PPC6100", pump_labels(ink(s), [100, 170, 120, 190]))
        self.assertEqual(category("PPC-6100"), "pump")
        self.assertEqual(category("PMP—01200"), "pump")
        self.assertEqual(category("PIT-101"), "instrument")
        self.assertEqual(category("PSV-12"), "valve")
        s.words = {1: dict(id="word-1", text="PMP—01200", bbox=[0, 0, 30, 8])}
        self.assertEqual([t for t, _, _ in labels(s)], ["PMP-01200"])

    def test_fitting_without_faces(self):
        from mapped_route import fitting

        m = SimpleNamespace(eps=0.5, ink={1: [(0, 0), (10, 0)]})
        with self.assertRaisesRegex(ValueError, "端面"):
            fitting(m, (0, 0), (10, 0), [1])


class TestOccupancy(TestCase):
    def test_port_stroke_and_tag_are_checked(self):
        s = page([circle_at(300), [(300, CY - R), (390, CY - R)]])
        s.raw["adaptive"]["words"].append(dict(text="P 71", bbox=[288, 192, 309, 202]))
        g = rebuild_all(s, [])
        first = standalone(s, g, dict(item=6, out=7, tag="P-71"), set(s.paths))
        # 另一台泵的文字只差一个空格，按统一写法是同一个位号。
        with self.assertRaisesRegex(ValueError, "占用"):
            standalone(s, first, dict(item=11, out=12, tag="P 71"), set(s.paths))

    def test_linked_shell_is_refused(self):
        s = page()
        g = rebuild_all(s, [])
        g = dict(g, links=[dict(src="x", dst="y", paths=["geo-0006"])])
        with self.assertRaisesRegex(ValueError, "连接"):
            standalone(s, g, dict(item=6, out=7, tag="P-71"), set(s.paths))


def circle_at(x):
    return [(a - CX + x, b) for a, b in circle()]


class TestKnowledgeIsolation(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        self.book = self.p / "album.pdf"
        with fitz.open() as d:
            for text in ["P&ID LEGEND P-101", "P-101 P-102", "P-103"]:
                d.new_page().insert_text((60, 60), text)
            d.save(self.book)
        self.step = dict(
            tool="plate",
            args=dict(rect=[0, 0, 100, 100]),
            result=dict(page=2, legendText=True),
            image="a",
        )
        self.row = dict(name="泵", rule="原图中的外框", state="推断", steps=[1])

    def session(self, name, target, prior=None):
        root = self.p / name
        root.mkdir()
        attach(root, self.book, target, self.book, target, prior)
        return root

    def test_target_session_knowledge_cannot_be_reimported(self):
        root = self.session("run", 2)
        Book(root).learn([self.row], [self.step], {"a"})
        for target in (1, 2, 3):
            with self.assertRaisesRegex(ValueError, "隔离来源"):
                self.session(f"again-{target}", target, root / "knowledge.json")

    def test_marker_must_be_single_and_unconsumed(self):
        from vision import read, save

        root = self.session("run", 2)
        book = Book(root)
        book.learn([dict(self.row, steps=[1])], [self.step], {"a"})
        base = read(root / "knowledge.json")
        cases = {
            "both": dict(base, heldOut=3, validation=3, previousBook="x"),
            "consumed": dict(base, heldOut=3, learnedWithout=3),
            "target": dict(base, heldOut=2),
        }
        for name, memory in cases.items():
            file = self.p / f"{name}.json"
            save(file, memory)
            with self.assertRaises(ValueError, msg=name):
                self.session(name, memory["heldOut"], file)

    def test_legend_text_defaults_to_absent(self):
        viewed = {1: dict(result=dict(page=1))}
        refs = [dict(tool="plate", step=1)]
        with self.assertRaisesRegex(ValueError, "图例"):
            validate_rule("泵的外框", "图例", refs, viewed)
        viewed[1]["result"]["legendText"] = True
        validate_rule("泵的外框", "图例", refs, viewed)
