"""在重建图上临时标出原笔。模型选择主体、归属和端点，程序只试装它明确提交的修改。"""

from math import dist

from commit_raw import apply
from engineer import Engineer, dump
from graph_view import frame, intersects
from inspect_raw import PROMPTS
from plant import PAGE, inventory, paths, short
from raw_page import CASES, Source
from runtime import center
from sheet import number, points
from vision import args, digest, read, save


def raw_rows(s, g, kind, box):
    busy = {
        number(p)
        for o in g["objects"]
        for p in o["paths"] + [c["path"] for c in o.get("contacts", [])]
    }
    busy.update(number(p) for e in g["links"] for p in e["paths"])
    rows = []
    for i, p in s.paths.items():
        if not intersects(box, p["bbox"]):
            continue
        x, y, b, c = p["bbox"]
        if b - x > 1400 or c - y > 1400:
            continue
        if kind in ("mark", "wire") and i in busy:
            continue
        if kind == "mark" and max(b - x, c - y) > 23:
            continue
        pts = points(p)
        if not pts:
            continue
        if p["fill"] != "none":
            name = "填充"
        elif "C" in p["commands"]:
            name = "曲线"
        elif len(pts) == 2:
            name = "横" if c - y < 0.3 else "竖" if b - x < 0.3 else "斜"
        else:
            name = "闭合" if dist(pts[0], pts[-1]) < 0.3 else "折线"
        if kind == "mark":
            geo = [[round(v, 2) for v in t] for t in pts[:4]]
        else:
            geo = [round(v, 2) for v in p["bbox"]]
        rows.append([i, name, geo])
    return sorted(rows, key=lambda r: (r[1], r[0]))


def focus(s, g, windows):
    for k, b, _ in windows:
        if k == "mark":
            for o in g["objects"]:
                x, y = map(round, center(o["bbox"]))
                if o["kind"] != "instrument" or not (
                    b[0] <= x <= b[2] and b[1] <= y <= b[3]
                ):
                    continue
                if any(
                    t.get("peer") == o["id"] and t["kind"] == "directionMark"
                    for t in g["objects"]
                ):
                    continue
                yield k, [x - 26, y - 25, x + 26, y + 39]
        elif k == "wire":
            yield k, [b[0] + 44, b[1] + 23, b[2] - 35, b[3] - 30]
        else:
            yield k, b


def review(v, g, k, b):
    s = v.sheet
    rows = raw_rows(s, g, k, b)
    objects = [
        [
            short(o["id"]),
            o["kind"],
            o["tag"],
            o["bbox"],
            o.get("actuator"),
            [number(c["source"]) for c in o["ports"]],
        ]
        for o in g["objects"]
        if intersects(o["bbox"], b)
    ]
    labels = [
        [i, t["text"]]
        for i, t in s.words.items()
        if intersects(b, t["bbox"]) and t["text"] != "o"
    ]
    msg = "左边是原图，右边蓝色为现有对象，绿色为当前介质路线。"
    if k in ("mark", "wire"):
        msg += "右边橙色是尚未入图的原笔。橙色不属于已建对象，仔细判断哪些需要新增。"
    else:
        msg += "右边额外显示橙色原笔层供测量，现状必须查对象表。"
    msg += (
        PROMPTS[k]
        + "\n现图[ID,类型,位号,主体外框,执行机构外框,当前介质线] "
        + dump(objects)
    )
    msg += (
        "\n只用ID如E加数字引用现有实体，不能用位号代替ID。原始词号 "
        + dump(labels)
        + "。PDF坐标向下增加。"
    )
    msg += (
        "原笔[编号,形状," + ("点列" if k == "mark" else "左上右下") + "] " + dump(rows)
    )
    if k == "valve":
        probes = [
            (i, round((p[1] + p[3]) / 2, 2))
            for i, t, p in rows
            if t == "竖" and 12 < p[3] - p[1] < 25
        ]
        msg += (
            "\n所有局部竖线的中点高度 "
            + dump(probes)
            + "。用两个同高竖线的中点核接管，横线高度不同就不能接。M框的高度不是阀端高度。"
        )
    msg += '\n直接返回一个操作对象，无需数组。如不改则返回 {"skip":true,"why":"原因"}。'
    event = dict(kind=k, box=b, start=len(v.logs), tries=[])
    draft = g
    for i in range(2):
        v.image = frame(v.original, s, g, b, True, dict(body=[r[0] for r in rows]))
        v.size = v.image.size
        ans = v.ask(
            msg,
            area=b,
            stage="原笔复看" if not i else "纠正",
            version=digest(dump(g).encode()),
        )
        rec = dict(answer=ans)
        event["tries"].append(rec)
        if not ans or ans.get("skip"):
            break
        try:
            if ans.get("kind") != k:
                raise ValueError("请按指定结构提交")
            draft = apply(s, g, b, ans)
            break
        except (ValueError, TypeError) as ex:
            rec["error"] = str(ex)
            msg += (
                "\n原操作 " + dump(ans) + " 被拒绝。原因 " + str(ex) + "。请重新提交。"
            )
    if draft != g:
        save(v.root / f"draft-{event['start']}.json", draft)
        added = [o for o in draft["objects"] if o not in g["objects"]]
        msg = (
            "已关闭橙色原笔层。只核对本次修改 "
            + dump(added)
            + "。现在实际整页有向路线 "
            + dump(paths(draft))
        )
        msg += '。未处理区域不作为本次撤回依据。非介质线不得产生介质管口。返回 {"decision":"keep或undo","why":"具体依据"}。'
        decision = v.see(draft, b, "原笔复核", msg)
        event["decision"] = decision
        if decision.get("decision") == "keep" and decision.get("why"):
            event["committed"] = True
            g = draft
    event["end"] = len(v.logs) - 1
    return g, event


def run(opt):
    for case in CASES:
        folder = opt.root.parent / "实跑" / case
        g = read(folder / "final.json")
        s = Source(case[:4])
        v = Engineer(opt, s, case[4:])
        actions = []
        for k, b in list(focus(s, g, read(folder / "windows.json"))):
            g, event = review(v, g, k, b)
            actions.append(event)
            save(v.root / f"step-{len(actions)}.json", g)
            save(v.root / "events.json", actions)
        save(v.root / "final.json", g)
        v.see(
            g,
            PAGE,
            "工具验收",
            "按实际追踪结果核查路线 "
            + dump(paths(g))
            + "。当前图 "
            + dump(inventory(g, PAGE))
            + '。仅报实际接通的有向终点路线，不能凭对称补线。返回 {"routes":[["起点ID","中间ID","终点ID"]],"remaining":["未解决事项"],"verdict":"通过或待核或不通过"}。',
        )


if __name__ == "__main__":
    run(args())
