"""按原文字高放大，展示框选实体和穿框线的物理端点。保留模型提交的编号原样。"""

from math import dist

from commit_raw import apply
from engineer import Engineer, dump
from graph_view import intersects
from plant import PAGE, paths, short
from raw_page import CASES, Source, by_id
from runtime import center
from sheet import near_box, number, points
from vision import args, read, save


def inside(box, p):
    return near_box(p["bbox"][:2], box) == 0 and near_box(p["bbox"][2:], box) == 0


def table(s, box):
    body = []
    crossing = []
    vertical = []
    for i, p in s.paths.items():
        if not intersects(p["bbox"], box):
            continue
        x, y, b, c = p["bbox"]
        if b - x > 1600:
            continue
        pts = points(p)
        if inside(box, p):
            if p["fill"] != "none":
                kind = "填充"
            elif len(pts) == 2 and b - x < 0.3:
                kind = "竖线"
                vertical.append((i, center(p["bbox"])))
            elif len(pts) == 2:
                kind = "直线"
            else:
                kind = "轮廓"
            body.append([i, kind, [round(k, 2) for k in (x, y, b, c)]])
        else:
            crossing.append(
                [
                    i,
                    "水平直线" if len(pts) == 2 and c - y < 0.3 else "其他",
                    [[round(u, 2), round(v, 2)] for u, v in [pts[0], pts[-1]]],
                ]
            )
    distances = [
        [
            i,
            [
                [k, round(min(dist(q, t) for t in pts), 2)]
                for k, name, pts in crossing
                if name == "水平直线"
            ],
        ]
        for i, q in vertical
    ]
    return body, crossing, distances


def task(s, g, b, kind):
    labels = [[i, w["text"]] for i, w in s.words.items() if intersects(b, w["bbox"])]
    body, cross, distance = table(s, b)
    obj = next((o for o in g["objects"] if o["kind"] == "valve" and inside(b, o)), None)
    intent = "右为当前实际工程图。左为原始PDF。以下是物理原笔数据。"
    intent += (
        "\n完全在框内[笔号,形状,左上右下] "
        + dump(body)
        + "。穿框笔画[笔号,形状,首尾点] "
        + dump(cross)
        + "。原文词号 "
        + dump(labels)
    )
    if kind == "inlet":
        intent += "\n若接续框尖端朝右且右端接管，流向是从框进入本页，为入口。现有图缺此处接续对象。"
        intent += '返回 {"kind":"inlet","body":[框号],"words":[全部入口文字的词号],"lines":[相接管号],"why":"依据"}'
    else:
        intent += "\n距离表[竖线号,各水平穿框线到该竖线中点的距离] " + dump(distance)
        intent += "。只在距离不大于0.48点时认定阀端接触。杆通向中心，只有左右两个等高的端面可接工艺管。一端或两端均可能。"
        intent += "框内若有完整阀体，body列阀体原笔号，包括M框、杆、斜线、两竖端面和全部中心填充，不含任何穿框笔画。lines列实际与阀端相接的穿框线，words只列M的词号。"
        if obj:
            intent += (
                "现有阀 "
                + short(obj["id"])
                + "，当前已接管号 "
                + dump([number(p["source"]) for p in obj["ports"]])
                + '。若有错误，replace必须填写该阀ID。若无误给 {"skip":true,"why":"原因"}。'
            )
        else:
            intent += "本处当前没有阀门记录。若原图确有阀请创建，replace填空字符串。"
        intent += '\n返回 {"kind":"valve","replace":"ID或空字符串","body":[原笔整数],"lines":[管号整数],"words":[词号整数],"why":"端面和距离"}'
    return intent + '。不能证明时返回 {"skip":true,"why":"原因"}。'


def receipt(s, kind, a, g, draft):
    msg = "你选的原笔 " + dump(a) + " 已按原位置试装。"
    if kind == "wire":
        p = points(s.paths[a["body"][0]])
        left = by_id(g)[a["instrument"]]["bbox"]
        right = by_id(g)[a["valve"]]["actuator"]
        msg += (
            "线段实际首尾点 "
            + dump(p)
            + "，仪表外框 "
            + dump(left)
            + "，执行机构外框 "
            + dump(right)
        )
        msg += "。非介质对象没有管口。全部原设备端口列表与所有工艺路线" + (
            "未变。"
            if draft["delivery"] == g["delivery"]
            and all(o["ports"] == by_id(draft)[k]["ports"] for k, o in by_id(g).items())
            else "变化。"
        )
    else:
        msg += (
            "试装前后输送路线 "
            + dump([paths(g), paths(draft)])
            + "。只核实本次原笔，与其它支路是否完整无关。"
        )
    return (
        msg
        + '根据物理坐标确认，无误则保留。返回 {"decision":"keep或undo","why":"依据"}。'
    )


def run(opt):
    for case in CASES:
        if case[:4] != "P501":
            continue
        s = Source(case[:4])
        last = opt.root.parent / "补查" / case
        g = read(last / "final.json")
        v = Engineer(opt, s, case[4:])
        work = []
        for t in read(last / "events.json"):
            if t["kind"] == "wire" and "decision" in t and not t.get("committed"):
                work.append(("wire", t["box"], t["tries"][-1]["answer"]))
            if t["kind"] == "inlet" and not any(
                o.get("role") == "in" for o in g["objects"]
            ):
                work.append(("inlet", t["box"], None))
        for w in s.words.values():
            if w["text"] == "M":
                x, y = center(w["bbox"])
                h = w["bbox"][3] - w["bbox"][1]
                work.append(
                    (
                        "valve",
                        list(
                            map(
                                round,
                                [x - 1.8 * h, y - 0.9 * h, x + 1.8 * h, y + 3 * h],
                            )
                        ),
                        None,
                    )
                )
        events = []
        for k, b, prior in work:
            row = dict(kind=k, box=b, start=len(v.logs), tries=[])
            prompt = task(s, g, b, k) if not prior else ""
            draft = g
            for j in range(1 if prior else 2):
                a = prior or v.see(g, b, "框选量距", prompt)
                rec = dict(answer=a)
                row["tries"].append(rec)
                if not a or a.get("skip"):
                    break
                try:
                    if a.get("kind") != k:
                        raise ValueError("请按格式提交")
                    draft = apply(s, g, b, a)
                    break
                except (ValueError, TypeError) as err:
                    rec["error"] = str(err)
                    prompt += (
                        "\n你的上次提案 "
                        + dump(a)
                        + "。拒绝原因 "
                        + str(err)
                        + "。请按实测数据修正。"
                    )
            if draft != g:
                save(v.root / f"draft-{row['start']}.json", draft)
                decision = v.see(draft, b, "端点复核", receipt(s, k, a, g, draft))
                row["decision"] = decision
                if decision.get("decision") == "keep" and decision.get("why"):
                    g = draft
                    row["committed"] = True
            row["end"] = len(v.logs) - 1
            events.append(row)
            save(v.root / f"step-{len(events)}.json", g)
            save(v.root / "events.json", events)
        save(v.root / "final.json", g)
        v.see(
            g,
            PAGE,
            "路线核对",
            "经图追踪器实际抵达出口的有向介质路径 "
            + dump(paths(g))
            + '。只列实际有向路径。不能推测未接通的出口。返回 {"routes":[["起点ID","中间ID","终点ID"]],"remaining":["问题"],"verdict":"通过或待核或不通过"}。',
        )


if __name__ == "__main__":
    run(args())
