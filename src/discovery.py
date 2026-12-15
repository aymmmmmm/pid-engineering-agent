"""不提供缺件候选，由模型在原图和当前图上定位、自行选择原笔。"""

import argparse
import os
from math import dist
from pathlib import Path
from shutil import copyfile

from PIL import Image

from agent import Client, dump, snapshot
from commit_raw import require
from drawing_tools import Desk, Page, describe_trace, rebuild_all
from graph_view import commands, frame, intersects
from pen_review import assemble, expand, measurements, occupied
from plant import inventory, paths, short
from runtime import union
from sheet import points
from vision import read, save

GOAL = (
    "找出重建遗漏的工程对象、构件和实际连接，按原笔修复，检查全页分区及所有输送路线。"
)
GUIDE = "左A原图右B当前重建，蓝色为对象，绿色为输送路径。坐标均为所示窗口内百分比。只依原图，不猜运行状态，不能穿过中间对象，也不能把信号接入介质。"


def survey(goal, s, g):
    return f"""{goal}
{GUIDE}
这是你第一次看图。请自主规划，逐区对照。只列出原图确实画有、在B中缺失的具体工程对象、内部构件、符号或直接连线。检查主设备及仪表。排除标题、注释和图框。一个构件描述它归属的现有编号，一根连线写最相邻两端编号及线型和走向。不同编号分别写，不泛称一批。没有归属的独立新对象用空数组及局部区域定位。不要照抄现有清单。后续可自选区域看细节、测原笔、改图、追管线、撤销和验收。
现有对象[编号,类型,标注,中心,管口笔号,所属] {dump(inventory(g, s.box))}
已存在的输送路线 {dump(paths(g))}
返回 {{"plan":"调查计划","findings":[{{"kind":"自己命名缺失的工程内容","ends":["归属ID或两端ID分列"],"shape":"可核实的形状或线型、方位","rect":[左,上,右,下]}}]}}"""


DRAFT = """试改。objects为编号、类型、位号、坐标框、执行器。raw按原笔号索引，值是[形状,左,上,右,下,线宽,最长单笔长度]，均为PDF点。填ops数组，每项必须自定kind、ends、pens。pens复制raw的键名，不能填坐标或线宽，逗号分列，连续区间用短横线。不要照搬失败操作。
divider 宽六边形仪表的单笔中央横分隔线，ends=[归属ID]。
panel 仪表外方框与中间横线共2笔，ends=[单个归属ID]。
internal 池中两片相对交错隔板，ends=[单个归属ID]。
dash 直接连接仪表与仪表/传感器/阀执行器的非介质虚线，ends=[实接的两端ID]，允许跨仪表三角标志或一次折转，转弯要两段原笔。每段至少3笔，每笔长度4至12，宽0.55至0.85，间距4至5。排除超过12的长笔。其它类型列为待核。"""


def rect(s, a, default):
    if "zone" in a:
        z = a["zone"]
        require(type(z) is int and 1 <= z <= 4, "分区为1至4")
        x, y = (z - 1) % 2 * 50, (z - 1) // 2 * 50
        a = dict(rect=[x, y, x + 50, y + 50])
    if "rect" not in a:
        return default
    r = a["rect"]
    require(
        isinstance(r, list)
        and len(r) == 4
        and all(type(n) in (float, int) and 0 <= n <= 100 for n in r),
        "坐标无效",
    )
    b = [n * s.box[2 + i % 2] / 100 for i, n in enumerate(r)]
    require(b[2] - b[0] >= 10 and b[3] - b[1] >= 10, "范围太小或颠倒")
    return b


