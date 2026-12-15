"""从整页自报区域下钻到原始笔画。检索只按文字、尺寸和几何位置取原笔。"""

from math import dist

from commit_raw import apply
from engineer import Engineer, dump
from graph_view import intersects
from plant import PAGE, inventory, jump, paths, short
from raw_page import CASES, Source
from runtime import center
from sheet import near_box, number, points
from vision import args, read, save

PROMPTS = {
    "mark": """检查仪表旁尚未入图的独立三角标记。若确有，按每个标记单独登记，选全三角本身的所有笔画，含原位重描、实心填充旁的细描边。不要把延伸的引线、仪表横隔线计入。owner为所贴仪表ID。tip为尖端所在方向up或down，fill为空心open或实心solid。{"kind":"mark","owner":"仪表ID","body":[全部整数笔号],"tip":"方向","fill":"填充","why":"依据"}""",
    "wire": """检查仪表轮廓和执行机构外框之间是否少了直接相接的非介质短直线。若确实缺失，只登记从仪表外缘直接到执行机构M外框的单笔直线。电源折线、穿过仪表自身的线、执行机构右侧出线、阀体管段不能用。{"kind":"wire","instrument":"仪表ID","valve":"带执行机构的阀ID","body":[原始整数线号],"why":"两端证据"}""",
    "valve": """检查M及其下方是否有工艺阀。若缺失则自行组装。若已有阀则按原图复核现有接管，需要改动时replace填已有阀ID，新增时replace为空字符串。body只选完整阀体，含M外框、杆、左右端面、斜线和所有中心填充。words只填M原文整数词号。lines只填触及左右端面中点的介质管号，只有一端实接就只填那一根。不得跨越任何空隙，不要把连接M框的线当介质管。{"kind":"valve","body":[原笔编号],"words":[词号],"lines":[接管线号],"replace":"已有阀ID或空字符串","why":"端面和接管依据"}""",
    "inlet": """从箭形接续框和接管核对是否缺少入口，确有才新增。body为接续箭框本身，words为该框完整标注的全部词号，lines为接触框尖的管号。{"kind":"inlet","body":[框号],"words":[词号],"lines":[管号],"why":"原图依据"}""",
}


def windows(s, case, g, first):
    requests = []
    for hint in first.get("inspect", []):
        try:
            requests.append((jump(hint["rect"]), hint["why"]))
        except (ValueError, KeyError):
            continue

    def priority(box):
        pt = center(box)
        return next(
            (j for j, (b, _) in enumerate(requests) if near_box(pt, b) == 0),
            len(requests),
        )

    tasks = []
    if case == "P401现图":
        # 所有仪表按同一行就近分窗，不按参考笔号选取。
        groups = []
        for o in sorted(
            g["objects"], key=lambda t: (round(center(t["bbox"])[1]), t["bbox"][0])
        ):
            if o["kind"] != "instrument":
                continue
            x, y, b, c = o["bbox"]
            if not groups or abs(groups[-1][1] - y) > 4 or b - groups[-1][0] > 305:
                groups.append([x, y, b, c])
            else:
                groups[-1][2] = b
        for x, y, b, c in groups:
            area = [round(x - 24), round(y - 15), round(b + 24), round(c + 40)]
            if any(
                3 < p["bbox"][2] - p["bbox"][0] < 15
                and 3 < p["bbox"][3] - p["bbox"][1] < 15
                and intersects(p["bbox"], area)
                for p in s.paths.values()
            ):
                tasks.append(("mark", area))
    else:
        for w in s.words.values():
            if w["text"] != "M":
                continue
            x, y = map(round, center(w["bbox"]))
            kind = "wire" if case == "P501现图" else "valve"
            tasks.append(
                (kind, [x - (134 if kind == "wire" else 60), y - 49, x + 62, y + 65])
            )
            if kind == "wire":
                tasks.append(("valve", [x - 60, y - 49, x + 62, y + 65]))
        if not any(o.get("role") == "in" for o in g["objects"]):
            # 从未终结的原实线向两端检查小型接续框，允许超出模型初查范围。
            for p in s.paths.values():
                pts = points(p)
                if (
                    len(pts) == 7
                    and pts[0] == pts[-1]
                    and p["bbox"][2] - p["bbox"][0] > 35
                    and any(
                        dist(t, q) < 0.48
                        for t in pts
                        for line in s.lines
                        for q in [line["a"], line["b"]]
                    )
                ):
                    if not any(p["id"] in o["paths"] for o in g["objects"]):
                        x, y = map(round, center(p["bbox"]))
                        tasks.append(("inlet", [x - 120, y - 58, x + 120, y + 72]))
    for kind, box in sorted(tasks, key=lambda t: priority(t[1])):
        j = priority(box)
        yield kind, box, requests[j][1] if j < len(requests) else None


