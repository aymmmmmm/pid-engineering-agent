"""会话运行时的回归用例：网关重试与收尾、草稿状态、测量编号和工具开放范围。

不需要模型服务和 Rsvg，视图用占位图片代替。
"""

import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path

from PIL import Image

sys.path[:0] = [
    str(Path(__file__).resolve().parents[1] / "src"),
    str(Path(__file__).resolve().parent),
]

import dsh_transport as transport
from pid_mcp import (
    ADAPTIVE_TOOLS,
    TAG_TOOLS,
    TOOLS,
    TOPOLOGY_TOOLS,
    Workspace,
    page_tools,
)
from test_discovery import OP, bench
from vision import save

SPAN = dict(OP, kind="glyphSpan")
OPEN = []


def tearDownModule():
    for image in OPEN:
        image.close()


class Fake(Workspace):
    """每次返回不同的占位视图，摘要与真实渲染一样逐张变化。"""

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


def workspace(tmp, **options):
    b = bench()
    root = Path(tmp)
    raw = b.s.raw.copy()
    raw["paths"] = list(b.s.paths.values())
    save(root / "raw-paths.json", raw)
    save(root / "start.json", dict(b.g, source={"page": 1}))
    Image.new("RGB", (1500, 540), "white").save(root / "source.png")
    w = Fake(root, **options)
    OPEN.append(w.image)
    for i, y in [(1, 39), (2, 52.5)]:
        w.s.words[i] = dict(id=f"word-{i}", text="o", bbox=[48, y, 52, y + 4.5])
    w.call("survey", dict(zone="NW", why="读原笔", min_length=0))
    return w


def deliver(w):
    usage = dict(prompt_tokens_details=dict(multimodal_tokens=dict(image=5)))
    save(
        w.root / "requests.json",
        [dict(image=r["image"], usage=usage) for r in w.history if r.get("image")],
    )


def reply(tool=None, args='{"why": "x"}', finish="stop", text=""):
    message = dict(content=text)
    if tool:
        message["tool_calls"] = [
            dict(
                id="c1",
                type="function",
                function=dict(name="mcp__pid__" + tool, arguments=args),
            )
        ]
    return dict(
        model=transport.MODEL,
        choices=[dict(finish_reason=finish, message=message)],
        usage=dict(prompt_tokens=1, completion_tokens=1, total_tokens=2),
    )


BODY = dict(
    messages=[dict(role="user", content="go")],
    tools=[
        dict(name="mcp__pid__" + n, description="", input_schema={}) for n in TOOLS
    ],
)


def gateway(root, replies, budget=40, used=0):
    g = transport.Gateway(root, "http://model.invalid/v1", TOOLS, budget, 1000)
    g.pause = 0
    g.log = [dict(step=i, image=None) for i in range(used)]
    g.sent = []
    queue = list(replies)

    def ask(raw, timeout):
        import json

        g.sent.append(json.loads(raw))
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    g.ask = ask
    forward = g.forward

    def quiet(body):
        with redirect_stdout(StringIO()):
            return forward(body)

    g.forward = quiet
    return g


