"""只校验调用者选定的原笔，不枚举、补选或预装对象。"""

from math import dist
import re

from commit_raw import require
from drawing_tools import rebuild_all
from field_geometry import segment
from graph_view import intersects
from inline_symbols import on_shell, process_layer
from pen_review import expand, occupied, free_text
from plant import short
from raw_page import by_id
from runtime import center, dimensions, union
from sheet import number, points


def detail(s, g, box):
    """同一窗口同时返回未归属笔画和已连接的管段。"""
    require(
        len(box) == 4
        and 0 <= box[0] < box[2] <= s.box[2]
        and 0 <= box[1] < box[3] <= s.box[3],
        "范围须为 PDF 点坐标",
    )
    require(min(dimensions(box)) >= 8, "窗口过小")
    used = occupied(g)

    def describe(p):
        vs = segment(p)
        shape = (
            "curve"
            if "C" in p["commands"]
            else "line"
            if len(vs) == 2
            else "closed"
            if vs and vs[0] == vs[-1]
            else "path"
        )
        return [shape, *[round(v, 2) for v in p["bbox"]], p.get("layer", ""), len(vs)]

    rows = {
        k: describe(p)
        for k, p in s.paths.items()
        if k not in used and intersects(box, p["bbox"])
    }
    require(len(rows) <= 180, "窗口超出180笔，请缩小范围")
    lines = {k for e in g["links"] for k in e["paths"]}
    return dict(
        box=box,
        pens=rows,
        mains={
            number(k): describe(s.paths[number(k)])
            for k in sorted(lines)
            if intersects(box, s.paths[number(k)]["bbox"])
        },
        text=[
            [w["text"], *map(lambda v: round(v, 2), center(w["bbox"]))]
            for w in free_text(s, g)
            if intersects(box, w["bbox"])
        ],
        objects={
            short(o["id"]): [o["kind"], *o["bbox"]]
            for o in g["objects"]
            if intersects(box, o["bbox"])
        },
    )


def label(s, g, box, pattern):
    labels = [
        w
        for w in free_text(s, g)
        if re.fullmatch(pattern, w["text"])
        and box[0] < center(w["bbox"])[0] < box[2]
        and box[1] < center(w["bbox"])[1] < box[3]
    ]
    require(len(labels) == 1, "轮廓内没有唯一的未归属原文")
    return labels[0]


def component(kind, body, word=None):
    return dict(
        kind=kind,
        id=body[0]["id"],
        bbox=union(p["bbox"] for p in body),
        paths=[p["id"] for p in body],
        source="Agent",
        ports=[],
        words=[word["id"]] if word else [],
        name=word["text"] if word else "",
        tag="",
    )


def round_frame(p, eps):
    """四段四分之一圆弧，端点和控制点都须符合圆形。"""
    xy = points(p)
    if len(xy) != 13 or p["commands"].count("C") != 4 or dist(xy[0], xy[-1]) > eps:
        return False
    x, y = center(p["bbox"])
    w, h = dimensions(p["bbox"])
    if abs(w - h) > eps or w < 8 * eps:
        return False
    radius = w / 2
    endpoints = [(x + radius, y), (x, y + radius), (x - radius, y), (x, y - radius)]
    for order in (endpoints, endpoints[::-1]):
        for shift in range(4):
            vertices = order[shift:] + order[:shift]
            expected = [vertices[0]]
            for (u, v), (a, b) in zip(vertices, vertices[1:] + vertices[:1]):
                expected.extend(
                    [
                        (u + 0.552285 * (a - x), v + 0.552285 * (b - y)),
                        (a + 0.552285 * (u - x), b + 0.552285 * (v - y)),
                        (a, b),
                    ]
                )
            if all(dist(a, b) < eps for a, b in zip(expected, xy)):
                return True
    return False