def evidence(s, g, box, kind):
    used = {
        number(p)
        for o in g["objects"]
        for p in o["paths"] + [v["path"] for v in o.get("contacts", [])]
    }
    rows = []
    for i, p in s.paths.items():
        if not intersects(p["bbox"], box):
            continue
        x, y, b, c = p["bbox"]
        if b - x > 1800 or c - y > 1200:
            continue
        if kind == "mark" and (i in used or max(b - x, c - y) > 21):
            continue
        if kind == "wire" and i in used:
            continue
        pts = points(p)
        if not pts:
            continue
        form = (
            "填充"
            if p["fill"] != "none"
            else ("曲线" if "C" in p["commands"] else "描线")
        )
        if len(pts) > 8 or form == "曲线":
            pts = [(x, y), (b, c)]
            form += "外框"
        rows.append([i, form, [[round(u, 2), round(v, 2)] for u, v in pts[:8]]])
    labels = [
        [i, t["text"], list(map(round, center(t["bbox"])))]
        for i, t in s.words.items()
        if t["text"] != "o" and intersects(box, t["bbox"])
    ]
    objects = [
        [
            short(o["id"]),
            o["kind"],
            o["tag"],
            list(map(lambda x: round(x, 2), o["bbox"])),
            [number(v["source"]) for v in o["ports"]],
            o.get("actuator"),
        ]
        for o in g["objects"]
        if intersects(box, o["bbox"])
    ]
    rows.sort(key=lambda r: (min(v[0] for v in r[2]), min(v[1] for v in r[2])))
    return (
        "以下使用全页PDF点，纵坐标向下。放大框 "
        + dump(box)
        + "。当前图[ID,类别,位号,外框,介质管号,M框] "
        + dump(objects)
        + "。原文[词号,字,中心] "
        + dump(labels)
        + "。原笔[号,绘制,点列] "
        + dump(rows)
    )


def trace_edit(v, g, kind, box, reason):
    s = v.sheet
    start = len(v.logs)
    msg = (
        "你的整页初查 "
        + str(reason or "未选择本处，由全页原笔检索补查")
        + "。以当前局部证据为准。"
        + PROMPTS[kind]
    )
    msg += (
        "\n"
        + evidence(s, g, box, kind)
        + '\n返回 {"ops":[操作对象]}，没有改动返回 {"ops":[],"why":"原因"}。不得抄写不存在的编号。'
    )
    stage = dict(kind=kind, box=box, focus=reason, start=start, tries=[])
    candidate = g
    for i in range(2):
        ans = v.see(g, box, "按原笔提交" if not i else "重新提交", msg)
        errors = []
        candidate = g
        ops = ans.get("ops")
        if not isinstance(ops, list) or len(ops) > 12:
            errors.append("操作数组无效")
        else:
            for a in ops:
                try:
                    if not isinstance(a, dict) or a.get("kind") != kind:
                        raise ValueError("操作类型错误")
                    candidate = apply(s, candidate, box, a)
                except (ValueError, TypeError) as err:
                    errors.append([a, str(err)])
        stage["tries"].append(dict(answer=ans, errors=errors))
        if not errors or candidate != g:
            break
        msg += "\n上次拒绝原因 " + dump(errors) + "。请对照原始坐标纠正或放弃。"
    if candidate != g:
        changed = [o for o in candidate["objects"] if o not in g["objects"]]
        save(v.root / f"draft-{start}.json", candidate)
        before, after = paths(g), paths(candidate)
        delta = dict(
            added=[p for p in after if p not in before],
            lost=[p for p in before if p not in after],
        )
        inspect = "只复核本次已通过几何检查的局部修改。不得因其他未恢复支路或未建信号线撤回本次正确操作。"
        inspect += (
            "本次拟写入对象 "
            + dump(changed)
            + "。有向路径变化 "
            + dump(delta)
            + "。不跨接M框与阀体。"
        )
        inspect += '返回 {"decision":"keep或undo","why":"具体依据"}。'
        review = v.see(candidate, box, "试装复核", inspect)
        stage.update(decision=review, delta=delta)
        if review.get("decision") == "keep" and review.get("why"):
            g = candidate
            stage["committed"] = True
    stage["end"] = len(v.logs) - 1
    return g, stage


def run(opt):
    for case in CASES:
        s = Source(case[:4])
        g = s.start(case)
        v = Engineer(opt, s, case[4:])
        first = read(opt.root.parent / "初查" / case / "calls.json")[0]["answer"]
        tasks = list(windows(s, case, g, first))
        save(v.root / "windows.json", tasks)
        actions = []
        for kind, box, reason in tasks:
            g, event = trace_edit(v, g, kind, box, reason)
            actions.append(event)
            save(v.root / f"step-{len(actions)}.json", g)
            save(v.root / "events.json", actions)
        save(v.root / "final.json", g)
        v.see(
            g,
            PAGE,
            "整页验收",
            "整页独立复查现图。当前对象、位置与实接线号 "
            + dump(inventory(g, PAGE))
            + "。逐条给出实际接通的有向输送路径ID序列，入口或罐起，罐或出口止。不能按相似性补齐。"
            '返回 {"routes":[["起点ID","中间ID","终点ID"]],"remaining":["遗漏与未决处"],"verdict":"通过或待核或不通过"}。',
        )


if __name__ == "__main__":
    run(args())
