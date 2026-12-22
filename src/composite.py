"""从选定的原笔核对泵体、接管和文字。位置相近不能代替端面接触。"""

import re
from collections import Counter
from math import dist
from field_geometry import segment
from outline_objects import entity, inside, vote, INSTRUMENT
from runtime import center, dimensions, union, vertices
from native_assembly import unique
from sheet import number


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def rectangle(p):
    v = segment(p)
    return (
        len(v) == 5
        and v[0] == v[-1]
        and len(set(v)) == 4
        and all(
            abs(a[0] - b[0]) < 0.05 or abs(a[1] - b[1]) < 0.05 for a, b in zip(v, v[1:])
        )
    )


def port(p, point, side):
    return dict(source=p["id"], point=list(point), direction=side)


def split_pump(s, parts):
    shell = unique(p for p in parts if rectangle(p))
    check(shell, "需要闭合泵体矩形和中间横线")
    bar = next(p for p in parts if p != shell)
    x, y, r, b = shell["bbox"]
    w, h = dimensions(shell["bbox"])
    mid = (y + b) / 2
    eps = h * 0.025
    check(
        1.3 * w < h < 3 * w
        and len(segment(bar)) == 2
        and max(map(dist, sorted(segment(bar)), [(x, mid), (r, mid)])) < eps,
        "横隔线应连接泵体两侧中点",
    )
    labels = [
        t
        for t in s.words.values()
        if abs(center(t["bbox"])[0] - center(shell["bbox"])[0]) < w
        and b < center(t["bbox"])[1] < b + h * 2
    ]
    tag = unique(
        t
        for t in labels
        if re.fullmatch(r"(?:\d{1,5}-?)?[A-Z]{0,3}P-?\d+[A-Z]?", t["text"])
    )
    check(
        tag and any(t["text"] == "PUMP" for t in labels),
        "缺少唯一的下方泵位号和 PUMP 文字",
    )
    ports = []
    for face, sign, side in [(x, -1, "in"), (r, 1, "out")]:
        hits = []
        for p in s.paths.values():
            if (
                p["dash"]
                or p["fill"] != "none"
                or not p["strokeWidth"]
                or p["strokeWidth"] <= shell["strokeWidth"]
            ):
                continue
            v = segment(p)
            if len(v) < 2:
                continue
            for a, c in [(v[0], v[1]), (v[-1], v[-2])]:
                if (
                    abs(a[0] - face) < eps
                    and abs(a[1] - (mid - sign * h / 4)) < eps
                    and sign * (c[0] - a[0]) > w
                    and abs(a[1] - c[1]) < eps
                ):
                    hits.append(port(p, a, side))
        check(len(hits) == 1, "左右错位接管必须各有一个实际端点")
        ports.extend(hits)
    obj = entity(shell, "pump", tag["text"])
    return dict(
        obj,
        form="splitPump",
        ports=ports,
        paths=[shell["id"], bar["id"]],
        words=[tag["id"]],
    )


def column(p):
    lines = vertices(p)
    return (
        len(lines) == 2
        and all(len(v) == 2 and abs(v[0][0] - v[1][0]) < 0.05 for v in lines)
        and all(
            abs(a - b) < 0.1 for a, b in zip(*(sorted(t[1] for t in v) for v in lines))
        )
    )