def drive(s, g, owner, pens, eps):
    pump = by_id(g).get(owner)
    require(pump and pump["kind"] == "pump", "必须指定已有泵编号")
    require(
        not any(
            o["kind"] == "motor" and o.get("peer") == pump["id"] for o in g["objects"]
        ),
        "泵已有电机",
    )
    require(len(pens) == 2, "电机须提交闭合框与轴两笔")
    stem, frame = sorted(pens, key=lambda p: len(segment(p)) != 2)
    profile = pump.get("evidence", {}).get("drive")
    if profile:
        require(
            [number(frame["id"]), number(stem["id"])] == profile, "轴和电机不属于此泵"
        )
        word = label(s, g, frame["bbox"], "M")
        from part_graph import geometry
        from ownership import plan

        row = plan(geometry(s)).get(number(pump["id"]))
        require(row and row["drive"] == profile, "驱动与原图不一致")
        a, b = sorted(segment(stem), key=lambda p: dist(p, center(frame["bbox"])))
        o = component("motor", [frame], word)
        o.update(
            peer=pump["id"],
            contacts=[dict(path=stem["id"], point=a, end=b)],
            process=False,
        )
        return [o]
    circular = round_frame(frame, eps)
    vs = segment(frame)
    w, h = dimensions(frame["bbox"])
    require(
        circular
        or len(vs) == 5
        and vs[0] == vs[-1]
        and len(set(vs)) == 4
        and 0.8 * h < w < 1.25 * h
        and all(
            min(abs(a - b) for a, b in zip(u, v)) < eps for u, v in zip(vs, vs[1:])
        ),
        "电机框不是闭合方框或圆框",
    )
    word = label(s, g, frame["bbox"], "M")
    line = segment(stem)
    require(
        len(line) == 2
        and not process_layer(stem.get("layer"))
        and "SIGNAL" not in stem.get("layer", "").upper(),
        "轴必须是独立机械直线",
    )
    top, end = sorted(line, key=lambda v: v[1])
    require(
        dist(top, (center(frame["bbox"])[0], frame["bbox"][3])) < eps
        and abs(top[0] - end[0]) < eps
        and 0.25 * h < dist(top, end) < 3 * h,
        "轴未接电机框下端中点",
    )

    def hits(o):
        for pid in o["paths"]:
            if circular and on_shell(s.paths[number(pid)], end, eps):
                return True
            vs = segment(s.paths[number(pid)])
            if any(
                abs(y - end[1]) < eps
                and abs(v - end[1]) < eps
                and min(x, u) < end[0] < max(x, u)
                for (x, y), (u, v) in zip(vs, vs[1:])
            ):
                return True
        return False

    require(
        [o["id"] for o in g["objects"] if o["kind"] == "pump" and hits(o)]
        == [pump["id"]],
        "轴末端与指定泵壳没有唯一实接",
    )
    o = component("motor", [frame], word)
    o.update(
        peer=pump["id"],
        contacts=[dict(path=stem["id"], point=top, end=end)],
        process=False,
    )
    return [o]


