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

    def glyph_case(self):
        w = self.workspace()
        for i, y in [(1, 39), (2, 52.5)]:
            w.s.words[i] = dict(id=f"word-{i}", text="o", bbox=[48, y, 52, y + 4.5])
        survey, _ = w.action("survey", dict(zone="NW", why="自主核对"))
        self.assertTrue({6, 7, 8} <= set(survey["pens"]))
        self.assertNotIn("choices", survey)
        self.assertFalse(w.views)
        return w, dict(OP, kind="glyphSpan")

    def test_survey_changes_display_without_selecting_edits(self):
        w = self.workspace()
        first, _ = w.action("survey", dict(zone="NW", why="先查长笔", min_length=12))
        self.assertNotIn(6, first["pens"])
        self.assertGreater(first["unfiltered"], first["total"])
        self.assertNotIn(6, w.seen)
        data, _ = w.action("survey", dict(zone="NW", why="查短笔", min_length=8))
        self.assertIn("竖 x=", data["pens"][6])
        self.assertFalse(w.choices)
        self.assertIsNone(w.d.draft)

    def test_repeated_failed_draft_only(self):
        from dsh_transport import repeated_call

        bad = dict(tool="draft", version=1, result=dict(draft=False))
        self.assertEqual(repeated_call([bad, bad]), "mcp__pid__draft")
        self.assertIsNone(repeated_call([bad, dict(bad, result=dict(draft=True))]))

    def test_read_limit_distinguishes_revision_area_and_offset(self):
        from dsh_transport import repeated_call

        a = dict(tool="survey", args=dict(zone="NW", why="查原图", offset=0), version=1)
        b = dict(a, args=dict(a["args"], why="再查"))
        self.assertEqual(repeated_call([a, b]), "mcp__pid__survey")
        for change in (dict(zone="NE"), dict(offset=160)):
            self.assertIsNone(
                repeated_call([a, dict(a, args=dict(a["args"], **change))])
            )
        self.assertIsNone(repeated_call([a, dict(a, version=2)]))

    def test_outside_pen_is_explained_and_not_trimmed(self):
        w, op = self.glyph_case()
        w.s.paths[9] = dict(
            w.s.paths[6], id="geo-0009", commands="M50 86 L50 95", bbox=[50, 86, 50, 95]
        )
        w.seen.add(9)
        result, _ = w.action("draft", dict(ops=[dict(op, pens="6-9")], why="越界"))
        self.assertFalse(result["draft"])
        self.assertIn("[9]", result["results"][0])
        self.assertIsNone(w.d.draft)
        result, _ = w.action("draft", dict(ops=[op], why="重选"))
        self.assertTrue(result["draft"])

    def test_zoom_can_read_single_strokes_and_stop(self):
        w = self.workspace()
        data, _ = w.action(
            "zoom", dict(rect=[0, 0, 50, 50], raw=True, why="按原笔核对")
        )
        self.assertIsNone(data["nextOffset"])
        self.assertTrue({6, 7, 8} <= data["pens"].keys())
        self.assertFalse(w.views)
        with self.assertRaises(ValueError):
            w.action("survey", dict(zone="NW", offset=data["total"], why="范围外分页"))
        data, _ = w.action("zoom", dict(rect=[0, 0, 50, 50], raw=False, why="连续范围"))
        self.assertIn("6-8", data["pens"])

    def test_revisit_only_reads_original_pens(self):
        w, _ = self.glyph_case()
        result, picture = w.action("revisit", dict(zone="NW", why="查残留"))
        self.assertTrue(picture)
        self.assertEqual(result["marks"], 2)
        self.assertTrue({6, 7, 8} <= result["pens"].keys())
        self.assertNotIn("choices", result)
        self.assertNotIn("ends", result)
        self.assertFalse(w.d.draft or w.views or w.choices)
        with self.assertRaises(ValueError):
            w.action("revisit", dict(zone="NE", why="无字形"))

    def test_confirm_requires_exact_current_objects(self):
        from formal_review import confirm
        from drawing_tools import Desk

        w, op = self.glyph_case()
        w.action("draft", dict(ops=[op], why="试装"))
        w.d = Desk(w.s, w.d.draft)
        w.action("measure", dict(why="正式版"))
        trace = w.action("trace", dict(why="正式版"))[0]
        reviews = trace["reviews"]
        self.assertEqual(reviews["NW"], ["A6:E4:E5"])
        a = dict(
            why="未经核对的推断",
            reviews=reviews,
            routes=paths(w.d.g),
            openEnds=[],
            verdict="待核",
        )
        for invalid in (
            [],
            ["A7:E4:E5"],
            ["A6:E4:E1"],
            reviews["NW"] * 2,
            "十只仪表全部补齐",
        ):
            with self.assertRaises(ValueError):
                confirm(w.d, w.zones, dict(a, reviews=dict(reviews, NW=invalid)))
        with self.assertRaises(ValueError):
            confirm(w.d, w.zones, dict(a, openEnds=["E4"]))
        result = confirm(w.d, w.zones, a)
        from teacher_check import check_report

        check_report(result, w.d.g)
        for key, value in (
            ("openEnds", ["E2"]),
            ("routes", []),
            ("reviews", dict(reviews, NW=[])),
            ("formal", dict(spans=[])),
        ):
            with self.assertRaises(ValueError):
                check_report(dict(result, **{key: value}), w.d.g)
        self.assertNotIn(a["why"], str(result))
        self.assertEqual(result["formal"]["spans"][0]["touch"], [4, 5])
        self.assertEqual(result["formal"]["spans"][0]["pens"], [6, 7, 8])
        w.d.g["objects"][-1]["touch"].reverse()
        with self.assertRaises(ValueError):
            confirm(w.d, w.zones, a)

    def test_discarded_attempt_cannot_be_claimed(self):
        from formal_review import confirm

        w, op = self.glyph_case()
        w.action("draft", dict(ops=[op], why="试装"))
        w.action("decide", dict(choice="discard", why="不保留"))
        w.action("measure", dict(why="重算"))
        trace = w.action("trace", dict(why="重算"))[0]
        self.assertEqual(trace["formalSpans"], [])
        with self.assertRaises(ValueError):
            confirm(
                w.d,
                w.zones,
                dict(reviews=dict(trace["reviews"], NW=["A6:E4:E5"]), openEnds=[]),
            )

    def test_survey_pagination_has_a_pause_without_hiding_other_regions(self):
        from dsh_transport import repeated_call

        def page(zone, n, version=1):
            return dict(tool="survey", args=dict(zone=zone, offset=n), version=version)

        history = [page("NW", 0), page("NW", 160)]
        self.assertIsNone(repeated_call(history))
        self.assertEqual(repeated_call(history + [page("NW", 320)]), "mcp__pid__survey")
        self.assertIsNone(repeated_call(history + [page("NE", 0)]))
        self.assertIsNone(repeated_call(history + [page("NW", 320, 2)]))

    def test_large_view_stays_png_and_gateway_rejects_unexpected_image(self):
        from dsh_transport import Gateway
        from PIL import Image
        from io import BytesIO

        w = self.workspace()
        with patch("pid_mcp.frame", return_value=Image.new("RGB", (2140, 879))):
            image = Image.open(BytesIO(w.render(w.s.box)))
        self.assertEqual(image.format, "PNG")
        self.assertLessEqual(image.width * image.height, 1_600_000)
        gw = Gateway(w.root, "http://127.0.0.1:1", set(), 4, 60)
        with (
            patch("dsh_transport.convert", return_value=({}, "unexpected")),
            self.assertRaisesRegex(ValueError, "视图"),
        ):
            gw.forward({})
        self.assertEqual(gw.log, [])

    def test_geometry_not_an_edge(self):
        w, op = self.glyph_case()
        result, _ = w.action("draft", dict(ops=[op], why="两个圆圈"))
        self.assertTrue(result["draft"])
        draft = w.d.draft
        obj = draft["objects"][-1]
        ref = dict(spans=[["E5", "E4", "6-8", "1-2", 5, 4]])
        self.assertIn(fact(obj), set(expected(ref)))
        self.assertNotIn(fact(dict(obj, words=["word-2"])), set(expected(ref)))
        self.assertNotIn(fact(dict(obj, touch=obj["touch"][::-1])), set(expected(ref)))
        self.assertFalse(draft["instrumentLinks"])
        self.assertEqual(paths(draft), paths(w.d.g))

    def test_span_requires_complete_geometry(self):
        w, op = self.glyph_case()

        def reject(**fields):
            result, _ = w.action("draft", dict(ops=[dict(op, **fields)], why="反例"))
            self.assertFalse(result["draft"])

        reject(pens="6,8")
        reject(ends=["E1", "E4"])
        w.s.words[1]["text"] = "1"
        reject()
        w.s.words[1]["text"] = "o"
        w.s.words[3] = dict(w.s.words[1], id="word-3")
        reject()
        del w.s.words[3]
        w.d.g["objects"][0]["words"] = ["word-1"]
        reject()
        w.d.g["objects"][0]["words"] = []
        w.s.paths[8]["commands"] = "M50 57 L50 64"
        reject()

    def test_outside_requires_own_kept_and_unlisted_pens(self):
        from teacher_check import raw_proposals

        baseline = dict(forms=[], choices={})
        raw = dict(
            tool="survey", args={}, result=dict(pens={"6": [], "7": [], "8": []})
        )
        draft = dict(
            tool="draft",
            args=dict(ops=[dict(OP, kind="glyphSpan")]),
            result=dict(draft=True, results=["试装"]),
        )
        keep = dict(tool="decide", args=dict(choice="commit"), result={})
        actions = [raw, draft, keep]
        self.assertTrue(
            next(iter(raw_proposals(actions, baseline).values()))["ungrouped"]
        )
        for choice in ["undo", "discard"]:
            stop = dict(keep, args=dict(choice=choice))
            self.assertFalse(
                raw_proposals(
                    actions[: 3 if choice == "undo" else 2] + [stop], baseline
                )
            )
        self.assertFalse(raw_proposals(actions, dict(baseline, choices={"1": OP})))
        for prefix in [
            dict(tool="measure", args={}, result=baseline),
            dict(tool="zoom", args={}, result=dict(pens={"6-8": []})),
        ]:
            self.assertFalse(
                next(iter(raw_proposals([prefix] + actions, baseline).values()))[
                    "ungrouped"
                ]
            )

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
            reviews={z: [] for z in w.zones},
            openEnds=[],
            verdict="待核",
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
        with self.assertRaisesRegex(ValueError, "measure"):
            w.action("submit", args)
        w.action("measure", dict(why="本版测量"))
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

    def test_continuation_compares_source_and_graph(self):
        from teacher_check import verify_handoff

        with tempfile.TemporaryDirectory() as tmp:
            previous = Path(tmp)
            current = previous / "resumed"
            current.mkdir()
            for name in ("source.png", "raw-paths.json", "final.json"):
                (previous / name).write_bytes(name.encode())
                (
                    current / ("start.json" if name == "final.json" else name)
                ).write_bytes(name.encode())
            verify_handoff(previous, current)
            for file in current.iterdir():
                value = file.read_bytes()
                file.write_bytes(b"other")
                with self.assertRaises(ValueError):
                    verify_handoff(previous, current)
                file.write_bytes(value)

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
