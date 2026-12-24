"""只在给定页面上读写。几何工具返回观察值，操作由调用者显式选择。"""

from math import dist

from commit_raw import apply, marker_body, require
from field_geometry import infrastructure
from field_solver import Field, paired_port
from graph_view import intersects
from line_edits import active_lines
from plant import clean, gaps, inventory, paths, rebuild, short
from raw_page import by_id
from sheet import number, points
from split_fields import Extended


def rebuild_all(sheet, objects):
    from pen_parts import check_parts

    check_parts(sheet, objects)
    g = rebuild(sheet, objects)
    g["instrumentLinks"] = [
        dict(src=o["instrument"], dst=o["peer"], paths=o["paths"], process=False)
        for o in objects
        if o["kind"] == "instrumentLead"
    ]
    g["instrumentLinks"].extend(
        dict(
            src=o["nodes"][0],
            dst=o["nodes"][1],
            paths=o["paths"],
            process=False,
            directed=False,
            touch=o["touch"],
            tips=o["tips"],
        )
        for o in objects
        if o["kind"] in ("dash", "meterLead")
    )
    g["instrumentLinks"].extend(
        dict(src=o["id"], dst=x["to"], paths=x["paths"], process=False, directed=False)
        for o in objects
        for x in o.get("signals", [])
    )
    taps = [
        dict(o["measurement"], fitting=o["id"]) for o in objects if o.get("measurement")
    ]
    taps.extend(o["pressureBranch"] for o in objects if o.get("pressureBranch"))
    if taps:
        g["measurementBranches"] = taps
    return g


class Page:
    def __init__(self, raw):
        self.raw = raw
        self.box = [0, 0, raw["width"], raw["height"]]
        from pen_parts import PartLookup

        self.paths = PartLookup(
            {
                number(p["id"]): p
                for p in raw["paths"]
                if p["kind"] == "path" and p["commands"]
            }
        )
        self.words = {
            number(t["id"]): t for t in raw["texts"] if t["source"] == "PDF text"
        }
        self.excluded_regions = []
        if raw.get("adaptive", {}).get("parts"):
            from sheet_regions import tables

            self.excluded_regions = list(tables(self))
        _, self.lines = infrastructure(raw)
        if raw.get("tagged"):
            # 位号驱动识别的页面沿用它得到的管段。
            self.lines = [
                dict(e, a=tuple(e["a"]), b=tuple(e["b"])) for e in raw["tagged"]["lines"]
            ]
        if raw.get("adaptive") and not raw.get("independentStart"):
            from adaptive_lines import analyze

            self.recognition = analyze(self)

    def forms(self, g):
        occupied = {p for o in g["objects"] for p in o["paths"]}
        engine = (
            Extended if any(w["text"] == "M" for w in self.words.values()) else Field
        )(self.raw)
        return {
            short(k): o
            for k, o in clean(engine.automatic(True)).items()
            if not occupied.intersection(o["paths"])
        }

    def ports(self, g):
        lines = active_lines(self, g["objects"])
        objects = {o["id"]: o for o in g["objects"]}
        out = {}
        for o in g["objects"]:
            if o["kind"] != "valve":
                continue
            x, y, b, c = o["bbox"]
            faces = [[x, (y + c) / 2], [b, (y + c) / 2]]
            if o.get("form") == "tagged" and len(o["ports"]) == 2:
                # 位号驱动识别的阀以管线被切开的两点为端面，不假定阀是水平的。
                faces = [p["point"] for p in o["ports"]]
            if o.get("form") in ("overlay", "inline") and o.get("evidence", {}).get(
                "faces"
            ):
                faces = o["evidence"]["faces"]
            touches = [
                sorted(
                    {
                        number(line["id"])
                        for line in lines
                        if min(dist(tip, line["a"]), dist(tip, line["b"])) < 0.48
                    }
                )
                for tip in faces
            ]
            pipe_ports = [p for p in o["ports"] if not p.get("mate")]
            mates = [p for p in o["ports"] if p.get("mate")]
            old = sorted(number(p["source"]) for p in pipe_ports)
            valid = all(paired_port(objects, o["id"], p) for p in mates) and all(
                any(
                    line["id"] == p["source"]
                    and any(
                        dist(q, p["point"]) < 0.02
                        and min(dist(q, f) for f in faces) < 0.48
                        for q in (line["a"], line["b"])
                    )
                    for line in lines
                )
                for p in pipe_ports
            )
            if mates or o.get("form") == "overlay":
                valid = valid and all(
                    sum(dist(face, p["point"]) < 0.02 for p in o["ports"]) == 1
                    for face in faces
                )
            expected = (
                sorted(sum(touches, []))
                if o.get("form") in ("overlay", "outline")
                else sorted(set(sum(touches, [])))
            )
            out[short(o["id"])] = dict(
                registered=old,
                left=touches[0],
                right=touches[1],
                conflict=not valid or expected != old,
            )
            if mates:
                out[short(o["id"])]["mates"] = [short(p["mate"]) for p in mates]
        return out

    def residual(self, g):
        """报告轮廓和接触的测量值，不把邻近当成连接。"""
        occupied = {
            number(p)
            for o in g["objects"]
            for p in o["paths"] + [e["path"] for e in o.get("contacts", [])]
        }
        occupied.update(number(p) for link in g["links"] for p in link["paths"])
        contours = []
        segments = []
        ends = []
        for o in g["objects"]:
            x, y, b, c = o["bbox"]
            if "actuator" in o:
                u, v, r, t = o["actuator"]
                ends.append((short(o["id"]), [u, (v + t) / 2]))
        for o in g["objects"]:
            if o["kind"] != "instrument":
                continue
            x, y, b, c = o["bbox"]
            for i, p in self.paths.items():
                if i in occupied:
                    continue
                u, v, r, t = p["bbox"]
                if (
                    abs(v - c) < 0.5
                    and abs(u + r - x - b) < 1
                    and 3 < r - u < 16
                    and 3 < t - v < 16
                ):
                    pts = points(p)
                    if len(set(pts)) != 3 or pts[0] != pts[-1]:
                        continue
                    body = marker_body(self, p)
                    if i == min(body):
                        tip = min(pts, key=lambda q: abs(q[0] - (u + r) / 2))
                        contours.append(
                            [
                                short(o["id"]),
                                body,
                                "up" if tip[1] < (v + t) / 2 else "down",
                                "open" if p["fill"] == "none" else "solid",
                            ]
                        )
                if (
                    abs(u - b) < 0.5
                    and abs(v - (y + c) / 2) < 0.5
                    and abs(t - v) < 0.5
                    and len(points(p)) == 2
                ):
                    for name, q in ends:
                        if dist(q, [r, t]) < 0.5:
                            segments.append([short(o["id"]), name, i])
        return dict(contours=contours, segments=segments)