class Review:
    def __init__(self, s, g, goal):
        self.s, self.base, self.g, self.goal = s, g, g, goal
        self.box = s.box
        self.zones = {z: rect(s, dict(zone=z), None) for z in range(1, 5)}
        self.reviews = {}
        self.pending = None
        self.seen = set()
        self.stack = []
        self.draft = None
        self.trace = None
        self.submission = None
        self.last = {}
        self.recent = []
        self.readings = {}
        self.rejected = {}
        self.accepted = []
        self.plan = ""
        self.initial = None
        self.trials = 0
        self.scope = None
        self.open_items = []

    @property
    def current(self):
        return self.draft or self.g

    def prompt(self, left):
        if self.initial is None:
            return survey(self.goal, self.s, self.g)
        taken = occupied(self.current)
        rows = []
        for spec, row in self.readings.items():
            ids = expand(spec)
            if taken.intersection(ids):
                continue
            lengths = [
                dist(*points(self.s.paths[i]))
                for i in ids
                if len(points(self.s.paths[i])) == 2
            ]
            rows.append(row + [round(max(lengths), 1) if lengths else None])
        todo = sorted(self.zones.keys() - self.reviews.keys() - {self.pending})
        need = len(todo) + int(not self.trace) + 1
        options = {}
        if self.draft:
            options.update(keep="保留刚刚看过并确认正确的部分", drop="放弃整批草稿")
        else:
            for z in todo:
                options[f"view{z}"] = (
                    "核查并测量" + ["左上", "右上", "左下", "右下"][z - 1] + "区"
                )
            if not self.trace:
                options["trace"] = "追踪当前版本全部介质路线，测量阀体端口"
            if not todo and self.trace:
                options["finish"] = (
                    "提交本版验收结果，附routes为输送路线ID二维数组、verdict=通过/待核/不通过、remaining=具体遗留项数组"
                )
            if self.stack and left > need + 1:
                options["undo"] = "撤销上次保留"
            if rows and self.trials < 2 and left > need + 1:
                options["draft"] = DRAFT
                options["record"] = (
                    "登记未支持的任意新对象，填label自定义类型和pens原笔号字符串，可无现有归属。供后续独立核对，不能改变工艺路线。"
                )
        if (
            left > need + 2
            and self.recent[-1:] != ["read"]
            and self.recent[-5:].count("read") < 2
        ):
            options["read"] = (
                "放大测量自选局部，另填rect=[左,上,右,下]全页百分比，可用offset翻页"
            )
        self.scope = set(options)
        state = dict(
            task=self.plan if not self.rejected else self.goal,
            reviewed=self.reviews,
            delivery=self.trace,
            remainingCalls=left,
            viewPDF=self.box,
            recorded=[o["label"] for o in self.open_items],
            new=[
                (short(o["id"]), o["kind"])
                for o in self.g["objects"][len(self.base["objects"]) :]
            ],
        )
        if self.draft:
            state.update(draft=self.accepted)
        if "draft" in options or self.draft:
            state["objects"] = [
                [
                    short(o["id"]),
                    o["kind"],
                    o.get("tag"),
                    [round(v, 1) for v in o["bbox"]],
                    o.get("actuator"),
                ]
                for o in self.current["objects"]
                if o["kind"] not in ("directionMark", "instrumentLead", "power")
            ]
        if "draft" in options:
            visible = {row[0]: row[1:] for row in rows[-65:]}
            self.seen.update(i for spec in visible for i in expand(spec))
            state.update(raw=visible, failed=list(self.rejected.items())[-10:])
            state["visualHypotheses"] = [
                (o.get("kind"), o.get("ends"))
                for o in self.initial["findings"][:40]
                if isinstance(o, dict)
            ]
        if isinstance(self.last, dict) and "rejected" in self.last:
            state["error"] = self.last["rejected"]
        if isinstance(self.last, dict) and "ports" in self.last:
            state["check"] = self.last
        task = "自行决定调查优先级。优先解决有原笔依据的漏项，保留必要的分区验收时间。"
        if self.pending:
            task += f"当前图已显示分区{self.pending}，回复必须附review字符串写清该区实际差异。"
        if self.draft:
            task += "右图是draft中试装成功的部分。看图后决定保留或放弃。"
        elif "draft" in options:
            task += "对照raw的绝对坐标和objects外框寻找相接的编号。若发现漏件，优先批量draft，不同类型一起尝试，每项单独检查。跨区长线也可在本区修复。"
        return f"""{self.goal}
{GUIDE}
图纸状态 {dump(state)}
仅可从以下工具中选一个 {dump(options)}
{task}
仅返回JSON {{"tool":"选用的工具名","why":"依据","plan":"下一步", ...所需附加字段}}，draft必须附ops数组，每项字段为kind, ends, pens。"""

    def change(self, g):
        changed = (g if len(g["objects"]) > len(self.g["objects"]) else self.g)[
            "objects"
        ][min(len(g["objects"]), len(self.g["objects"])) :]
        for z, b in self.zones.items():
            if any(intersects(o["bbox"], b) for o in changed):
                self.reviews.pop(z, None)
        self.g = g
        self.pending = None
        self.trace = self.draft = None
        self.trials = 0
        self.readings.clear()

    def act(self, a):
        if self.initial is None:
            require(isinstance(a.get("findings"), list), "请给出目视假设")
            self.initial = a
            self.plan = a.get("plan")
            return "目视假设已保存，自行选择下一项工具。"
        t = a["tool"]
        require(isinstance(a.get("why"), str) and a["why"].strip(), "需说明判断")
        review = a.get("review")
        if isinstance(review, (dict, list)) and review:
            review = dump(review)
        if self.pending and isinstance(review, str) and review.strip():
            self.reviews[self.pending] = review
            self.pending = None
        if self.scope is not None:
            require(t in self.scope, "请改选列表内的工具")
        if t in ("view1", "view2", "view3", "view4"):
            a = dict(a, zone=int(t[-1]))
            t = "view"
        self.plan = a.get("plan", self.plan)
        self.recent.append(t)
        if self.draft:
            require(t in ("keep", "drop", "view", "read"), "请先处理草稿")
        if t in ("view", "read"):
            if t == "read":
                require("rect" in a and "zone" not in a, "自选局部请提供rect")
            box = rect(self.s, a, self.box)
            if t == "view" or "rect" in a:
                require(
                    self.box != box
                    or (not self.pending and a.get("zone") not in self.reviews),
                    "已经显示该视图，原笔见raw。请改用其他操作",
                )
                self.box = box
                self.pending = a.get("zone") if t == "view" and not self.draft else None
            self.trials = 0
            rows = measurements(self.s, self.current, box)
            rows.sort(
                key=lambda row: max(row[4] - row[2], row[5] - row[3]), reverse=True
            )
            start = a.get("offset", 0)
            require(type(start) is int and start >= 0, "offset无效")
            shown = rows[start : start + 55]
            for row in shown:
                self.readings.pop(row[0], None)
                self.readings[row[0]] = row
                if self.scope is None:
                    self.seen.update(expand(row[0]))
            return dict(measured=box, total=len(rows), start=start, shown=len(shown))
        if t == "record":
            self.trials += 1
            ids = expand(a["pens"])
            require(
                set(ids) <= self.seen and not occupied(self.g).intersection(ids),
                "只能登记已读未占用原笔",
            )
            require(
                isinstance(a["label"], str) and a["label"].strip(), "需自定工程对象名称"
            )
            obj = dict(
                label=a["label"],
                paths=[self.s.paths[i]["id"] for i in ids],
                bbox=union(self.s.paths[i]["bbox"] for i in ids),
                why=a["why"],
                version=snapshot(self.g),
            )
            require(
                not any(o["paths"] == obj["paths"] for o in self.open_items), "已记录"
            )
            self.open_items.append(obj)
            return "已保存原笔和位置，待独立核对"
        if t == "draft":
            self.trials += 1
            g = self.g
            result = []
            require(
                isinstance(a["ops"], list) and 0 < len(a["ops"]) <= 30, "需提供操作数组"
            )
            for op in a["ops"]:
                try:
                    g = assemble(self.s, g, op, self.seen)
                    result.append([op, short(g["objects"][-1]["id"])])
                except (KeyError, ValueError, TypeError, IndexError) as e:
                    result.append([op, "拒绝 " + str(e)])
            if g is not self.g:
                self.draft = g
                b = union(o["bbox"] for o in g["objects"][len(self.g["objects"]) :])
                self.box = [
                    max(0, b[0] - 60),
                    max(0, b[1] - 60),
                    min(self.s.box[2], b[2] + 60),
                    min(self.s.box[3], b[3] + 60),
                ]
                self.pending = None
            self.accepted = []
            for op, reason in result:
                if reason.startswith("拒绝"):
                    if isinstance(op, dict):
                        self.rejected[str(op.get("pens"))] = reason
                else:
                    self.accepted.append([reason, op])
            return result
        if t in ("keep", "drop"):
            require(self.draft, "无草稿")
            if t == "keep":
                self.stack.append(self.g)
                self.change(self.draft)
            self.draft = None
            return "已保留" if t == "keep" else "已放弃"
        if t == "undo":
            require(self.stack, "无可撤销修改")
            self.change(self.stack.pop())
            return "已撤销"
        if t == "trace":
            g = rebuild_all(self.s, self.g["objects"])
            self.trace = describe_trace(g)
            return dict(
                ports=self.s.ports(g),
                existingLinksOK=all(
                    g[k] == self.base[k] for k in ("links", "routes", "delivery")
                ),
            )
        if t == "finish":
            require(
                self.trace and self.reviews.keys() == self.zones.keys(),
                "缺本版追踪或分区核验",
            )
            require(
                a["routes"] == paths(self.g)
                and a["verdict"] in ["待核", "通过", "不通过"]
                and isinstance(a["remaining"], list),
                "路线或结论字段不符",
            )
            self.submission = a
            return "已提交"
        raise ValueError("工具名无效")


