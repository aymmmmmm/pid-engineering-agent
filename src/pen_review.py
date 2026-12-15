"""按原始几何核对模型明确提交的构件和非介质连线。"""

import re
from itertools import groupby
from math import dist

from commit_raw import require, triangle
from drawing_tools import rebuild_all
from graph_view import intersects, strokes
from raw_page import by_id
from runtime import center, union
from sheet import hits, key, number, points


def occupied(g):
    return (
        strokes(g)
        | {number(p) for e in g["links"] for p in e["paths"]}
        | {number(p["source"]) for o in g["objects"] for p in o["ports"]}
    )


def expand(spec):
    require(
        isinstance(spec, str)
        and re.fullmatch(r"\d{1,7}(-\d{1,7})?(,\d{1,7}(-\d{1,7})?)*", spec),
        "笔号须用逗号或短横线分隔",
    )
    ids = []
    for part in spec.split(","):
        pair = list(map(int, part.split("-")))
        require(0 <= pair[-1] - pair[0] <= 300, "笔号区间异常")
        require(len(ids) + pair[-1] - pair[0] < 300, "过多笔号")
        ids.extend(range(pair[0], pair[-1] + 1))
    require(len(ids) == len(set(ids)) <= 300, "重复或过多笔号")
    return sorted(ids)


def axis(p):
    pts = points(p)
    if (
        len(pts) == 2
        and p["fill"] == "none"
        and p["commands"].count("M") == 1
        and p["commands"].count("L") == 1
    ):
        for i in (0, 1):
            if (
                abs(pts[0][1 - i] - pts[1][1 - i]) < 0.3
                and abs(pts[0][i] - pts[1][i]) > 1
            ):
                return i


def runs(s):
    """按文件顺序压缩平行、连续编号且相邻的短线。保留全部原笔。"""
    group = []
    for k, p in sorted(s.paths.items()):
        a = axis(p)
        if group:
            prev = s.paths[group[-1]]
            if (
                a is None
                or axis(prev) != a
                or group[-1] + 1 != k
                or prev["strokeWidth"] != p["strokeWidth"]
                or abs(center(prev["bbox"])[1 - a] - center(p["bbox"])[1 - a]) > 0.3
                or min(dist(x, y) for x in points(prev) for y in points(p)) > 7
            ):
                yield group
                group = []
        group.append(k)
    if group:
        yield group


def measurements(s, g, box):
    used = occupied(g)
    rows = []
    for group in runs(s):
        for taken, nums in groupby(group, key=used.__contains__):
            ids = list(nums)
            if taken:
                continue
            b = union(s.paths[i]["bbox"] for i in ids)
            if not intersects(b, box):
                continue
            p = s.paths[ids[0]]
            shape = {0: "横", 1: "竖"}.get(
                axis(p), "曲" if "C" in p["commands"] else "折"
            )
            name = str(ids[0])
            if len(ids) > 1:
                name += "-" + str(ids[-1])
            rows.append([name, shape, *[round(v, 2) for v in b], p["strokeWidth"]])
    return rows


def check_body(kind, owner, pens):
    x, y, b, c = owner["bbox"]
    require(len(pens) == 2, "构件需要两笔")
    if kind == "panel":
        require(owner["kind"] == "instrument", "方框需归属仪表")
        line, rect = sorted(pens, key=lambda p: len(points(p)))
        pts = points(rect)
        u, v, r, t = rect["bbox"]
        require(
            len(pts) == 5
            and pts[0] == pts[-1]
            and set(pts) == {(a, d) for a in [u, r] for d in [v, t]}
            and all(a[0] == d[0] or a[1] == d[1] for a, d in zip(pts, pts[1:]))
            and rect["commands"].count("M") == 1
            and "C" not in rect["commands"]
            and rect["fill"] == "none",
            "非闭合矩形",
        )
        require(
            max(abs(a - d) for a, d in zip(rect["bbox"], owner["bbox"])) < 0.5
            and abs(r - u - t + v) < 0.5,
            "方框与仪表范围不符",
        )
        require(
            axis(line) == 0
            and all(hits(z, rect) for z in points(line))
            and abs(center(line["bbox"])[1] - (y + c) / 2) < 0.5,
            "缺少中央分隔线",
        )
    else:
        require(
            kind == "internal" and owner["kind"] in ("basin", "tank"),
            "仅支持池内交错隔板",
        )
        left, right = sorted(pens, key=lambda p: p["bbox"][0])
        require(
            all(
                axis(p) == 0
                and y + 1 < p["bbox"][1] < c - 1
                and p["strokeWidth"] >= 1.5
                for p in pens
            )
            and abs(left["bbox"][1] - right["bbox"][1]) > 1
            and abs(left["bbox"][0] - x) < 0.5
            and abs(right["bbox"][2] - b) < 0.5
            and x + 1 < right["bbox"][0] < left["bbox"][2] < b - 1,
            "两条隔板未交错贴合相对侧壁",
        )


def ends_of_run(pens, a):
    ordered = sorted(pens, key=lambda p: p["bbox"][a])
    require(
        len(ordered) >= 3
        and max(p["bbox"][3 - a] for p in ordered)
        - min(p["bbox"][1 - a] for p in ordered)
        < 0.9,
        "非同轴短线序列",
    )
    for p in ordered:
        require(
            4 <= dist(*points(p)) <= 12 and 0.55 <= p["strokeWidth"] <= 0.85,
            "短线长度或线宽不符",
        )
    for prev, nxt in zip(ordered, ordered[1:]):
        require(
            4 <= nxt["bbox"][a] - prev["bbox"][a + 2] <= 5, "虚线间距不符或中间有缺笔"
        )
    return [
        min(points(ordered[0]), key=lambda z: z[a]),
        max(points(ordered[-1]), key=lambda z: z[a]),
    ]


