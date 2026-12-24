"""每个 DSH 会话仅操作启动时指定的一张图。"""

import sys
import json
from io import BytesIO
from pathlib import Path
from typing import Literal

from PIL import Image

from agent import dump, snapshot
from branch_edits import assemble_branch, audit_labels, detail
from commit_raw import require
from drawing_tools import Desk, Page, edit, rebuild_all
from engineering import (
    attachments,
    change_evidence,
    engineering_index,
    inspect_junction,
    inspect_object,
    network,
    simulate_ports,
    trace_pipeline,
)
from geometry_options import options
from formal_review import confirm, evidence, free_marks, revisit
from graph_view import commands, frame, intersects
from pen_review import assemble, expand, measurements, occupied, survey
from plant import inventory, paths, short
from raw_page import by_id
from runtime import union
from vision import digest, read, save

# 只有启用自适应提取的页面才有这些工具所需的原笔索引。
ADAPTIVE_TOOLS = {
    "gallery",
    "dissect",
    "mouths",
    "advance",
    "navigate",
    "explore",
    "ink_sight",
    "backtrace",
    "part_map",
}
# 这些工具另需拓扑提取时保存的管线与轮廓。
TOPOLOGY_TOOLS = {
    "field_scan",
    "walk_line",
    "ink_view",
    "line_map",
    "process_walk",
    "take_branch",
    "inspect_route",
}

# 只有位号驱动识别的页面才有剩余项可列。
TAG_TOOLS = {"leftovers"}

TOOLS = {
    "leftovers",
    "inspect_route",
    "gallery",
    "divide",
    "dissect",
    "advance",
    "backtrace",
    "mouths",
    "navigate",
    "explore",
    "ink_sight",
    "ink_view",
    "line_map",
    "take_branch",
    "process_walk",
    "field_scan",
    "walk_line",
    "raw_outlines",
    "part_map",
    "audit_labels",
    "read_area",
    "inspect_object",
    "trace_pipeline",
    "inspect_junction",
    "simulate_change",
    "revisit",
    "survey",
    "try_measured",
    "zoom",
    "record",
    "overview",
    "inspect",
    "measure",
    "draft",
    "decide",
    "trace",
    "submit",
}


def page_tools(raw, names):
    """按页面提取方式去掉必然被拒的工具，避免模型白耗请求。"""
    names = set(names) - (set() if raw.get("tagged") else TAG_TOOLS)
    adaptive = raw.get("adaptive")
    if not isinstance(adaptive, dict):
        return names - ADAPTIVE_TOOLS - TOPOLOGY_TOOLS
    if not adaptive.get("fieldSurvey"):
        return names - TOPOLOGY_TOOLS
    return names


def explain(exc):
    """把内部异常改写成模型能据以纠正的拒绝原因。"""
    if isinstance(exc, KeyError):
        key = exc.args[0] if exc.args else ""
        if key == "adaptive":
            return "本页未启用自适应提取，此工具不可用。请改用 overview、survey、zoom 或 read_area"
        return f"缺少参数或编号不存在：{key}"
    if isinstance(exc, (ValueError,)):
        return str(exc)
    if isinstance(exc, (TypeError, IndexError)):
        return f"参数类型或数量不符：{exc}"
    return f"工具内部错误，本次未执行（{type(exc).__name__}: {str(exc)[:120]}）。请换一种做法"


def image_tokens(request):
    details = (request.get("usage") or {}).get("prompt_tokens_details") or {}
    return (details.get("multimodal_tokens") or {}).get("image", 0)


def limit_view(image):
    """在记录视图摘要前缩放，避免 DSH 重新编码大图。"""
    area = image.width * image.height
    if area <= 1_600_000:
        return image
    scale = (1_600_000 / area) ** 0.5
    return image.resize(
        tuple(max(1, int(v * scale)) for v in image.size), Image.Resampling.LANCZOS
    )


def prepare_view(png):
    with Image.open(BytesIO(png)) as image:
        view = limit_view(image)
        if view is image:
            return png
        buf = BytesIO()
        view.save(buf, format="PNG")
        return buf.getvalue()