def describe_trace(g):
    return dict(
        delivery=[
            dict(
                order=list(map(short, r["order"])),
                strokes=list(map(number, r["paths"])),
                points=r["points"],
            )
            for r in g["delivery"]
        ],
        openEnds=gaps(g),
    )


def edit(s, g, ops, why):
    require(isinstance(ops, list) and 1 <= len(ops) <= 40, "每次提交1到40个明确操作")
    for a in ops:
        require(isinstance(a, dict), "操作须为对象")
        if a.get("kind") == "restore":
            # 只能恢复调用者选定并且与现图笔画不重叠的原图构件。
            form = s.forms(g).get(a.get("id"))
            require(form is not None, "没有这个未归属轮廓")
            used = {
                p
                for obj in g["objects"]
                for p in obj["paths"] + [c["path"] for c in obj.get("contacts", [])]
            }
            used.update(p for e in g["links"] for p in e["paths"])
            require(not used.intersection(form["paths"]), "与已用笔画冲突")
            g = rebuild_all(s, g["objects"] + [form])
            continue
        if a.get("kind") == "ports":
            old = by_id(g).get(a.get("id"))
            require(old and old["kind"] == "valve", "需要已有阀ID")
            a = dict(
                kind="valve",
                replace=a["id"],
                lines=a["lines"],
                words=list(map(number, old["words"])),
                body=list(map(number, old["paths"])),
            )
        g = apply(s, g, s.box, dict(a, why=why))
    return g


