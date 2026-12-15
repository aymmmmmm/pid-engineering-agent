"""离线检查运行权限、草稿复核、提交、图像凭据和教师对照。"""

import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_discovery import bench, OP
from teacher_check import expected, fact
from dsh_transport import convert, events
from pid_mcp import Workspace
from plant import paths
from vision import save, digest
from commit_raw import marker_body


class TestDSH(unittest.TestCase):
    def workspace(self):
        b = bench()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        raw = b.s.raw.copy()
        raw["paths"] = list(b.s.paths.values())
        save(root / "raw-paths.json", raw)
        save(root / "start.json", dict(b.g, source={"page": 1}))
        from PIL import Image

        Image.new("RGB", (1500, 540), "white").save(root / "source.png")
        w = Workspace(root)
        self.addCleanup(w.image.close)
        return w

    def test_draft_must_be_seen_then_recheck(self):
        w = self.workspace()
        w.seen = {6, 7, 8}
        w.action("trace", dict(why="原版本路线"))
        w.action("draft", dict(ops=[OP], why="竖虚线"))
        commit = dict(choice="commit", why="核对")
        with self.assertRaises(ValueError):
            w.action("decide", commit)
        save(w.root / "requests.json", [dict(image=w.trial_image, usage={})])
        with self.assertRaises(ValueError):
            w.action("decide", commit)

        def receipt(h):
            return dict(
                image=h,
                usage={"prompt_tokens_details": {"multimodal_tokens": {"image": 10}}},
            )

        save(w.root / "requests.json", [receipt(w.trial_image)])
        w.action("decide", commit)
        self.assertFalse(w.d.checks)
        self.assertNotIn("review", w.d.g)
        args = dict(
            why="核查",
            routes=paths(w.d.g),
            reviews={z: "已对照" for z in w.zones},
            verdict="待核",
            remaining=["未验证信号"],
        )
        with self.assertRaises(ValueError):
            w.action("submit", args)
        w.action("zoom", dict(rect=[0, 0, 50, 50], why="局部"))
        self.assertFalse(w.views)
        for zone in w.zones:
            w.action("inspect", dict(zone=zone, why="原图"))
        save(w.root / "requests.json", [receipt(h) for h in w.views.values()])
        with self.assertRaises(ValueError):
            w.action("submit", args)
        w.action("trace", dict(why="本版路线"))
        with self.assertRaises(ValueError):
            w.action("submit", dict(args, routes=[]))
        with self.assertRaises(ValueError):
            w.action("submit", dict(args, verdict="通过", remaining=[]))
        w.action("submit", args)
        self.assertTrue(w.d.finished)

    def test_measurement_record_survives_decision(self):
        w = self.workspace()
        facts, _ = w.action("measure", dict(why="找出漏画"))
        self.assertTrue(facts["choices"])
        w.action("try_measured", dict(ids=[1], why="试装"))
        w.action("decide", dict(choice="discard", why="撤回"))
        self.assertTrue(facts["choices"])
        self.assertFalse(w.choices)

    def test_attachments_and_allowed_tools(self):
        image = dict(
            type="image",
            source=dict(
                type="base64",
                media_type="image/png",
                data=base64.b64encode(b"abc").decode(),
            ),
        )
        result = dict(
            type="tool_result",
            tool_use_id="id",
            content=[dict(type="text", text="原笔"), image],
        )
        body = dict(
            messages=[dict(role="user", content=[result])],
            tools=[dict(name=n, input_schema={}) for n in ("mcp__pid__trace", "shell")],
        )
        payload, h = convert(body, {"mcp__pid__trace"}, 5)
        self.assertEqual(h, digest(b"abc"))
        self.assertEqual(payload["messages"][0]["content"], "原笔")
        self.assertEqual(
            [t["function"]["name"] for t in payload["tools"]], ["mcp__pid__trace"]
        )
        with self.assertRaises(ValueError):
            convert(body, {"mcp__pid__submit"}, 5)
        with self.assertRaises(ValueError):
            list(
                events(
                    dict(model="unexpected", choices=[dict(finish_reason="stop")]),
                    "dsv41",
                )
            )

    def test_line_crossing_triangle(self):
        w = self.workspace()
        t = dict(bbox=[45, 30, 55, 39], commands="M45 39 L50 30 L55 39 L45 39")
        w.s.paths[9] = t
        self.assertEqual(marker_body(w.s, t), [9])

    def test_teacher_rejects_wrong_owner(self):
        reference = set(expected(dict(links=[["dash", "E4", "E5", "6-8"]])))
        obj = dict(
            kind="dash",
            paths=["geo-0006", "geo-0007", "geo-0008"],
            nodes=["geo-0004", "geo-0005"],
        )
        self.assertIn(fact(obj), reference)
        self.assertNotIn(fact(dict(obj, nodes=["geo-0003", "geo-0005"])), reference)

    def test_live_entry_uses_harness_without_direct_client(self):
        import agent

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", PID_MODEL_URL="http://unused.invalid"),
            patch.object(agent, "prepare_page", return_value=(None, bench())),
            patch("run_dsh.start_session") as start,
            patch.object(agent, "Client") as direct,
            patch(
                "sys.argv",
                ["agent.py", "page.pdf", "--live", "--out", str(Path(tmp) / "run")],
            ),
        ):
            agent.main()
            start.assert_called_once()
            direct.assert_not_called()


if __name__ == "__main__":
    unittest.main()