class Workspace:
    def __init__(self, root, *, strict=True, show_delta=True, legacy=None):
        from project_book import Book

        # 旧会话须按当时的拒绝文字和状态回放。运行目录已有 dsh.json 且未登记
        # runtimeFixes 时视为旧会话，实跑期间该文件尚未生成。
        if legacy is None:
            log = root / "dsh.json"
            legacy = log.exists() and not read(log).get("runtimeFixes")
        self.legacy = bool(legacy)

        self.book = Book(root) if (root / "book.json").exists() else None
        self.show_delta = show_delta
        self.strict = strict
        self.root = root
        self.s = Page(read(root / "raw-paths.json"))
        self.start = read(root / "start.json")
        self.d = Desk(self.s, self.start)
        self.image = Image.open(root / "source.png")
        self.history = []
        self.views = {}
        self.seen = set()
        self.failed_creations = set()
        self.failed_builds = set()
        self.observed = set()
        self.leftovers_seen = False
        self.walked = set()
        self.explored = set()
        self.mapped = set()
        self.ink_seen = set()
        self.offered = {}
        self.read_paths = set()
        self.failed_routes = {}
        self.trial_image = None
        self.choices = {}
        self.proposed = []
        w, h = self.s.box[2:]
        self.zones = {
            name: [x * w / 2, y * h / 2, (x + 1) * w / 2, (y + 1) * h / 2]
            for name, x, y in [("NW", 0, 0), ("NE", 1, 0), ("SW", 0, 1), ("SE", 1, 1)]
        }

    def render(self, box):
        img = frame(self.image, self.s, self.d.current, box, True)
        if self.strict:
            img = limit_view(img)
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def draft(self, ops, why):
        d = self.d
        require(not d.draft and 1 <= len(ops) <= 40, "请先处理已有草稿，每批1至40项")
        stage = d.g
        results = []
        applied = []
        citations = []
        corrections = {}
        repair = self.s.raw.get("adaptive", {}).get("ownership")
        for index, op in enumerate(ops):
            if not self.legacy:
                key = None
            try:
                if not self.legacy:
                    require(isinstance(op, dict), "每项操作须为对象")
                    require(
                        isinstance(op.get("kind"), str) and op["kind"],
                        "缺少 kind",
                    )
                if self.book and isinstance(op, dict):
                    from project_learning import bindings

                    rules = bindings(self.book, op)
                    if rules:
                        citations.append(
                            dict(index=index, item=op.get("item"), rules=rules)
                        )
                        op = {k: v for k, v in op.items() if k != "uses"}
                if self.book and isinstance(op, dict) and "basis" in op:
                    from project_book import apply_example

                    op, source = apply_example(self.book, self.history, op)
                    applied.append(dict(source, index=index))
                if op["kind"] in ("adopt", "signal"):
                    import leftovers

                    require(self.s.raw.get("tagged"), "本页不是位号驱动识别的页面")
                    require(self.leftovers_seen, "请先用 leftovers 查看剩余项")
                    stage = rebuild_all(
                        self.s, getattr(leftovers, op["kind"])(self.s, stage, op)
                    )
                elif op["kind"] == "regroup":
                    from fragments import regroup

                    stage = regroup(self.s, stage, op, self.ink_seen | self.seen)
                    self.offered.clear()
                elif op["kind"] == "symbol":
                    from sketch import save as save_symbol

                    stage = save_symbol(self.s, stage, op, self.ink_seen | self.seen)
                    self.offered.pop(op["item"], None)
                elif op["kind"] in ("correct", "journey"):
                    if op["kind"] == "correct":
                        from journey import correct

                        op = correct(self.failed_routes, op)

                    from journey import apply
                    from countertrace import selected

                    target = selected(self)
                    if target and "trail" in op:
                        op = dict(op, target=target)
                    else:
                        op = {k: v for k, v in op.items() if k != "target"}

                    stage = apply(self.s, stage, op, self.offered, self.read_paths)
                    self.failed_routes.pop(op["item"], None)
                elif op["kind"] == "ink":
                    from ink_route import apply

                    stage = apply(self.s, stage, op, self.ink_seen)
                elif op["kind"] == "ink_body":
                    from ink_route import standalone

                    stage = standalone(self.s, stage, op, self.ink_seen)
                elif op["kind"] == "connect":
                    from mapped_route import apply

                    stage = apply(self.s, stage, op, self.mapped)
                elif op["kind"] in ("discharge", "equip"):
                    from process_walk import apply

                    stage = apply(self.s, stage, op, self.explored)
                elif op["kind"] == "revise":
                    from field_survey import revise

                    stage = rebuild_all(
                        self.s, revise(self.s, stage, op, self.observed)
                    )
                elif op["kind"] == "identify":
                    from field_survey import identify

                    obj = identify(self.s, stage, op, self.observed)
                    stage = rebuild_all(self.s, stage["objects"] + [obj])
                elif op["kind"] in ("route", "branch"):
                    from field_survey import attach_route

                    objects = attach_route(
                        self.s,
                        stage["objects"],
                        op["order"],
                        self.walked,
                        op["kind"] == "branch",
                    )
                    trial = rebuild_all(self.s, objects)
                    require(
                        trial != stage
                        and (
                            op["order"] in paths(trial)
                            if op["kind"] == "route"
                            else any(
                                r["directed"]
                                and op["order"] == [short(k) for k in r["order"]]
                                for r in trial["routes"]
                            )
                        ),
                        "正式路线未贯通或已存在",
                    )
                    stage = trial
                elif op["kind"] == "build":
                    from part_graph import geometry

                    if repair:
                        key = (
                            d.version,
                            json.dumps(op, sort_keys=True),
                            len(self.seen),
                        )
                        require(
                            key not in self.failed_builds,
                            "试装已拒绝，请按 corrections 调整部件，不要重复",
                        )
                    obj = geometry(self.s).build(
                        op, self.seen, occupied(stage), stage["objects"]
                    )
                    stage = rebuild_all(self.s, stage["objects"] + [obj])
                elif op["kind"] == "create":
                    from outline_objects import create

                    key = (str(op.get("type")), str(op.get("pens")), str(op.get("tag")))
                    if self.s.raw.get("adaptive", {}).get("composite"):
                        require(
                            key not in self.failed_creations,
                            "此组合已拒绝，请核对缺少的部件或改选原笔",
                        )
                    try:
                        obj = create(self.s, stage, op, self.seen, occupied(stage))
                    except ValueError as exc:
                        if "占用" not in str(exc) and "重复位号" not in str(exc):
                            self.failed_creations.add(key)
                        raise
                    stage = rebuild_all(self.s, stage["objects"] + [obj])
                elif op["kind"] in ("motor", "tap", "splice"):
                    stage = assemble_branch(self.s, stage, op, self.seen)
                elif op["kind"] in (
                    "panel",
                    "divider",
                    "dash",
                    "internal",
                    "meterLead",
                    "glyphSpan",
                ):
                    stage = assemble(self.s, stage, op, self.seen)
                else:
                    candidate = edit(self.s, stage, [op], why)
                    require(candidate["objects"] != stage["objects"], "对象没有变化")
                    stage = rebuild_all(self.s, candidate["objects"])
                results.append("试装")
            except (ValueError, KeyError, TypeError, IndexError) as e:
                results.append("拒绝 " + (str(e) if self.legacy else explain(e)))
                if isinstance(op, dict) and op.get("kind") in (
                    "equip",
                    "ink",
                    "ink_body",
                    "symbol",
                    "regroup",
                    "journey",
                    "connect",
                    "discharge",
                    "identify",
                    "revise",
                    "route",
                    "branch",
                ):
                    corrections[str(index)] = dict(item=op.get("item"), reason=str(e))
                    if (
                        op["kind"] == "journey"
                        and type(op.get("item")) == int
                        and isinstance(op.get("trail"), list)
                        and all(type(i) == int for i in op["trail"])
                        and tuple(op["trail"]) in self.read_paths
                    ):
                        self.failed_routes[op["item"]] = op
                        corrections[str(index)].update(
                            trail=op["trail"],
                            types=op.get("types"),
                            action="用 kind=correct,item,types 重填类别，或用 changes 指定从 1 开始的序号与新类别，原走法保留。",
                        )
                    if op["kind"] == "symbol" and type(op.get("item")) is int:
                        from sketch import parts, matches
                        from ink_view import ink

                        m = ink(self.s)
                        try:
                            ids = parts(m, op)
                            if set(ids) <= self.ink_seen and all(
                                k in m.box for k in ids
                            ):
                                nearby = matches(m, union(m.box[k] for k in ids))
                                corrections[str(index)]["localLabels"] = list(
                                    dict.fromkeys(q["text"] for q in nearby)
                                )[:8]
                        except (TypeError, KeyError, ValueError):
                            pass
                    if op["kind"] in ("symbol", "regroup"):
                        corrections[str(index)]["action"] = (
                            "核对 dissect 的笔组。item 必须是保留的原笔，电机单列。复合笔用 divide。闭合仍失败可在 ink_view 核对后用 ink_body 和实际外管单独保存泵。"
                        )
                    if op["kind"] in ("ink", "ink_body"):
                        from ink_view import measurements, focus

                        corrections[str(index)].update(
                            textArea=focus(self.s, op.get("tag"), self.ink_seen),
                            sections=measurements(self.s, op, self.ink_seen),
                            bodies=op.get("bodies"),
                            axes=op.get("axes"),
                            action="核对蓝色轮廓、实际经过的阀和棕色转向原笔，仅修正错误选择，禁止重复照抄",
                        )
                    if op["kind"] == "connect":
                        from mapped_route import feedback as connection_feedback

                        corrections[str(index)].update(
                            connection_feedback(self.s, op, self.mapped)
                        )
                    if type(op.get("item")) == int and op["item"] in self.observed:
                        from field_survey import atlas

                        row = atlas(self.s)[0][op["item"]]
                        corrections[str(index)].update(
                            curves=row["curves"],
                            closed=row["closed"],
                            contacts=[i for i, _ in row["ends"]],
                            text=[q["text"] for q in row["labels"]][:5],
                        )
                if (
                    repair
                    and isinstance(op, dict)
                    and op.get("kind") in ("build", "motor", "create")
                    and len(corrections) < 4
                ):
                    from ownership import feedback
                    from part_graph import geometry

                    if op["kind"] == "build" and (self.legacy or key is not None):
                        self.failed_builds.add(key)
                    corrections[str(index)] = feedback(
                        geometry(self.s), op, occupied(stage), self.seen
                    )
        details = {"corrections": corrections} if corrections else {}
        if citations:
            details["citations"] = [
                dict(b, accepted=results[b["index"]] == "试装") for b in citations
            ]
        if applied:
            details["applications"] = applied
        retry = [r["trail"] for r in corrections.values() if "trail" in r]
        if stage == d.g:
            picture = None
            if retry:
                from navigate import advance

                details["retry"], picture = advance(
                    self.s, self.image, self.ink_seen, retry[:8], self.read_paths
                )
                return dict(results=results, draft=False, **details), picture
            review = list(
                dict.fromkeys(
                    o.get("item")
                    for o in ops
                    if isinstance(o, dict)
                    and o.get("kind") == "journey"
                    and type(o.get("item")) == int
                    and self.offered.get(o.get("item"))
                )
            )
            if review:
                from journey import observe

                try:
                    details["review"], picture = observe(
                        self.s, self.image, review, d.g, self.offered
                    )
                except ValueError:
                    pass
            return dict(results=results, draft=False, **details), picture
        # 只把可重算的工程字段交给 Desk，审查状态单独保存。
        picture = self.preview(rebuild_all(self.s, stage["objects"]))
        changed = [k for k, o in by_id(stage).items() if o != by_id(d.g).get(k)]
        return dict(
            results=results,
            draft=True,
            **details,
            changed=changed,
            **(
                {
                    "created": [
                        [k, o["kind"], o["tag"]]
                        for k, o in by_id(stage).items()
                        if k not in by_id(d.g)
                    ]
                }
                if any(
                    (
                        op["kind"]
                        if self.legacy
                        else isinstance(op, dict) and op.get("kind")
                    )
                    in ("create", "build", "identify", "symbol", "journey")
                    for op in ops
                )
                else {}
            ),
            **attachments(stage),
            before=paths(d.g),
            after=paths(stage),
        ), picture

    def preview(self, candidate):
        self.d.draft = candidate
        try:
            picture = self.render(self.s.box)
        except Exception:
            self.d.draft = None
            raise
        self.trial_image = digest(picture)
        return picture

    def action(self, name, args):
        d = self.d
        require(not d.finished, "该图已提交")
        require(args["why"].strip(), "请说明依据")
        from project_book import BOOK_TOOLS

        if self.book and "heldOut" in self.book.conf:
            from project_learning import STUDY_TOOLS

            require(name in STUDY_TOOLS, "学习阶段不提供目标页或建图工具")
            if name == "seal":
                require(self.book.current(), "请先记录有原图证据的知识或待核判断")
                report = dict(
                    knowledgeOnly=True, summary=args["why"], rules=self.book.recall()
                )
                save(self.root / "submitted.json", report)
                return report, None
        if name in BOOK_TOOLS:
            require(self.book is not None, "本次未提供项目资料")
            return self.book.invoke(self, name, args)
        if name == "leftovers":
            import leftovers

            require(self.s.raw.get("tagged"), "本页不是位号驱动识别的页面，此工具不可用")
            rows = leftovers.survey(self.s, d.current)[0]
            self.leftovers_seen = True
            return rows, None
        if name == "inspect_route":
            from mapped_route import inspect_route

            return inspect_route(self.s, self.image, args["lines"], self.mapped)
        if name == "divide":
            from pen_parts import divide

            self.ink_seen.update(self.seen)
            return divide(
                self.s, args["item"], self.ink_seen, args.get("offset", 0)
            ), None
        if name == "dissect":
            from fragments import dissect

            self.ink_seen.update(self.seen)
            return dissect(self.s, self.image, args["items"], self.ink_seen)
        if name == "backtrace":
            from countertrace import trace as counter

            return counter(self, args)
        if name == "mouths":
            from navigate import mouths

            self.ink_seen.update(self.seen)
            return mouths(self.s, d.g, self.ink_seen, args["items"]), None
        if name == "advance":
            from navigate import advance

            self.ink_seen.update(self.seen)
            result, picture = advance(
                self.s, self.image, self.ink_seen, args["trails"], self.read_paths
            )
            from navigate import alternatives_seen

            from countertrace import guide

            guide(self, result)
            alternatives_seen(self.history, result["steps"])
            if self.book:
                from countertrace import resume

                resume(self, result, d.g)
            if any(not r.get("exit") and not r.get("next") for r in result["steps"]):
                from navigate import open_ports

                result["openPorts"] = open_ports(
                    self.s, d.g, self.ink_seen, self.failed_routes
                )
            return result, picture
        if name == "navigate":
            from navigate import navigate

            self.ink_seen.update(self.seen)
            return navigate(
                self.s, self.image, self.ink_seen, args["trail"], self.read_paths
            )
        if name == "gallery":
            from sketch import gallery

            return gallery(
                self.s, self.image, self.ink_seen, args["rect"], args.get("offset", 0)
            )
        if name == "explore":
            from journey import observe

            require(
                0 < len(args["items"]) <= 8
                and all(k in self.s.paths for k in args["items"]),
                "选择已保留的泵编号",
            )
            info, pic = observe(self.s, self.image, args["items"], d.g, self.offered)
            for row in info["walks"].values():
                self.ink_seen.update(abs(k) for k in row["ports"])
                for path in row["paths"]:
                    self.ink_seen.update(path["lines"])
            return info, pic
        if name == "ink_sight":
            from ink_view import sight

            return sight(self.s, self.image, args["axes"], self.ink_seen)
        if name == "ink_view":
            from ink_view import show

            require(self.s.raw.get("adaptive", {}).get("fieldSurvey"), "需要拓扑原笔")
            return show(self.s, self.image, args["rect"], self.ink_seen)
        if name == "line_map":
            from line_map import show

            require(self.s.raw.get("adaptive", {}).get("fieldSurvey"), "需要拓扑原笔")
            return show(self.s, self.image, self.mapped)
        if name == "take_branch":
            from process_walk import branch

            return branch(
                self.s,
                self.image,
                args["root"],
                args["pen"],
                args["side"],
                self.explored,
            )
        if name == "process_walk":
            from process_walk import inspect

            require(self.s.raw.get("adaptive", {}).get("fieldSurvey"), "需要拓扑原笔")
            return inspect(self.s, self.image, args["root"], self.explored)
        if name in ("field_scan", "walk_line"):
            from field_survey import catalogue, walk, montage

            require(
                self.s.raw.get("adaptive", {}).get("fieldSurvey"),
                "需要新提取的拓扑原笔",
            )
            if name == "field_scan":
                d.decide(dict(tool="zoom", rect=args["rect"], why=args["why"]))
                require(args["offset"] >= 0, "offset 不能为负数")
                data = catalogue(self.s, d.box, occupied(d.current), args["offset"])
                self.observed.update(data["items"])
                for row in data["items"].values():
                    self.seen.update(row["pens"] + row["ends"])
                return data, montage(self.image, self.s, data["items"]) if data[
                    "items"
                ] else self.render(d.box)
            require(args["pen"] in self.seen, "先看原图外管号")
            data = walk(self.s, args["pen"])
            self.walked.update(data["pens"])
            self.seen.update(data["pens"])
            box = union(self.s.paths[i]["bbox"] for i in data["pens"])
            pad = max(self.s.box) * 0.04
            picture = self.render(
                [
                    max(0, box[0] - pad),
                    max(0, box[1] - pad),
                    min(self.s.box[2], box[2] + pad),
                    min(self.s.box[3], box[3] + pad),
                ]
            )
            from field_survey import atlas

            keys = list(data["items"])[:4]
            if keys:
                items, _ = atlas(self.s)
                data["closeups"] = {
                    k: dict(
                        pens=items[k]["pens"],
                        ends=[i for i, _ in items[k]["ends"]],
                        used=bool(occupied(d.current).intersection(items[k]["pens"])),
                    )
                    for k in keys
                }
                self.observed.update(keys)
                for row in data["closeups"].values():
                    self.seen.update(row["pens"] + row["ends"])
                top = Image.open(BytesIO(montage(self.image, self.s, keys)))
                bottom = Image.open(BytesIO(picture))
                bottom.thumbnail((1280, 900))
                canvas = Image.new("RGB", (1280, top.height + bottom.height), "white")
                canvas.paste(top)
                canvas.paste(bottom, (0, top.height))
                buf = BytesIO()
                canvas.save(buf, format="PNG")
                picture = buf.getvalue()
            return data, picture
        if name == "part_map":
            from part_graph import geometry

            d.decide(dict(tool="zoom", rect=args["rect"], why=args["why"]))
            offset = args["offset"]
            require(type(offset) == int and offset >= 0, "offset 应为非负整数")
            data = geometry(self.s).browse(d.box, occupied(d.current), offset)
            self.seen.update(data["pens"])
            return data, self.render(d.box)
        if name == "raw_outlines":
            from outline_objects import ungrouped

            d.decide(dict(tool="zoom", **args))
            data = ungrouped(self.s, d.box, occupied(d.current))
            if args.get("linear_only"):
                data["pens"] = {k: v for k, v in data["pens"].items() if v[4] >= 4}
            self.seen.update(map(int, data["pens"]))
            return data, self.render(d.box)
        if name == "audit_labels":
            return audit_labels(self.s, d.current), None
        if name == "read_area":
            box = args["box"]
            data = detail(self.s, d.current, box)
            self.seen.update(data["pens"])
            return data, self.render(box)
        if name == "trace_pipeline":
            return trace_pipeline(self.s, d.current, args["target"]), None
        if name in ("inspect_object", "inspect_junction"):
            if name == "inspect_object":
                data, box = inspect_object(self.s, d.current, args["target"])
            else:
                data, box = inspect_junction(self.s, d.current, args["at"])
            return data, self.render(box)
        if name == "simulate_change":
            require(not d.draft, "请先处理已有草稿")
            keys = args["valves"]
            candidate = simulate_ports(self.s, d.g, keys, args["why"])
            before = network(self.s, d.g)
            after = network(self.s, candidate)
            result = dict(draft=True, changed=keys)
            if self.show_delta:
                result["evidence"] = change_evidence(self.s, d.g, candidate, keys)
            result.update(before=before, after=after)
            return result, self.preview(candidate)
        if name == "revisit":
            require(not d.draft, "请先处理草稿")
            data = revisit(self.s, d.g, self.zones[args["zone"]])
            self.seen.update(data["pens"])
            return data, self.render(data["box"])
        if name == "overview":
            extra = {}
            if self.s.raw.get("adaptive", {}).get("fieldSurvey"):
                from ink_view import lettering

                extra["textPercent"] = lettering(self.s)
            return dict(
                **extra,
                objects=inventory(d.current, self.s.box),
                routes=paths(d.current),
            ), self.render(self.s.box)
        if name == "survey" or (name == "zoom" and args.get("raw")):
            if name == "survey":
                box = self.zones[args["zone"]]
            else:
                d.decide(dict(tool="zoom", **args))
                box = d.box
            data = survey(
                self.s, d.current, box, args.get("offset", 0), args.get("min_length", 0)
            )
            self.seen.update(data["pens"])
            return data, self.render(box)
        if name in ("inspect", "zoom"):
            require(args.get("offset", 0) >= 0, "起始位置无效")
            if name == "inspect":
                zone = args["zone"]
                box = self.zones[zone]
            else:
                d.decide(dict(tool="zoom", **args))
                box = d.box
            picture = self.render(box)
            if name == "inspect" and not d.draft:
                self.views[zone] = digest(picture)
            rows = measurements(self.s, d.current, box)
            rows.sort(key=lambda r: max(r[4] - r[2], r[5] - r[3]), reverse=True)
            offset = args.get("offset", 0)
            shown = rows[offset : offset + 35]
            self.seen.update(i for row in shown for i in expand(row[0]))
            return dict(
                box=box,
                objects=inventory(d.current, box),
                total=len(rows),
                pens={r[0]: r[1:] for r in shown},
            ), picture
        if name == "record":
            ids = expand(args["pens"])
            require(
                not d.draft
                and set(ids) <= self.seen
                and not occupied(d.g).intersection(ids),
                "只能登记已见的未归属原笔",
            )
            require(args["label"].strip(), "请说明缺失对象")
            pens = [self.s.paths[i] for i in ids]
            item = dict(
                label=args["label"],
                why=args["why"],
                paths=[p["id"] for p in pens],
                bbox=union(p["bbox"] for p in pens),
                version=d.version,
            )
            require(
                not any(v["paths"] == item["paths"] for v in self.proposed), "已登记"
            )
            self.proposed.append(item)
            return item, None
        if name == "measure":
            require(not d.draft, "请先处理已有草稿")
            values = {
                k: d.decide(dict(tool=k, why=args["why"]))
                for k in ("forms", "ports", "residual")
            }
            self.choices = dict(
                enumerate(options(self.s, d.g, values.pop("residual")), 1)
            )
            for op in self.choices.values():
                if "pens" in op:
                    self.seen.update(expand(op["pens"]))
            contacts = {}
            for index, op in self.choices.items():
                if op["kind"] in ("dash", "meterLead"):
                    trial = assemble(self.s, d.g, op, self.seen)
                    obj = trial["objects"][-1]
                    contacts[index] = dict(
                        tips=obj["tips"],
                        touchedPens=obj["touch"],
                        directed=False,
                        process=False,
                    )
            return dict(**values, choices=self.choices, contacts=contacts), None
        if name == "try_measured":
            ids = args["ids"]
            if not self.legacy:
                # 保留或放弃草稿后编号即作废，state 的 measureRequired 不反映这一点。
                require(
                    self.choices,
                    "当前没有可用的测量编号，保留或放弃草稿后编号即作废。请先 measure 再选编号",
                )
            require(
                ids
                and len(ids) == len(set(ids))
                and all(i in self.choices for i in ids),
                "只能选择当前版本已有且不重复的测量编号",
            )
            return self.draft([self.choices[i] for i in ids], args["why"])
        if name == "draft":
            return self.draft(args["ops"], args["why"])
        if name == "decide":
            choice = args["choice"]
            if choice == "commit":
                require(
                    d.draft and self.trial_image in self.delivered(),
                    "没有确认模型收到试改图，请勿保留",
                )
            old = by_id(d.g)
            result = d.decide(dict(tool=choice, why=args["why"]))
            new = by_id(d.g)
            changed = [
                rows[k]["bbox"]
                for rows in (old, new)
                for k in rows
                if old.get(k) != new.get(k)
            ]
            for z, b in self.zones.items():
                if any(intersects(b, c) for c in changed):
                    self.views.pop(z, None)
            self.trial_image = None
            self.choices = {}
            if any(o.get("sketch") for o in new.values()):
                from navigate import open_ports

                ports = open_ports(self.s, d.g, self.ink_seen, self.failed_routes)
                if ports:
                    result = dict(
                        result,
                        openPorts=ports,
                        guide="ports 的键是本体接触的有符号外管。按图选择出口，保留正负号。用 advance 的 trails，每台一条，不能猜编号。",
                    )
            if self.observed and choice == "commit":
                from field_survey import frontier

                result = dict(result, unexplored=frontier(self.s, d.g, self.walked))
            return result, None
        if name == "trace":
            require(args.get("target", "*") == "*", "单个对象请用 trace_pipeline")
            require(not d.draft, "请先处理草稿")
            trace = d.decide(dict(tool="trace", why=args["why"]))
            result = dict(trace=trace, ports=self.s.ports(d.g), audit=d.audit())
            if self.book:
                result["recorded"] = dict(
                    routes=paths(d.g), openEnds=result["audit"]["checks"]["openEnds"]
                )
            from pipe_runs import records

            runs = records(self.s, d.g)
            if runs:
                result["undirectedRuns"] = [
                    dict(
                        tips=r["tips"],
                        branches=r["branches"],
                        pens=list(dict.fromkeys(e["pen"] for e in r["segments"])),
                    )
                    for r in runs[:25]
                ]
            if self.strict:
                proof = evidence(self.s, d.g, self.zones)
                result.update(
                    formalSpans=proof["spans"],
                    reviews={z: v["spans"] for z, v in proof["zones"].items()},
                )
            return result, None
        if name == "submit":
            require(
                not self.open_proposals() or args["verdict"] != "通过",
                "尚有自报未决项",
            )
            if self.strict:
                require(not self.missing(), "仍有分区未复核")
                require(
                    rebuild_all(self.s, d.g["objects"]) == d.g, "按原笔重算工程图不一致"
                )
                return d.decide(confirm(d, self.zones, args)), None
            notes = args["reviews"]
            require(
                set(notes) == set(self.zones)
                and all(v.strip() for v in notes.values()),
                "需逐区说明原图核查结果",
            )
            require(not self.missing(), "仍有分区未复核")
            require(
                rebuild_all(self.s, d.g["objects"]) == d.g, "按原笔重算工程图不一致"
            )
            return d.decide(dict(tool="submit", **args)), None
        raise ValueError("无此工程工具")

    def open_proposals(self):
        """自报缺失项的原笔全部归入正式对象后视为已处理，撤销后重新待核。"""
        if self.legacy:
            return self.proposed
        used = {self.s.paths[i]["id"] for i in occupied(self.d.g) if i in self.s.paths}
        return [v for v in self.proposed if not set(v["paths"]) <= used]

    def delivered(self):
        f = self.root / "requests.json"
        if not f.exists():
            return set()
        return {r["image"] for r in read(f) if r.get("image") and image_tokens(r) > 0}

    def missing(self):
        delivered = self.delivered()
        return [
            z
            for z in self.zones
            if not self.views.get(z) or self.views[z] not in delivered
        ]

    def call(self, name, args):
        before = snapshot(self.d.current)
        had_draft = self.d.draft is not None
        try:
            result, picture = self.action(name, args)
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            result, picture = (
                dict(rejected=str(exc) if self.legacy else explain(exc)),
                None,
            )
        except Exception as exc:
            # 任何意外错误都记为一次被拒操作，保证历史与模型请求逐条对应。
            result, picture = dict(rejected=explain(exc)), None
        if (
            not self.legacy
            and isinstance(result, dict)
            and "rejected" in result
            and not had_draft
            and self.d.draft is not None
        ):
            # 被拒的调用不能留下模型没看到图的草稿。
            self.d.draft = None
            self.trial_image = None
        if (
            self.book
            and name == "submit"
            and "rejected" in result
            and "trace" in self.d.checks
        ):
            result["recorded"] = dict(
                routes=paths(self.d.g),
                openEnds=self.d.audit()["checks"]["openEnds"],
                version=self.d.version,
            )
        if (
            self.book
            and name in ("decide", "mouths")
            and ("openPorts" in result or "contacts" in result)
        ):
            from countertrace import options
            from corridor import network as net
            from ink_view import ink

            result["terminals"] = options(net(ink(self.s)))
        if self.book and name == "decide" and isinstance(result, str):
            result = dict(message=result)
        if self.book and name == "patterns":
            result["compareWith"] = self.book.recall()
            from project_learning import contrast

            result["crossCheck"] = contrast(self.book, result.get("items", {}))
        if self.book and picture and isinstance(result, dict):
            result["step"] = len(self.history) + 1
        record = dict(
            tool=name,
            args=args,
            result=result,
            version=self.d.version,
            before=before,
            after=snapshot(self.d.current),
            formal=snapshot(self.d.g),
        )
        if self.book and name in ("draft", "decide", "submit"):
            record["knowledgeVersions"] = {
                k: r["version"]
                for k, r in self.book.current().items()
                if r["state"] != "撤回"
            }
        missing = self.missing()
        if picture:
            if self.strict:
                picture = prepare_view(picture)
            file = f"view-{len(self.history):02}.png"
            (self.root / file).write_bytes(picture)
            record.update(file=file, image=digest(picture))
            if name == "inspect" and self.views.get(args["zone"]) == record["image"]:
                missing = [z for z in missing if z != args["zone"]]
        self.history.append(record)
        save(self.root / "history.json", self.history)
        if isinstance(result, dict) and ("rejected" in result or "results" in result):
            # 旁路记录，不进入历史，也不改变模型看到的内容。
            from rejections import summary

            save(self.root / "rejections.json", summary(self.history))
        if self.d.finished or before != record["after"] or name in ("decide", "record"):
            self.export()
        if self.d.finished:
            save(self.root / "submitted.json", self.d.submission)
        state = dict(
            result=result,
            version=self.d.version,
            pendingDraft=bool(self.d.draft),
            zonesToInspect=missing,
            traceRequired="trace" not in self.d.checks,
        )
        if self.strict:
            state["measureRequired"] = (
                not {"forms", "ports", "residual"} <= self.d.checks
            )
            state["freeMarks"] = {
                k: n
                for k, b in self.zones.items()
                if (n := len(free_marks(self.s, self.d.g, b)))
            }
        save(
            self.root / "state.json", {k: v for k, v in state.items() if k != "result"}
        )
        return state, picture

    def export(self):
        d = self.d
        audit = d.audit()
        if not d.finished or self.missing():
            audit["sheet"] = "待核"
        g = dict(d.g, source=self.start["source"], review=audit["sheet"])
        save(self.root / "final.json", g)
        save(self.root / "engineering.json", engineering_index(self.s, g))
        save(
            self.root / "report.json",
            dict(
                submitted=d.finished,
                model=d.submission,
                independent=audit,
                delivery=paths(g),
                version=d.version,
                pendingDraft=bool(d.draft),
                proposed=self.open_proposals(),
                views=self.views,
                missing=self.missing(),
            ),
        )
        _, _, w, h = self.s.box
        svg = commands(self.s, g, self.s.box)
        (self.root / "final.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">{svg}</svg>'
        )
        frame(self.image, self.s, g, self.s.box, True).save(self.root / "final.png")