def stacked_pump(s, parts):
    shaft = unique(p for p in parts if column(p))
    check(
        shaft,
        "原笔中没有唯一双竖轴。若有窄矩形和中间短横线，只选这两笔，不选仪表、电机或外管",
    )
    x, y, r, b = shaft["bbox"]
    w, h = dimensions(shaft["bbox"])
    cx = (x + r) / 2
    eps = max(s.box) / 9000
    check(w > eps and h > w, "轴的跨度不足")
    head = unique(
        p
        for p in parts
        if len(segment(p)) == 4
        and abs(p["bbox"][3] - y) < eps
        and p["bbox"][0] < x < r < p["bbox"][2]
    )
    check(head, "泵头下沿须接到两条轴线上端")
    l, t, u, z = head["bbox"]
    check(
        max(map(dist, segment(head), [(l, t), (u, t), (u, z), (l, z)])) < eps
        or max(map(dist, segment(head), [(l, z), (u, z), (u, t), (l, t)])) < eps,
        "泵头需有右侧端面和上下两条横边",
    )
    rects = [p for p in parts if rectangle(p)]
    wet = sorted(
        [p for p in rects if abs(center(p["bbox"])[0] - cx) < eps],
        key=lambda p: p["bbox"][1],
    )
    check(wet, "需要轴下端的同轴泵级")
    end = b
    for p in wet:
        a, v, c, end2 = p["bbox"]
        check(
            abs(v - end) < eps and a < x < r < c and end2 > v + eps,
            "泵级须连续且包住两侧轴线",
        )
        end = end2
    check(
        not any(
            p not in wet
            and abs(p["bbox"][1] - end) < eps
            and abs(center(p["bbox"])[0] - cx) < eps
            and rectangle(p)
            for p in s.paths.values()
        ),
        "泵级未选完整",
    )
    ym = (t + z) / 2
    outlet = sorted(
        [p for p in rects if abs(center(p["bbox"])[1] - ym) < eps],
        key=lambda p: p["bbox"][0],
    )
    check(outlet, "需要与泵头侧面相接的出口短管")
    tip = u
    for p in outlet:
        a, v, c, d = p["bbox"]
        check(
            abs(a - tip) < eps and t < v < d < z and c > a + eps,
            "出口短管和法兰必须相接",
        )
        tip = c
    check(
        len(parts) == 2 + len(wet) + len(outlet),
        "只选择泵头、轴、全部泵级、出口短管和法兰",
    )
    check(
        any(
            abs(p["bbox"][0] - tip) < eps
            and not p["dash"]
            and any(
                dist(a, (tip, ym)) < eps and c[0] > tip + eps and abs(c[1] - ym) < eps
                for vs in vertices(p)
                for a, c in [(vs[0], vs[1]), (vs[-1], vs[-2])]
            )
            for p in s.paths.values()
        ),
        "出口外端未接水平管，检查法兰",
    )
    rows = [
        (vote(q), q)
        for q in s.raw["adaptive"].get("labelRuns", [])
        if inside(head["bbox"], center(q["bbox"]))
    ]
    rows.extend(
        (q["text"], q)
        for q in s.words.values()
        if inside(head["bbox"], center(q["bbox"]))
    )
    label = unique(
        (tag, q) for tag, q in rows if re.fullmatch(r"[A-Z]{1,5}P-?\d{2,6}[A-Z]?", tag)
    )
    check(label, "泵头内缺少唯一可核验位号")
    tag, q = label
    obj = entity(head, "pump", tag, [q] if "reads" in q else [])
    return dict(
        obj,
        form="shaftPump",
        words=[] if "reads" in q else [q["id"]],
        bbox=union([p["bbox"] for p in parts]),
        paths=[p["id"] for p in [head, shaft, *wet, *outlet]],
        ports=[port(wet[-1], (cx, end), "in"), port(outlet[-1], (tip, ym), "out")],
    )


def compose(s, parts):
    check(
        all(not p["dash"] and p["fill"] == "none" and p["strokeWidth"] for p in parts),
        "需要未填充实线",
    )
    return split_pump(s, parts) if len(parts) == 2 else stacked_pump(s, parts)