def run(s, g, original, client, root, budget, goal):
    book = Review(s, g, goal)
    history = []
    save(root / "start.json", g)
    for step in range(budget):
        before = book.current
        box = book.box
        img = frame(original, s, before, box, True)
        visual = (
            book.initial is None
            or not book.recent
            or book.recent[-1] in ("view", "undo", "keep", "drop", "read")
            or book.pending is not None
            or bool(book.draft)
        )
        a = client.next(img, book.prompt(budget - step), step, visual)
        try:
            book.last = book.act(a)
        except (KeyError, ValueError, TypeError, IndexError) as e:
            book.last = dict(rejected=str(e))
        history.append(
            dict(
                action=a,
                result=book.last,
                box=box,
                before=snapshot(before),
                after=snapshot(book.current),
                formal=snapshot(book.g),
                version=len(book.stack),
            )
        )
        save(root / "history.json", history)
        if book.submission:
            break
    desk = Desk(s, book.g)
    desk.submission = book.submission
    desk.draft = book.draft
    desk.checks.update(["forms", "ports", "residual"])
    if book.trace:
        desk.checks.add("trace")
    audit = desk.audit()
    if (
        book.open_items
        or not book.submission
        or book.submission["remaining"]
        or not book.initial
    ):
        audit["sheet"] = "待核"
    result = dict(book.g, review=audit["sheet"])
    save(root / "final.json", result)
    frame(original, s, result, s.box, True).save(root / "final.png")
    (root / "final.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s.box[2]} {s.box[3]}">{commands(s, result, s.box)}</svg>'
    )
    save(
        root / "report.json",
        dict(
            steps=len(history),
            delivery=paths(book.g),
            stop="submitted" if book.submission else "budget",
            reviews=book.reviews,
            proposed=book.open_items,
            trace=book.trace,
            model=book.submission,
            independent=audit,
            pendingDraft=bool(book.draft),
            preserved=all(result[k] == g[k] for k in ("links", "routes", "delivery"))
            and result["objects"][: len(g["objects"])] == g["objects"],
        ),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("start", type=Path, help="agent.py 保存的单页结果目录")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--goal", default=GOAL)
    p.add_argument("--budget", type=int, default=20)
    p.add_argument("--cache", type=Path)
    p.add_argument("--live", action="store_true")
    p.add_argument("--timeout", type=int, default=480)
    args = p.parse_args()
    if args.live and (
        not os.environ.get("PID_MODEL_URL") or args.cache or args.timeout < 1
    ):
        p.error("DSH 实跑需 PID_MODEL_URL 和正数超时，不使用历史缓存")
    if args.budget < 1 or (not args.live and not args.cache):
        p.error("需正数上限，指定离线 --cache 或显式 --live")
    s = Page(read(args.start / "raw-paths.json"))
    g = read(args.start / "final.json")
    require(
        all(g["source"][k] == s.raw[k] for k in ("sha256", "page", "width", "height")),
        "图纸来源不符",
    )
    require(
        all(v == g[k] for k, v in rebuild_all(s, g["objects"]).items()),
        "起始图与重追结果不一致",
    )
    args.out.mkdir(parents=True, exist_ok=False)
    if (args.start / "viewer.html").is_file():
        copyfile(args.start / "viewer.html", args.out / "viewer.html")

    with Image.open(args.start / "source.png") as image:
        require(image.size == tuple(round(3 * x) for x in s.box[2:]), "原图尺寸不符")
        if args.live:
            from run_dsh import start_session

            for filename in ("raw-paths.json", "source.png"):
                copyfile(args.start / filename, args.out / filename)
            return start_session(args.out, s, g, args.goal, args.budget, args.timeout)
        run(
            s,
            g,
            image,
            Client(args.out, args.cache, False),
            args.out,
            args.budget,
            args.goal,
        )


if __name__ == "__main__":
    main()