def stop_reason(chunks):
    return [c[1]["delta"]["stop_reason"] for c in chunks if c[0] == "message_delta"]


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def state(self, zones, pending, trace, measure):
        save(
            self.root / "state.json",
            dict(
                version=1,
                pendingDraft=pending,
                zonesToInspect=zones,
                traceRequired=trace,
                measureRequired=measure,
                freeMarks={},
            ),
        )
        save(
            self.root / "history.json",
            [dict(tool="draft", args={}, result=dict(draft=True), version=1)],
        )

    def offered(self, left, budget=40):
        g = gateway(self.root, [reply("decide")] * 3, budget, budget - left)
        try:
            g.forward(BODY)
        except Exception:
            pass
        return {t["function"]["name"][10:] for t in g.sent[0].get("tools", [])}

    def test_closing_reply_after_submit_is_local_and_free(self):
        save(self.root / "submitted.json", {})
        g = gateway(self.root, [], budget=5, used=5)
        g.deadline = 0
        chunks = g.forward(BODY)
        self.assertEqual(stop_reason(chunks), ["end_turn"])
        self.assertEqual((g.sent, len(g.log), g.error), ([], 5, None))

    def test_transient_failures_are_retried_without_charge(self):
        busy = urllib.error.HTTPError("u", 503, "busy", {}, None)
        g = gateway(self.root, [busy, TimeoutError(), reply("overview")])
        self.assertEqual(stop_reason(g.forward(BODY)), ["tool_use"])
        self.assertEqual(len(g.sent), 3)
        self.assertEqual([r["step"] for r in g.log], [0])
        self.assertTrue((self.root / "reply-00.json").exists())
        self.assertEqual(len(g.retries), 2)
        # 原样重发，不改提示。
        self.assertEqual(g.sent[0], g.sent[2])

    def test_unusable_replies_get_a_corrective_note(self):
        g = gateway(
            self.root,
            [
                reply("overview", finish="length"),
                reply("overview", args='{"why": "x"'),
                reply("overview"),
            ],
        )
        g.forward(BODY)
        self.assertEqual(len(g.log), 1)
        self.assertNotIn("上次答复未执行", g.sent[0]["messages"][-1]["content"])
        self.assertIn("上次答复未执行", g.sent[1]["messages"][-1]["content"])

    def test_text_only_reply_is_asked_again(self):
        g = gateway(self.root, [reply(text="先看图"), reply("overview")])
        self.assertEqual(stop_reason(g.forward(BODY)), ["tool_use"])

    def test_persistent_failure_still_stops_and_is_not_logged(self):
        busy = urllib.error.HTTPError("u", 503, "busy", {}, None)
        g = gateway(self.root, [busy] * transport.ATTEMPTS)
        with self.assertRaises(transport.Unusable):
            g.forward(BODY)
        self.assertEqual(g.log, [])
        denied = urllib.error.HTTPError("u", 401, "no", {}, None)
        g = gateway(self.root, [denied, reply("overview")])
        with self.assertRaises(urllib.error.HTTPError):
            g.forward(BODY)
        self.assertEqual(len(g.sent), 1)

    def test_pending_draft_leaves_room_to_review_and_submit(self):
        left = 40
        self.state([], True, False, False)
        while self.offered(left) != {"decide"}:
            left -= 1
        left -= 1  # 保留草稿
        self.state(["NW", "NE", "SW", "SE"], False, True, True)
        for expect in ["inspect"] * 4 + ["trace", "measure"]:
            self.assertIn(expect, self.offered(left))
            left -= 1
        self.state([], False, False, False)
        self.assertGreaterEqual(left, 1)
        self.assertEqual(self.offered(min(left, 2)), {"submit"})

    def test_views_of_different_windows_are_not_a_repeat(self):
        def rows(rects):
            return [
                dict(tool="zoom", version=0, args=dict(rect=r, why="x"), result={})
                for r in rects
            ]

        apart = rows([[0, 0, 20, 20], [20, 0, 40, 20], [40, 0, 60, 20]])
        self.assertIsNone(transport.repeated_call(apart))
        same = rows([[0, 0, 20, 20]] * 2)
        self.assertEqual(transport.repeated_call(same), "mcp__pid__zoom")
        paging = [
            dict(tool="survey", version=0, args=dict(zone="NW", offset=i), result={})
            for i in (0, 160, 320)
        ]
        self.assertEqual(transport.repeated_call(paging), "mcp__pid__survey")


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_mixed_batch_keeps_a_usable_draft(self):
        w = workspace(self.tmp.name)
        state, picture = w.call(
            "draft", dict(ops=[SPAN, {"type": "pump"}, "oops"], why="试")
        )
        result = state["result"]
        self.assertTrue(result["draft"] and picture)
        self.assertEqual(result["results"][0], "试装")
        self.assertIn("kind", result["results"][1])
        self.assertIn("对象", result["results"][2])
        deliver(w)
        state, _ = w.call("decide", dict(choice="commit", why="保留"))
        self.assertNotIn("rejected", str(state["result"]))

    def test_old_sessions_replay_with_the_old_outcome(self):
        w = workspace(self.tmp.name, legacy=True)
        state, picture = w.call("draft", dict(ops=[SPAN, {"type": "pump"}], why="试"))
        self.assertEqual(state["result"], {"rejected": "'kind'"})
        self.assertTrue(state["pendingDraft"] and picture is None)
        w.call("decide", dict(choice="discard", why="弃"))
        w.call("measure", dict(why="量"))
        w.call("try_measured", dict(ids=[1], why="试"))
        w.call("decide", dict(choice="discard", why="弃"))
        self.assertEqual(w.choices, {})

    def test_log_without_fix_marker_selects_old_behaviour(self):
        w = workspace(self.tmp.name)
        self.assertFalse(w.legacy)
        save(w.root / "dsh.json", dict(submitted=True))
        for marker, expected in (({}, True), (dict(runtimeFixes=1), False)):
            save(w.root / "dsh.json", dict(submitted=True, **marker))
            again = Fake(w.root)
            OPEN.append(again.image)
            self.assertEqual(again.legacy, expected)

    def test_unexpected_error_is_recorded_and_leaves_no_draft(self):
        w = workspace(self.tmp.name)
        rows = len(w.history)

        def broken(name, args):
            w.d.draft = w.d.g
            raise RuntimeError("boom")

        w.action = broken
        state, picture = w.call("draft", dict(ops=[SPAN], why="试"))
        self.assertIn("RuntimeError", state["result"]["rejected"])
        self.assertEqual((len(w.history), state["pendingDraft"]), (rows + 1, False))

    def test_failed_build_before_its_key_is_rejected_cleanly(self):
        w = workspace(self.tmp.name)
        w.s.raw["adaptive"] = {"ownership": True}

        class Book:
            conf = {}

            def current(self):
                return {}

        w.book = Book()
        state, _ = w.call(
            "draft", dict(ops=[dict(kind="build", uses=["无此规则"], pens="6")], why="试")
        )
        # 旧代码在这里读取未赋值的 key，异常逃出工具层且不留历史。
        self.assertIsInstance(state["result"], dict)
        self.assertEqual(w.failed_builds, set())
        self.assertEqual(w.history[-1]["tool"], "draft")

    def test_stale_measurement_ids_say_what_to_do(self):
        w = workspace(self.tmp.name)
        w.call("measure", dict(why="量"))
        first, _ = w.call("try_measured", dict(ids=[1], why="试"))
        self.assertTrue(first["result"]["draft"])
        w.call("decide", dict(choice="discard", why="弃"))
        again, _ = w.call("try_measured", dict(ids=[1], why="再试"))
        self.assertIn("请先 measure", again["result"]["rejected"])
        w.call("measure", dict(why="重量"))
        third, _ = w.call("try_measured", dict(ids=[1], why="再试"))
        self.assertTrue(third["result"]["draft"])

    def test_unsupported_tools_are_withheld_and_explained(self):
        plain = page_tools({}, TOOLS)
        self.assertFalse(plain & (ADAPTIVE_TOOLS | TOPOLOGY_TOOLS))
        self.assertTrue({"overview", "survey", "draft", "submit"} <= plain)
        outlines = page_tools(dict(adaptive={}), TOOLS)
        self.assertEqual(TOOLS - outlines, TOPOLOGY_TOOLS | TAG_TOOLS)
        self.assertEqual(
            page_tools(dict(adaptive=dict(fieldSurvey=True)), TOOLS), TOOLS - TAG_TOOLS
        )
        w = workspace(self.tmp.name)
        for name in sorted(ADAPTIVE_TOOLS | TOPOLOGY_TOOLS):
            # 网关不提供的工具即使被调用，也给出可读原因。
            args = dict(why="x", rect=[0, 0, 100, 100], items=[6], trails=[[6]])
            text = w.call(name, args)[0]["result"]["rejected"]
            self.assertNotIn("'", text, name)
        text = w.call("gallery", dict(rect=[0, 0, 100, 100], why="x"))[0]["result"]
        self.assertIn("自适应", text["rejected"])
        text = w.call("inspect", dict(zone="XX", why="x"))[0]["result"]["rejected"]
        self.assertIn("XX", text)
        self.assertIn("不存在", text)

    def test_recorded_gap_closes_once_its_strokes_are_built(self):
        w = workspace(self.tmp.name)
        item = w.call("record", dict(label="圆圈段", pens="6-8", why="疑似缺线"))[0]
        self.assertEqual(len(w.open_proposals()), 1, item)
        w.call("draft", dict(ops=[SPAN], why="试"))
        deliver(w)
        w.call("decide", dict(choice="commit", why="留"))
        self.assertEqual(len(w.proposed), 1)
        self.assertEqual(w.open_proposals(), [])
        w.call("decide", dict(choice="undo", why="撤"))
        self.assertEqual(len(w.open_proposals()), 1)


if __name__ == "__main__":
    unittest.main()
