"""位号页面的剩余项工具、收编操作和拒绝记录的用例。不需要模型服务和 Rsvg。"""

import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from pid_mcp import TOOLS, Workspace, page_tools  # noqa: E402
from rejections import kind, reason, summary  # noqa: E402
from tag_objects import build  # noqa: E402
from test_tag_objects import pen, plant, word  # noqa: E402
from vision import read, save  # noqa: E402

OPEN = []


def tearDownModule():
    for image in OPEN:
        image.close()


class Fake(Workspace):
    count = 0

    def render(self, box):
        Fake.count += 1
        buf = BytesIO()
        Image.new("RGB", (8, 8), (Fake.count % 255, Fake.count // 255, 0)).save(
            buf, format="PNG"
        )
        return buf.getvalue()

    def export(self):
        pass


def sheet():
    """示例装置另加一台没有任何文字的泵、一个离得很远的名称和一条仪表引线。"""
    raw = plant()
    for p in raw["paths"]:
        p["id"] = p["id"]
    raw["paths"] = [p for p in raw["paths"] if p["id"] not in ("geo-0010", "geo-0011")]
    raw["paths"] += [
        pen(20, "M40 200 L100 200"),
        pen(21, "M100 192 C108 192 116 196 116 200 C116 204 108 208 100 208 Z", 0.5),
        pen(22, "M116 200 L300 200"),
        pen(23, "M300 200 L300 300"),
        # 仪表框到阀的细引线。
        pen(24, "M100 76 L85 96", 0.2),
    ]
    raw["texts"] += [word(20, "Booster", 400, 50, 30)]
    raw.update(sha256="x", page=1, source="t.pdf", units="pt", origin="top-left")
    return raw


def workspace(tmp, raw=None):
    raw = raw or sheet()
    graph = build(raw)
    raw["tagged"] = dict(lines=graph.pop("lines"))
    root = Path(tmp)
    save(root / "raw-paths.json", raw)
    save(root / "start.json", dict(graph, source={"page": 1}))
    Image.new("RGB", (600, 400), "white").save(root / "source.png")
    w = Fake(root)
    OPEN.append(w.image)
    return w


def deliver(w):
    usage = dict(prompt_tokens_details=dict(multimodal_tokens=dict(image=5)))
    save(
        w.root / "requests.json",
        [dict(image=r["image"], usage=usage) for r in w.history if r.get("image")],
    )


def names(g):
    return {o["id"]: o["tag"] or o["name"] or o["kind"] for o in g["objects"]}


class Leftovers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_session_keeps_the_tag_graph(self):
        w = workspace(self.tmp.name)
        start = read(w.root / "start.json")
        self.assertEqual(
            sorted((x["src"], x["dst"]) for x in start["links"]),
            sorted((x["src"], x["dst"]) for x in w.d.g["links"]),
        )
        self.assertEqual(len(w.d.g["links"]), 3)

    def test_tool_is_offered_only_on_tagged_pages(self):
        self.assertIn("leftovers", page_tools(dict(tagged=dict(lines=[])), TOOLS))
        self.assertNotIn("leftovers", page_tools({}, TOOLS))
        self.assertNotIn("leftovers", page_tools(dict(adaptive={}), TOOLS))

    def test_lists_unnamed_shapes_loose_labels_and_leads(self):
        w = workspace(self.tmp.name)
        rows = w.call("leftovers", dict(why="看剩余"))[0]["result"]
        self.assertEqual(len(rows["groups"]), 1)
        group = rows["groups"][0]
        self.assertEqual(group["pens"], [21])
        self.assertEqual(len(group["ports"]), 2)
        self.assertTrue(group["inline"])
        self.assertEqual([r["text"] for r in rows["labels"]], ["Booster"])
        self.assertEqual(len(rows["signals"]), 1)
        self.assertEqual(rows["signals"][0]["instrumentTag"], "FI-101")
        self.assertEqual(rows["signals"][0]["toTags"], ["V-101"])

    def test_adopt_needs_the_list_first(self):
        w = workspace(self.tmp.name)
        op = dict(kind="adopt", group=1, **{"as": "pump"}, unnamed=True)
        state, _ = w.call("draft", dict(ops=[op], why="收泵"))
        self.assertIn("leftovers", state["result"]["results"][0])
        self.assertFalse(state["result"]["draft"])

    def test_adopted_shape_joins_the_graph_and_replaces_the_bridge(self):
        w = workspace(self.tmp.name)
        w.call("leftovers", dict(why="看剩余"))
        op = dict(kind="adopt", group=1, **{"as": "pump"}, unnamed=True)
        state, picture = w.call("draft", dict(ops=[op], why="图上是泵的符号"))
        self.assertEqual(state["result"]["results"], ["试装"])
        self.assertTrue(picture)
        deliver(w)
        state, _ = w.call("decide", dict(choice="commit", why="保留"))
        self.assertNotIn("rejected", str(state["result"]))
        pump = next(o for o in w.d.g["objects"] if o["kind"] == "pump")
        self.assertEqual(pump["paths"], ["geo-0021"])
        self.assertEqual(pump["nameBasis"], "图上无文字")
        self.assertEqual(pump["source"], "会话")
        self.assertEqual(
            sorted(p["point"] for p in pump["ports"]), [[100.0, 200.0], [116.0, 200.0]]
        )
        rows = w.call("leftovers", dict(why="再看"))[0]["result"]
        self.assertEqual(rows["groups"], [])

    def test_far_label_is_rejected_with_the_measured_distance(self):
        w = workspace(self.tmp.name)
        w.call("leftovers", dict(why="看剩余"))
        op = dict(kind="adopt", group=1, **{"as": "pump"}, label=1)
        state, _ = w.call("draft", dict(ops=[op], why="试名称"))
        text = state["result"]["results"][0]
        self.assertIn("个字高", text)
        self.assertRegex(text, r"\d+\.\d 个字高，超过 6")

    def test_near_label_names_the_shape(self):
        raw = sheet()
        for t in raw["texts"]:
            if t["text"] == "Booster":
                # 离泵三个多字高：程序不敢归，模型看图后可以归。
                t["bbox"] = [100, 228, 130, 234]
        w = workspace(self.tmp.name, raw)
        w.call("leftovers", dict(why="看剩余"))
        op = dict(kind="adopt", group=1, **{"as": "pump"}, label=1)
        state, _ = w.call("draft", dict(ops=[op], why="名称在泵下方"))
        self.assertEqual(state["result"]["results"], ["试装"])
        pump = next(o for o in w.d.draft["objects"] if o["kind"] == "pump")
        self.assertEqual((pump["name"], pump["nameBasis"]), ("Booster", "邻近文字"))

    def test_kind_must_fit_the_ports(self):
        raw = sheet()
        raw["paths"] = [p for p in raw["paths"] if p["id"] != "geo-0022"]
        raw["paths"].append(pen(22, "M116 200 L120 200"))
        w = workspace(self.tmp.name, raw)
        rows = w.call("leftovers", dict(why="看剩余"))[0]["result"]
        if rows["groups"]:
            op = dict(kind="adopt", group=1, **{"as": "nonsense"}, unnamed=True)
            state, _ = w.call("draft", dict(ops=[op], why="试"))
            self.assertIn("as 须为", state["result"]["results"][0])

    def test_signal_is_recorded_on_the_instrument(self):
        w = workspace(self.tmp.name)
        rows = w.call("leftovers", dict(why="看剩余"))[0]["result"]
        op = dict(kind="signal", item=rows["signals"][0]["signal"])
        state, _ = w.call("draft", dict(ops=[op], why="引线接到阀"))
        self.assertEqual(state["result"]["results"], ["试装"])
        links = w.d.draft["instrumentLinks"]
        self.assertEqual(len(links), 1)
        self.assertEqual(names(w.d.draft)[links[0]["src"]], "FI-101")
        self.assertEqual(names(w.d.draft)[links[0]["dst"]], "V-101")
        self.assertEqual(links[0]["paths"], ["geo-0024"])


class Rejections(unittest.TestCase):
    def test_reason_merges_numbers_and_names(self):
        a = reason("文字离图形 64.9 个字高，超过 6 个字高")
        b = reason("文字离图形 7.2 个字高，超过 6 个字高")
        self.assertEqual(a, b)
        self.assertEqual(reason("原笔 12, 13, 14 重复"), reason("原笔 7, 9 重复"))
        self.assertEqual(reason("对象 geo-0012 不存在"), reason("对象 geo-0400 不存在"))

    def test_kind_separates_procedure_from_evidence(self):
        self.assertEqual(kind("请先用 leftovers 查看剩余项"), "流程")
        self.assertEqual(kind("缺少参数或编号不存在：item"), "参数")
        self.assertEqual(kind("工具内部错误，本次未执行"), "内部错误")
        self.assertEqual(kind("所选直笔与泵壳未在单一管口实接"), "证据")

    def test_summary_counts_repeats_and_later_success(self):
        op = dict(kind="build", pens="3-5", tag="P-1")
        other = dict(kind="build", pens="3-6", tag="P-1")
        history = [
            dict(tool="draft", args=dict(ops=[op], why="a"), result=dict(results=["外壳没有闭合"])),
            dict(tool="draft", args=dict(ops=[op], why="b"), result=dict(results=["外壳没有闭合"])),
            dict(tool="zoom", args=dict(rect=[0, 0, 1, 1], why="c"), result=dict(rejected="窗口过小或比例不合适")),
            dict(tool="draft", args=dict(ops=[other], why="d"), result=dict(results=["试装"])),
        ]
        s = summary(history)
        self.assertEqual((s["calls"], s["rejectedCalls"], s["rejectedOps"]), (4, 1, 2))
        top = s["reasons"][0]
        self.assertEqual((top["reason"], top["count"], top["repeats"]), ("外壳没有闭合", 2, 1))
        self.assertEqual(top["resolved"], 2)
        self.assertEqual(s["evidence"]["total"], 3)
        self.assertEqual(s["repeatedUnchanged"], 1)
        self.assertEqual(s["longestRejectedStreak"], 1)

    def test_session_writes_a_side_log_without_touching_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = workspace(tmp)
            op = dict(kind="adopt", group=1, **{"as": "pump"}, unnamed=True)
            w.call("draft", dict(ops=[op], why="收泵"))
            log = read(w.root / "rejections.json")
            self.assertEqual(log["rejectedOps"], 1)
            self.assertEqual(log["reasons"][0]["kind"], "流程")
            self.assertNotIn("rejection", read(w.root / "history.json")[0])

    def test_cli_merges_sessions(self):
        import rejections as cli_module  # noqa: F401
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "rejections_cli", ROOT / "scripts" / "rejections.py"
        )
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        row = dict(tool="zoom", args=dict(why="c"), result=dict(rejected="窗口过小或比例不合适"))
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a", "b"):
                (Path(tmp) / name).mkdir()
                save(Path(tmp) / name / "history.json", [row, row])
            report = cli.collect([Path(tmp)])
        self.assertEqual(report["sessions"], 2)
        self.assertEqual(report["totals"]["rejectedCalls"], 4)
        self.assertEqual(report["reasons"][0]["count"], 4)
        self.assertEqual(report["reasons"][0]["repeats"], 2)


if __name__ == "__main__":
    unittest.main()