def instrument(s, p):
    w, h = dimensions(p["bbox"])
    if (
        not h
        or not 0.95 < w / h < 1.05
        or not (
            p["commands"].count("C") == 4
            and len(p.get("subpaths", [])) == 1
            and p["subpaths"][0]["closed"]
        )
    ):
        return
    rows = sorted(
        [t for t in s.words.values() if inside(p["bbox"], center(t["bbox"]))],
        key=lambda t: center(t["bbox"])[1],
    )
    if len(rows) != 3:
        return
    fields = [t["text"].strip("*") for t in rows]
    if not all(
        re.fullmatch(pattern, text)
        for pattern, text in zip(
            [r"\d{2,5}", INSTRUMENT + "|WS|PS|TS", r"\d{1,5}[A-Z]?"], fields
        )
    ):
        return
    if any(abs(center(t["bbox"])[0] - center(p["bbox"])[0]) > 0.15 * w for t in rows):
        return
    return dict(
        entity(p, "instrument", "-".join(fields)), words=[t["id"] for t in rows]
    )


def automatic(s):
    rows = []
    shapes = [p for p in s.paths.values() if p["fill"] == "none" and not p["dash"]]
    rects = [p for p in shapes if rectangle(p)]
    for p in shapes:
        if obj := instrument(s, p):
            rows.append(obj)
        if not column(p):
            continue
        x, y, r, b = p["bbox"]
        w = r - x
        if w <= 0 or b - y <= w:
            continue
        heads = [
            q
            for q in shapes
            if abs(q["bbox"][3] - y) < 0.2
            and q["bbox"][0] < x < r < q["bbox"][2]
            and len(segment(q)) == 4
        ]
        if len(heads) != 1:
            continue
        head = heads[0]
        # 只有同轴泵级和水平出口均能唯一延伸时，才自动提交组合。
        parts = [head, p]
        for axis, start, mid in [
            (1, b, (x + r) / 2),
            (0, head["bbox"][2], center(head["bbox"])[1]),
        ]:
            for _ in range(12):
                part = unique(
                    q
                    for q in rects
                    if abs(q["bbox"][axis] - start) < 0.2
                    and abs(center(q["bbox"])[1 - axis] - mid) < 0.2
                )
                if not part or part in parts:
                    break
                parts.append(part)
                start = part["bbox"][axis + 2]
        try:
            rows.append(compose(s, parts))
        except ValueError:
            pass
    for p in rects:
        w, h = dimensions(p["bbox"])
        if not 1.3 * w < h < 3 * w:
            continue
        bar = unique(
            q
            for q in shapes
            if dist(center(q["bbox"]), center(p["bbox"])) < 0.02 * h
            and len(segment(q)) == 2
            and abs(dimensions(q["bbox"])[0] - w) < 0.02 * h
        )
        if bar:
            try:
                rows.append(compose(s, [p, bar]))
            except ValueError:
                pass
    fields = {(q["path"], q["field"]): q for q in s.raw["adaptive"].get("arcText", [])}

    for q in fields.values():
        if q["field"] == "code":
            try:
                rows.append(
                    arc_instrument(
                        [s.paths[number(q["path"])], s.paths[number(q["mate"])]], fields
                    )
                )
            except ValueError:
                pass
    tags = Counter(o["tag"] for o in rows)
    return [o for o in rows if tags[o["tag"]] == 1]


def arc_instrument(parts, fields):
    top, bottom = sorted(parts, key=lambda p: p["bbox"][1])
    upper = fields.get((top["id"], "code"))
    lower = fields.get((bottom["id"], "number"))
    check(
        upper and lower and upper.get("mate") == bottom["id"], "需要同一圆的上弧和下弧"
    )
    code, num = vote(upper).upper(), vote(lower).upper()
    # 较长数字可能来自误读的小写后缀，读数有分歧时留待复核。
    if num.isdigit() and len(num) > 3:
        check(all(t.strip("-") == num for t in lower["reads"]), "长编号末位存在分歧")
    check(
        re.fullmatch(INSTRUMENT + "|PS|TS|FE", code)
        and re.fullmatch(r"\d{3,5}[A-Z]?", num),
        "未能核验圆内仪表代号和编号",
    )
    obj = entity(
        top,
        "instrument",
        code + "-" + num,
        [dict(upper, field="letters"), dict(lower, field="digits")],
    )
    return dict(
        obj, paths=[top["id"], bottom["id"]], bbox=union([top["bbox"], bottom["bbox"]])
    )