class Desk:
    def __init__(self, s, g):
        self.s = s
        self.g = rebuild_all(s, g["objects"])
        self.original = self.g
        self.draft = None
        self.stack = []
        self.box = s.box
        self.version = 0
        self.checks = set()
        self.submission = None
        self.finished = False
        self.overlay = []

    @property
    def current(self):
        return self.draft or self.g

    def audit(self):
        g = self.g
        s = self.s
        conflicts = [k for k, r in s.ports(g).items() if r["conflict"]]
        unseen = sorted(set(["trace", "forms", "residual", "ports"]) - self.checks)
        remaining = s.residual(g)
        tasks = dict(
            missingForms=list(s.forms(g)),
            portConflicts=conflicts,
            unexamined=unseen,
            residual={k: len(v) for k, v in remaining.items() if v},
            openEnds=gaps(g),
        )
        ok = not any(tasks.values()) and bool(paths(g))
        used = {
            k
            for o in g["objects"]
            for k in o["paths"] + [v["path"] for v in o.get("contacts", [])]
        }
        used.update(k for edge in g["links"] for k in edge["paths"])
        unexplained = sum(p["id"] not in used for p in s.paths.values())
        words = {
            k
            for o in g["objects"]
            for k in o.get("words", []) + o.get("captionIds", [])
        }
        free_text = sum(t["id"] not in words for t in s.words.values())
        limits = []
        if hasattr(s, "recognition"):
            if not s.recognition["vector"]:
                limits.append("缺少矢量原笔，扫描页待核")
            elif any(o.get("evidence", {}).get("topology") for o in g["objects"]):
                limits.append("新增设备的完整管口和流向尚未验证")
        provisional = [short(o["id"]) for o in g["objects"] if o.get("provisional")]
        if provisional:
            limits.append(f"未定类符号 {provisional}")
        if unexplained or free_text:
            limits.append(f"未归属{unexplained}笔、{free_text}词，含可能的图框与注释")
        if any(
            o["kind"] in ("instrument", "power", "instrumentLead", "dash")
            for o in g["objects"]
        ):
            limits.append("信号与联锁逻辑未验证")
        if self.draft is not None:
            limits.append("草稿未处理")
        passed = (
            ok
            and not limits
            and self.submission
            and self.submission["verdict"] == "通过"
        )
        return dict(
            scope="可识别构件、阀接口和工艺追踪",
            checks=tasks,
            acceptedScope=ok,
            sheet="通过" if passed else "待核",
            limits=limits,
        )

    def decide(self, a):
        why = a.get("why")
        require(isinstance(why, str) and why.strip(), "需要依据")
        tool = a["tool"]
        g = self.current
        s = self.s
        self.overlay = []
        if tool in ("trace", "forms", "residual", "ports") and self.draft is None:
            self.checks.add(tool)
        if tool == "ports":
            return s.ports(g)
        if tool == "trace":
            return describe_trace(g)
        if tool == "forms":
            return [
                [
                    k,
                    o["kind"],
                    o.get("name"),
                    o.get("tag"),
                    list(map(number, o["paths"])),
                    [number(v["source"]) for v in o["ports"]],
                ]
                for k, o in s.forms(g).items()
            ]
        if tool == "residual":
            obs = s.residual(g)
            self.overlay = [i for r in obs["contours"] for i in r[1]] + [
                r[2] for r in obs["segments"]
            ]
            return obs
        if tool == "audit":
            return self.audit()
        if tool == "objects":
            return inventory(g, s.box)
        if tool == "zoom":
            rect = a["rect"]
            require(
                isinstance(rect, list)
                and len(rect) == 4
                and all(type(t) in (int, float) and 0 <= t <= 100 for t in rect),
                "使用全页百分比",
            )
            x, y, b, c = [round(v * s.box[2 + j % 2] / 100) for j, v in enumerate(rect)]
            require(
                min(b - x, c - y) >= 12 and max(b - x, c - y) / min(b - x, c - y) < 30,
                "窗口过小或比例不合适",
            )
            self.box = [x, y, b, c]
            return inventory(g, self.box)
        if tool == "strokes":
            pens = [
                (i, p) for i, p in s.paths.items() if intersects(p["bbox"], self.box)
            ]
            first = a.get("offset", 0)
            require(type(first) is int and first >= 0, "offset须为非负整数")
            return dict(
                total=len(pens),
                rows=[
                    [i, p["bbox"], p["fill"] != "none", points(p)[:7]]
                    for i, p in pens[first : first + 26]
                ],
                words=[
                    [i, w["text"]]
                    for i, w in s.words.items()
                    if intersects(w["bbox"], self.box)
                ][:40],
            )
        if tool == "draft":
            require(self.draft is None, "已有草稿，请明确保留或放弃")
            candidate = edit(s, g, a["ops"], why)
            require(candidate != g, "没有变化")
            self.draft = candidate
            return dict(
                changed=[
                    k for k, v in by_id(candidate).items() if by_id(g).get(k) != v
                ],
                before=paths(g),
                after=paths(candidate),
                conflicts=s.ports(candidate),
            )
        if tool in ("commit", "discard", "undo"):
            if tool == "undo":
                require(self.stack and self.draft is None, "无可撤销版本或尚有草稿")
                self.g = self.stack.pop()
            else:
                require(self.draft is not None, "没有草稿")
                if tool == "discard":
                    self.draft = None
                    return "已放弃草稿"
                self.stack.append(self.g)
                self.g = self.draft
                self.draft = None
            self.version += 1
            self.checks.clear()
            return dict(version=self.version, delivery=paths(self.g))
        if tool == "submit":
            require(self.draft is None, "有未决草稿")
            require(
                a.get("verdict") in ["通过", "待核", "不通过"]
                and isinstance(a.get("remaining"), list),
                "需要验收结论和遗留项",
            )
            result = self.audit()
            require(sorted(a["routes"]) == sorted(paths(g)), "所报路线与当前图不一致")
            if a["verdict"] == "通过":
                require(
                    result["acceptedScope"]
                    and not result["limits"]
                    and not a["remaining"],
                    "证据不足，不能通过：" + str(result),
                )
            else:
                require(
                    a["remaining"]
                    and all(isinstance(t, str) and t.strip() for t in a["remaining"]),
                    "报告待核原因",
                )
            require("trace" in self.checks, "当前版本无追踪复查记录")
            self.submission = a
            self.finished = True
            return self.audit()
        raise ValueError("未知工具")