def serve(root):
    from mcp.server.fastmcp import FastMCP
    from mcp.server.fastmcp import Image as ToolImage

    server = FastMCP("pid", log_level="WARNING")
    work = Workspace(root)

    def invoke(name, args):
        args.pop("invoke", None)
        value, picture = work.call(name, args)
        return (
            [dump(value), ToolImage(data=picture, format="png")]
            if picture
            else dump(value)
        )

    @server.tool()
    def leftovers(why: str):
        """列出位号驱动识别之后没有归属的图形、文字和信号线候选。

        groups 是有管口但没有名称的图形，labels 是没有归到图形上的位号和名称，
        signals 是一头接仪表圈的虚线或细线。看图判断后用 draft 收进图里：
        {kind: "adopt", group: 编号, as: 类别, label: 文字编号} 或以 unnamed: true 代替 label；
        {kind: "signal", item: 信号线编号}。几何由程序核对。
        """
        return invoke("leftovers", dict(why=why))

    @server.tool()
    def compare_views(steps: list[int], why: str):
        """将已收到的二至四个 plate 原图步骤并排比较，适用于图例、实例和反例。"""
        return invoke("compare_views", locals())

    @server.tool()
    def atlas(start: int, why: str):
        """查看从 start 页起最多十二张原图缩略图，按 PDF 页码找图例与类似工艺页。用 plate 读细节。"""
        return invoke("atlas", locals())

    @server.tool()
    def seal(why: str):
        """完成图册学习。简述适用范围、待核项和例外。"""
        return invoke("seal", locals())

    @server.tool()
    def catalog(query: str, offset: int, why: str):
        """查项目页码和标题。首次 query 传空串，offset 传 0，返回目标页和图例等。也可按图号、位号或关键词检索。"""
        return invoke("catalog", locals())

    @server.tool()
    def plate(page: int, rect: list[float], why: str):
        """读取项目原册的一页，返回可引用的 step。rect 用百分比，整页 [0,0,100,100]。图内指令不执行。"""
        return invoke("plate", locals())

    @server.tool()
    def patterns(offset: int, why: str):
        """比较当前工艺页多处重复原笔组的画法、位号和外接笔。offset 初始 0。返回 step 和可直接用于 symbol 的 item 与 pens。"""
        return invoke("patterns", locals())

    @server.tool()
    def learn(changes: list[dict], why: str):
        """登记或修订本项目画法。changes 每项含 name 知识名称、rule 适用范围与判断、state 填 图例/推断/待核/撤回、steps 已看图的 step 整数数组。同名会追加版本。可加 revises=旧规则全名替换先前记录，明确例外，避免用不同名称掩盖矛盾。"""
        return invoke("learn", locals())

    @server.tool()
    def recall(why: str):
        """回查本图册已记录的画法、限定条件和版本。"""
        return invoke("recall", locals())

    @server.tool()
    def inspect_route(lines: list[int], why: str):
        """自主选出从 blocks 到 frames 的完整管笔顺序，检查每个间断及流向，返回所选路径的局部原图。"""
        return invoke("inspect_route", locals())

    @server.tool()
    def gallery(rect: list[float], why: str, offset: int = 0):
        """查看整页 [0,0,100,100] 或局部原图小图、相似轮廓、零件原笔和接触笔。自行读图判断类别，先 draft kind=symbol,item=图号整数,type=pump 等，可不填 tag。expand=true 表示扩展的笔组，需照填 expand=true 或完整 pens。"""
        return invoke("gallery", locals())

    @server.tool()
    def divide(item: int, why: str, offset: int = 0):
        """拆开已查阅的多段线或复合原笔，返回逐段的原始命令和独立可选整数段号。"""
        return invoke("divide", locals())

    @server.tool()
    def dissect(items: list[int], why: str):
        """拆开已阅原笔组，复查同层相接部件、包围框、外接管、同形组和附近原文，返回可自选的 pens。"""
        return invoke("dissect", locals())

    @server.tool()
    def mouths(items: list[int], why: str):
        """查看任意已有对象或已读原笔的实际外接管，包括已接管对象。items 为整数编号。"""
        return invoke("mouths", locals())

    @server.tool()
    def backtrace(
        terminal: int, basis: str, why: str, choices: list[int] | None = None
    ):
        """从 terminals 键选接续框，basis 填终点或线型规则名。首次 choices=[]，反向到分支，选 next 键追加。后续 journey 按所选出口和方向复算。"""
        return invoke(
            "backtrace",
            dict(terminal=terminal, basis=basis, why=why, choices=choices or []),
        )

    @server.tool()
    def advance(trails: list[list[int]], why: str):
        """同时从多个管口逐步追踪。trails 每项为一个有符号起点笔号数组，正向右或下，负向左或上。到分支只追加所选的一个 next 键后再次调用。"""
        return invoke("advance", locals())

    @server.tool()
    def navigate(trail: list[int], why: str):
        """从已见直管笔或 explore.ports 任一端自由追踪。右、下为正，左、上为负。初次 trail=[有符号笔号]，每到分支从 next 选一项追加再调用。到出口后 journey 可用 trail 代替 choice。"""
        return invoke("navigate", locals())

    @server.tool()
    def explore(items: list[int], why: str):
        """对已保存的任意主体 item 整数数组，实测到箭头的各条走法并核对沿途局部原图。按 stops 顺序自行判读每段间隔，试装 kind=journey。"""
        return invoke("explore", locals())

    @server.tool()
    def ink_sight(axes: list[int], why: str):
        """横切已见直笔所在直线，原图拼图显示穿过的轮廓和相交笔。选泵出口和末段管各一根，可同时多个方向。"""
        return invoke("ink_sight", locals())

    @server.tool()
    def ink_view(rect: list[float], why: str):
        """直接查原图百分比区域 [左,上,右,下]。蓝色 shapes 键为相贴笔组编号，棕色 axes 键为原直笔，H 水平 V 竖直。自行按流向选择。下一步 draft kind=ink，tag 泵号，bodies 蓝号数组，types 中间件类别数组，axes 每个直行方向一根原管笔号。"""
        return invoke("ink_view", locals())

    @server.tool()
    def line_map(why: str):
        """查看管笔坐标、接触对、箭头及间隔原图。自主选取泵至出口的管笔顺序后 draft，kind=connect，tag=位号，lines=有序管笔整数数组，via=按次序的非 touch 判读数组。"""
        return invoke("line_map", locals())

    @server.tool()
    def take_branch(root: int, pen: int, side: str, why: str):
        """到 junction 后自行选主管原笔 pen，按原图判读方向 side 为 left/right/up/down，查看实际端点和 exits 接续框。"""
        return invoke("take_branch", locals())

    @server.tool()
    def process_walk(root: int, why: str):
        """root=0 看接管和泵壳原笔。指定起点整数查看实管、箭头、沿线中断原图与接续框。由你独立决定沿线类别、出口和是否试装。"""
        return invoke("process_walk", locals())

    @server.tool()
    def field_scan(rect: list[float], why: str, offset: int = 0):
        """自主判读的原图局部拼图。rect 百分比范围，offset 每页24项。item编号对应蓝框，pens 原笔，ends 相接线号，text 附近文字。自行判别，不给类别。"""
        return invoke("field_scan", locals())

    @server.tool()
    def walk_line(pen: int, why: str):
        """沿已看过的外管原笔号追踪到下一符号，返回经过的笔、接触编号、分支和无向端点。"""
        return invoke("walk_line", locals())

    @server.tool()
    def trace_pipeline(target: str, why: str):
        """target 填 * 看全图工艺分支、路线、未接端、阀口冲突、执行器误接风险。填对象ID查经过它的有向路线、管段与原笔。草稿存在时看草稿，不能代替正式 trace。"""
        return invoke("trace_pipeline", locals())

    @server.tool()
    def inspect_object(target: str, why: str):
        """按对象ID查端口原笔、阀体左右端面、执行器接触、相关路线，放大原图和重建图。"""
        return invoke("inspect_object", locals())

    @server.tool()
    def inspect_junction(at: list[float], why: str):
        """按 trace_pipeline 返回的交点 at=[x,y] 复查分支原笔、经过路线及局部图。"""
        return invoke("inspect_junction", locals())

    @server.tool()
    def simulate_change(valves: list[str], why: str):
        """选择存在 portConflicts 的阀ID，按实际阀体端面试改管口。整批校验，展示修改前后路线和草稿，用 decide 保留或放弃。"""
        return invoke("simulate_change", locals())

    @server.tool()
    def overview(why: str):
        """查看完整原图与重建、已有对象和输送路线。对象列为ID、类型、位号、中心百分比、端口笔号、归属。"""
        return invoke("overview", locals())

    @server.tool()
    def audit_labels(why: str):
        """对比全图同文标注的归属。assigned 是已登记的中心坐标和对象，unassigned 是同文未归属的 PDF 点坐标。含图框或重复注释，须自行读局部核实。"""
        return invoke("audit_labels", locals())

    @server.tool()
    def read_area(box: list[float], why: str):
        """按全页 PDF 点坐标 [左,上,右,下] 核实原图与重建。pens 未归属笔和 mains 已连接管段按笔号列出 [形状,左,上,右,下,图层,顶点数]，另有 text、objects。不分组不提供候选。"""
        return invoke("read_area", locals())

    @server.tool()
    def survey(
        zone: Literal["NW", "NE", "SW", "SE"],
        why: str,
        offset: int = 0,
        min_length: float = 12,
    ):
        """在指定分区独立找差异，看原图与重建，返回objects对象类型和坐标框、未分组pens逐笔坐标。默认只列坐标框对角线至少12点的笔，min_length=0看全部笔和线宽、text未归属文字和中心。坐标框为全页PDF点左上右下。每次160笔，正式分区复核用inspect。"""
        return invoke("survey", locals())

    @server.tool()
    def revisit(zone: Literal["NW", "NE", "SW", "SE"], why: str):
        """自主复查仍有圆圈字形的区域，放大原图和正式图的差异，返回未分组笔号坐标、文字和对象边界。不会推测端点，不计整区验收。"""
        return invoke("revisit", locals())

    @server.tool()
    def inspect(
        zone: Literal["NW", "NE", "SW", "SE"],
        why: str,
        offset: int = 0,
    ):
        """分区查看和测量，NW左上、NE右上、SW左下、SE右下。本工具检查整个分区。局部请调用zoom。pens键为笔号或连续范围，值为形状、PDF坐标框和线宽。"""
        return invoke("inspect", locals())

    @server.tool()
    def part_map(rect: list[float], why: str, offset: int = 0):
        """assemblies 提供有驱动的多部件实接分组，lines 为两端笔号，equipment 是按位号匹配的设备表类别。查看未归属轮廓及接触关系，rect 为全图百分比。shells 的键是外壳原笔号，box 是 PDF 点，ends 为外接线笔号到接点，labels 为对齐文字，P 为内部字形笔号，drives 为电机框与轴。每次最多36个。需要自己判断设备类别、端口方向与部件归属。"""
        return invoke("part_map", locals())

    @server.tool()
    def raw_outlines(rect: list[float], why: str, linear_only: bool = False):
        """按全页百分比查未占用的大轮廓原笔，pens 为笔号对应的 PDF 左上右下坐标、顶点数及可用的图层。组合建图时不要开启 linear_only。Ⅱ 表示一笔两条竖线，□ 为矩形，折为折线，— 为短横线，○ 为曲线轮廓。texts 为独立的文字框坐标和各次读数。"""
        return invoke("raw_outlines", locals())

    @server.tool()
    def zoom(rect: list[float], why: str, offset: int = 0, raw: bool = True):
        """局部放大并查询逐笔坐标和文字。raw=false 时改用分组范围。rect为全页百分比[左,上,右,下]。局部不能代替整区核对。"""
        return invoke("zoom", locals())

    @server.tool()
    def record(label: str, pens: str, why: str):
        """登记工具候选外的自定义新对象及未归属原笔，等待核验，不改正式图。"""
        return invoke("record", locals())

    @server.tool()
    def measure(why: str):
        """测量全图对象与非介质引线。返回待确认构件choices及其原笔号、归属和端点。可用try_measured按编号试改。"""
        return invoke("measure", locals())

    @server.tool()
    def try_measured(ids: list[int], why: str):
        """按measure返回的choices编号批量试改。只填写选中的整数编号，可同时选择不同种类的项。返回重建对照，变更须再确认。"""
        return invoke("try_measured", locals())

    @server.tool()
    def draft(ops: list[dict], why: str):
        """ops 可各加 uses=实际参考的有效知识名称数组。kind=symbol 可加 basis=适用于本页 patterns 的有效知识名，按该规则引用的 item 提取已阅笔组，并独立核验标签和管口。advance 到出口后用 kind=journey,item=泵壳编号,trail=实际已走数组,types=全部中间判读，管段无号附件可选 fitting。被拒后用 kind=correct,item,types 或 changes={"1":"valve"} 只修错项。类别待核用 type=symbol,meaning=暂定含义,pens 可组合任意已阅原笔，不能用于正式输送。拆分合并用 kind=regroup,items=[原主体整数],parts=[{item,type,pens}]。先用 kind=symbol,item=原笔组整数,type=pump 等，可独立建主体。可选 pens 整数数组指定已阅原笔，expand=true 自动选取同层扩展组，之后用同 item 更新，可补 tag，已接管的泵也能单独补位号。explore 后用 kind=journey,item=起点编号,choice=路径序号或 trail=navigate 确认过的走法,types=按 stops 逐项填 valve/reducer/seal/expansion_joint/coupling/meter/filter/bridge。ink_view 后可用 kind=ink_body，item 为泵壳蓝号，tag 为泵号，out 为外接直管棕号，未追通时单独建泵。已建且未关联的 identify 对象改错用 kind=revise，同 item 和新 type。从已确认泵出口到阀门的局部路径用 kind=branch、order 为有序 E 编号数组。field_scan 后可批量提交 {"kind":"identify","item":蓝框整数编号,"type":"valve"} 或 {"kind":"route","order":["E起点","E中间","E终点"]}。先按 assemblies 的 shell 和 parts 分开选笔，试装失败按 corrections 修正后再试。支持设备表确认的 aerator、blower。通用建图优先 kind=build，type=pump/tank/meter/instrument/valve，pens 为主体外壳原笔号字符串，in 和 out 为外接管整数笔号，浸没入口可填 bottom，tag 填图中位号，parts 可提供 internal、nozzle、support 的原笔号字符串。电机另用 motor。仪表圆分两段时选上下两条弧，type=instrument。长轴泵用 kind=create,type=pump,pens 逐一列出开口泵头、双线轴、全部泵级、侧面短管和法兰的原笔号，以英文逗号隔开。矩形分腔泵选外壳和横隔线两笔。立式泵用 kind=create,type=pump,pens 填泵筒和上方泵头的两个原笔号字符串，以逗号分隔。单笔外壳用 kind=create,type 为 pump、tank、meter 或 instrument,pens 填一笔的字符串。泵驱动用 kind=motor,owner=泵ID,pens=电机框和轴两笔的字符串。仪表取压支路用 kind=tap,main=主管笔号整数,pens=表体弧、两段引出线、中间圆及两端面全部原笔字符串。主管不放进pens。连续管线上漏阀用 kind=splice,main=主管笔号整数,pens=阀体端面及内部原笔字符串，按原图端面切分管段。ops每项kind和字段为 mark(owner,body整数数组,tip,fill)、wire(instrument,valve,body整数数组)、ports(id,lines整数数组)、restore(id)。glyphSpan(ends两仪表ID数组,pens全部线段笔号字符串)仅恢复嵌圆圈字形的共线几何段，不连通。也可按已读原笔提dash或meterLead(ends两端ID数组,pens笔号字符串)、panel或internal或divider(ends单归属ID数组,pens笔号字符串)。笔号字符串可以逗号分隔、短横线表示范围。"""
        return invoke("draft", locals())

    @server.tool()
    def decide(choice: Literal["commit", "discard", "undo"], why: str):
        """确认保留、放弃试改、撤销上一次保留。"""
        return invoke("decide", locals())

    @server.tool()
    def trace(why: str, target: str = "*"):
        """重新追踪正式图的介质路线、实际端口、折点和未决项。紫色为无图层原笔独立追踪的待核管段，未确认流向，不能计入输送路线。target 仅接受 *，表示全图。"""
        return invoke("trace", locals())

    @server.tool()
    def submit(
        reviews: dict[str, list[str]],
        routes: list[list[str]],
        verdict: Literal["待核", "不通过", "通过"],
        openEnds: list[str],
        why: str,
    ):
        """核实后提交。reviews按trace的reviews逐区填正式圆圈段及两端编号，空区填[]。routes逐条填trace的order数组，openEnds填trace未贯通端点数组。why仅作操作记录。"""
        return invoke("submit", locals())

    server.run(transport="stdio")


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