def endpoints(pens):
    groups = [[], []]
    for p in pens:
        a = axis(p)
        require(a is not None, "存在非直线笔")
        groups[a].append(p)
    pairs = [ends_of_run(ps, a) for a, ps in enumerate(groups) if ps]
    if len(pairs) == 1:
        return pairs[0]
    left, right = pairs
    joints = [
        (i, j)
        for i, x in enumerate(left)
        for j, y in enumerate(right)
        if dist(x, y) < 0.48
    ]
    require(len(joints) == 1, "折角不相接")
    i, j = joints[0]
    return [left[1 - i], right[1 - j]]


def on_stroke(z, p):
    if "C" not in p["commands"]:
        return hits(z, p)
    coords = points(p)
    if not intersects(
        p["bbox"], [z[0] - 0.48, z[1] - 0.48, z[0] + 0.48, z[1] + 0.48]
    ) or not re.fullmatch(r"M[. 0-9-]+(C[. 0-9-]+)+Z?", p["commands"]):
        return False
    for i in range(0, len(coords) - 3, 3):
        for n in range(65):
            t = n / 64
            weights = [(1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3]
            pos = [
                sum(q[j] * w for q, w in zip(coords[i : i + 4], weights))
                for j in [0, 1]
            ]
            if dist(z, pos) < 0.48:
                return True
    return False


def contact(s, o, z):
    if o["kind"] == "valve":
        if "actuator" not in o:
            return None
        b = o["actuator"]
        if abs(z[0] - center(b)[0]) > 0.5 or abs(z[1] - b[1]) > 0.5:
            return None
    elif o["kind"] not in ("instrument", "sensor"):
        return None
    for k in o["paths"]:
        if on_stroke(z, s.paths[number(k)]):
            return k
    if o["kind"] == "instrument":
        x, y = center(o["bbox"])
        if abs(z[0] - x) < 0.5 and 3 < z[1] - o["bbox"][3] < 16:
            for p in s.paths.values():
                u, v, r, t = p["bbox"]
                if (
                    abs(v - o["bbox"][3]) < 0.48
                    and abs((u + r) / 2 - x) < 0.5
                    and abs(t - z[1]) < 0.48
                    and triangle(p)
                    and hits(z, p)
                ):
                    return p["id"]


def divider(s, owner, p):
    if owner["kind"] != "instrument" or axis(p) != 0:
        return False
    x, y, b, c = owner["bbox"]
    if b - x <= c - y + 0.5:
        return False
    ends = sorted(points(p))
    return all(
        dist(z, [wall, (y + c) / 2]) < 0.48
        and any(on_stroke(z, s.paths[number(k)]) for k in owner["paths"])
        for z, wall in zip(ends, [x, b])
    )


def meter_lead(s, ins, meter, pen):
    if (
        ins["kind"] != "instrument"
        or meter["kind"] != "meter"
        or not ins.get("tag")
        or ins["tag"] != meter.get("tag")
        or axis(pen) != 1
        or not 0 < pen["strokeWidth"] < 1
    ):
        return False
    for v, z, edge in zip(
        [ins, meter], sorted(points(pen), key=lambda z: z[1]), (3, 1)
    ):
        b = v["bbox"]
        if dist(z, [center(b)[0], b[edge]]) >= 0.48 or not any(
            on_stroke(z, s.paths[number(k)]) for k in v["paths"]
        ):
            return False
    return True


def assemble(s, g, op, seen):
    kind = op["kind"]
    ids = expand(op["pens"])
    require(
        set(ids) <= seen and not occupied(g).intersection(ids),
        "存在尚未查询或已占用笔号",
    )
    pens = [s.paths[i] for i in ids]
    items = by_id(g)
    ends = op["ends"]
    require(
        isinstance(ends, list)
        and len(ends) == len(set(ends)) == (2 if kind in ("dash", "meterLead") else 1),
        "归属或端点数量错误",
    )
    owners = [items[k] for k in ends]
    o = dict(
        id="aux-" + str(min(ids)),
        kind=kind,
        paths=list(map(key, ids)),
        bbox=union(p["bbox"] for p in pens),
        ports=[],
        words=[],
        contacts=[],
        tag="",
        name="",
        source="Agent",
        process=False,
    )
    if kind == "dash":
        a, b = owners
        require("instrument" in (a["kind"], b["kind"]), "缺仪表")
        tips = endpoints(pens)
        for z, w in (tips, tips[::-1]):
            h, k = contact(s, a, z), contact(s, b, w)
            if h and k:
                o.update(
                    nodes=[a["id"], b["id"]], touch=[h, k], tips=[list(z), list(w)]
                )
                break
        require("nodes" in o, "两端未实接所报对象")
    elif kind == "meterLead":
        require(
            len(pens) == 1 and meter_lead(s, *owners, pens[0]),
            "单根引线须同时贴合仪表和同位号表体",
        )
        tips = sorted(points(pens[0]), key=lambda z: z[1])
        o.update(
            nodes=[v["id"] for v in owners],
            touch=[
                next(k for k in v["paths"] if on_stroke(z, s.paths[number(k)]))
                for v, z in zip(owners, tips)
            ],
            tips=[list(z) for z in tips],
        )
    elif kind == "divider":
        require(
            len(pens) == 1 and divider(s, owners[0], pens[0]),
            "分隔线需横贯仪表原轮廓中心",
        )
        o["peer"] = owners[0]["id"]
    else:
        check_body(kind, owners[0], pens)
        o["peer"] = owners[0]["id"]
    updated = rebuild_all(s, g["objects"] + [o])
    for k in ("links", "routes", "delivery"):
        require(updated[k] == g[k], "工艺追踪变化，拒绝")
    return dict(g, **updated, review="待核")