def takeoff(s, g, main, pens, eps):
    require(type(main) is int and main in s.paths, "指定已接通的主管原笔号")
    pipe = s.paths[main]
    arcs = [p for p in pens if "C" in p["commands"]]
    legs = [p for p in pens if len(segment(p)) == 2 and process_layer(p.get("layer"))]
    require(len(legs) == 2, "支路须有两根独立工艺管线")
    legs.sort(key=lambda p: p["bbox"][1], reverse=True)
    require(all(dimensions(p["bbox"])[0] < eps for p in legs), "需要两根竖向引出管")
    lower, upper = [sorted(segment(p), key=lambda v: -v[1]) for p in legs]
    tap = lower[0]
    require(
        max(abs(tap[0] - p[0]) for p in lower + upper) < eps
        and lower[1][1] > upper[0][1] + eps,
        "引出管不在同一轴或顺序有误",
    )
    require(process_layer(pipe.get("layer")), "所选主管缺少工艺管线图层")
    candidates = set()
    for edge in g["links"]:
        for pid, a, b in zip(edge["paths"], edge["points"], edge["points"][1:]):
            if (
                max(abs(a[1] - tap[1]), abs(b[1] - tap[1])) < eps
                and min(a[0], b[0]) - eps <= tap[0] <= max(a[0], b[0]) + eps
            ):
                candidates.add(pid)
    require(
        candidates == {pipe["id"]}
        and pipe["bbox"][0] + eps < tap[0] < pipe["bbox"][2] - eps,
        "取压端没有落在指定主管的唯一内部接点",
    )
    require(
        not any(dist(tap, v["at"]) < eps for v in g.get("measurementBranches", [])),
        "接点已登记",
    )
    rings = [
        p
        for p in arcs
        if dist(points(p)[0], points(p)[-1]) < eps
        and on_shell(p, lower[1], eps)
        and on_shell(p, upper[0], eps)
    ]
    bars = [p for p in pens if p not in arcs + legs]
    require(
        len(rings) == 1 and len(bars) == 2 and all(len(segment(p)) == 2 for p in bars),
        "中间构件须为一个闭合圆和两根端面直线",
    )
    ring = rings[0]
    w, h = dimensions(ring["bbox"])
    require(abs(w - h) < eps and ring["commands"].count("C") >= 4, "中间构件轮廓不符")
    for bar, contact in zip(
        sorted(bars, key=lambda p: -p["bbox"][1]), [lower[1], upper[0]]
    ):
        a, b = dimensions(bar["bbox"])
        require(
            abs(a - w) < eps
            and b < eps
            and dist(center(bar["bbox"]), contact) < eps
            and on_shell(ring, contact, eps),
            "端面、管端和圆弧没有同时接触",
        )
    shell = [p for p in arcs if p != ring]
    require(len(shell) in (1, 4), "表体需提交完整轮廓")
    box = union(p["bbox"] for p in shell)
    w, h = dimensions(box)
    require(
        abs(w - h) < 2 * eps
        and w > 8 * eps
        and abs(center(box)[0] - tap[0]) < eps
        and abs(box[3] - upper[1][1]) < eps
        and any(on_shell(p, upper[1], eps) for p in shell),
        "表体与取压管上端未实接",
    )
    for tip in [
        (box[0], center(box)[1]),
        (box[2], center(box)[1]),
        (center(box)[0], box[1]),
    ]:
        require(any(on_shell(p, tip, eps * 1.5) for p in shell), "仪表圆周证据不全")
    word = label(s, g, box, "P(?:I|T|IT|S|SH|SL)")
    instrument = component("instrument", shell, word)
    fitting = component("fitting", bars + [ring])
    fitting.update(
        contacts=[
            dict(path=leg["id"], point=a, end=b)
            for leg, (a, b) in zip(legs, [lower, upper])
        ],
        measurement=dict(
            instrument=instrument["id"],
            main=pipe["id"],
            at=tap,
            legs=[p["id"] for p in legs],
            directed=False,
        ),
    )
    return [instrument, fitting]


def assemble_branch(s, g, op, seen):
    ids = expand(op["pens"])
    require(
        ids and set(ids) <= seen and set(ids).isdisjoint(occupied(g)),
        "只能用已看过且未归属的原笔",
    )
    pens = [s.paths[i] for i in ids]
    require(
        all(
            not p["dash"] and (op["kind"] == "splice" or p["fill"] == "none")
            for p in pens
        ),
        "不允许虚线，只有阀体允许局部填充",
    )
    eps = max(s.box) * 0.48 / 2400
    if op["kind"] == "splice":
        from line_edits import splice_valve

        return splice_valve(s, g, op["main"], pens, eps)
    if op["kind"] == "motor":
        items = drive(s, g, op["owner"], pens, eps)
    else:
        items = takeoff(s, g, op["main"], pens, eps)
    require(
        not set(short(o["id"]) for o in items).intersection(by_id(g)), "对象编号冲突"
    )
    updated = rebuild_all(s, g["objects"] + items)
    require(
        all(updated[k] == g[k] for k in ("routes", "links", "delivery")),
        "附件不得改变输送拓扑",
    )
    return updated


def audit_labels(s, g):
    """只比较原文和已登记的文字归属，不推断对象或配对。"""
    owners = {}
    for o in g["objects"]:
        for key in o.get("words", []) + o.get("captionIds", []):
            owners.setdefault(key, []).append(short(o["id"]))
    groups = {}
    for w in s.words.values():
        text = w["text"].strip()
        if not text or not any(c.isalpha() for c in text):
            continue
        row = groups.setdefault(text, dict(assigned=[], unassigned=[]))
        xy = [round(v, 2) for v in center(w["bbox"])]
        if w["id"] in owners:
            row["assigned"].append([*xy, owners[w["id"]]])
        else:
            row["unassigned"].append(xy)
    return {k: v for k, v in groups.items() if v["assigned"] and v["unassigned"]}
