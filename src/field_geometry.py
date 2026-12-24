"""直接从原始 PDF 路径和词位置证明形状、管段、箭头和端口。"""

import re
from math import dist

from runtime import axis, center, contains, dimensions, point_on, union, vertices


def key(text):
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def near(a, b):
    return dist(a, b) < 0.48


def pt(v):
    return tuple(round(c, 2) for c in v)


def segment(p):
    vs = vertices(p)
    return list(map(pt, vs[0])) if len(vs) == 1 else []


def row_text(words):
    rows = []
    for t in sorted(words, key=lambda a: center(a["bbox"])[1]):
        if not rows or abs(center(rows[-1][0]["bbox"])[1] - center(t["bbox"])[1]) > 4:
            rows.append([])
        rows[-1].append(t)
    return " ".join(
        " ".join(t["text"] for t in sorted(row, key=lambda a: a["bbox"][0]))
        for row in rows
    )


def symbols(paths, words):
    # 文字行与外框分别查找。一个控制框可能由分开的上下两半组成。
    for top in words:
        if not re.fullmatch("[A-Z]{1,6}", top["text"]):
            continue
        x, y = center(top["bbox"])
        h = dimensions(top["bbox"])[1]
        bottom = [
            t
            for t in words
            if abs(center(t["bbox"])[0] - x) < 0.65 * h
            and 0.85 * h < center(t["bbox"])[1] - y < 1.85 * h
            and re.fullmatch(r"[0-9]{2,6}[A-Z]?", t["text"])
        ]
        if len(bottom) != 1:
            continue
        b = bottom[0]
        at = (x, (y + center(b["bbox"])[1]) / 2)
        shapes = []
        for p in paths:
            box = p["bbox"]
            w, d = dimensions(box)
            u, v = center(box)
            if (
                abs(u - at[0]) > 0.3 * h
                or abs(v - at[1]) > 1.8 * h
                or not 1.8 * h < w < 5 * h
                or d > 5 * h
            ):
                continue
            if (
                "C" in p["commands"]
                and 0.94 * w < d < 1.06 * w
                and abs(v - at[1]) < 0.3 * h
            ):
                shapes = [p]
                break
            if 0.45 * h < d and p["commands"].count("L") >= 3:
                shapes.append(p)
        if not shapes:
            continue
        box = union(p["bbox"] for p in shapes)
        if not all(contains(box, *center(t["bbox"])) for t in [top, b]):
            continue
        if abs(center(box)[1] - at[1]) > 0.48 * h:
            continue
        yield dict(
            id=shapes[0]["id"],
            paths=[t["id"] for t in shapes],
            bbox=box,
            form="instrument",
            tag=top["text"] + "-" + b["text"],
            words=[top["id"], b["id"]],
            ports=[],
        )


def arrows(paths):
    for p in paths:
        if p["fill"] == "none":
            continue
        vs = vertices(p)
        if not vs:
            continue
        points = list(dict.fromkeys(pt(v) for v in vs[0]))
        if len(points) != 3:
            continue
        for i, tip in enumerate(points):
            a, b = points[i - 1], points[i - 2]
            tail = pt(center([*a, *b]))
            if (
                axis(a, b) is not None
                and axis(tail, tip) is not None
                and axis(a, b) != axis(tail, tip)
                and 2 * dist(a, b) < dist(tip, tail) < 5 * dist(a, b)
            ):
                yield dict(id=p["id"], a=tail, b=tip, flow=True)
                break


def open_outline(p, v):
    """敞口池体的三边轮廓，与 shapes 的判据一致，不作为管线。"""
    w, h = dimensions(p["bbox"])
    return (
        len(v) == 4
        and h > 45
        and w > 55
        and abs(v[0][1] - v[-1][1]) < 1.5
        and (p["strokeWidth"] or 0) > 1.2
    )


def runs(p):
    """一笔中可作为管线的折线。单段、两段和四段以上的开口折线沿用原判据。"""
    parts = [list(map(pt, v)) for v in vertices(p)]
    if len(parts) == 1:
        vs = parts[0]
        if len(vs) == 3 and vs[0] == vs[2] and vs[0] != vs[1]:
            # 单线后跟闭合指令，画出的仍是一条线段。
            return [vs[:2]]
        if len(vs) > 2 and near(vs[0], vs[-1]):
            return []
        if len(vs) == 4 and (
            open_outline(p, vs) or "Z" in p.get("commands", "")
        ):
            return []
        return [vs]
    # 一笔含多条子路径时，只有全部为开口正交折线才逐条取用。
    for vs in parts:
        if (len(vs) > 2 and near(vs[0], vs[-1])) or len(vs) == 4:
            return []
        if not all(axis(a, b) is not None for a, b in zip(vs, vs[1:])):
            return []
    return parts


def clipped(a, b, box):
    """正交线段与裁剪框的可见部分。完全不可见时返回 None。"""
    if box is None:
        return a, b
    k = axis(a, b)
    if k is None:
        return a, b
    fixed = a[1 - k]
    if not box[1 - k] - 0.05 <= fixed <= box[3 - k] + 0.05:
        return None
    lo, hi = sorted((a[k], b[k]))
    lo, hi = max(lo, box[k]), min(hi, box[k + 2])
    if hi <= lo:
        return None
    ends = sorted((a, b), key=lambda t: t[k])
    out = []
    for t, value in zip(ends, (lo, hi)):
        q = list(t)
        q[k] = value
        out.append(pt(q))
    return (out[0], out[1]) if a[k] <= b[k] else (out[1], out[0])


def pieces(paths):
    # 只取有线宽依据的正交管。两条线中段相交没有自然端点时不设三通。
    for p in paths:
        if (p["strokeWidth"] or 0) < 1.5 or p["dash"] or p.get("hidden"):
            continue
        for vs in runs(p):
            if not all(axis(a, b) is not None for a, b in zip(vs, vs[1:])):
                continue
            for a, b in zip(vs, vs[1:]):
                seen = clipped(a, b, p.get("clip"))
                if seen is None:
                    continue
                a, b = seen
                if dist(a, b) > 4:
                    yield dict(id=p["id"], a=a, b=b, flow=False)


def shapes(paths):
    drawn = set()
    for p in paths:
        # 同一轮廓重复描线时只认第一笔，避免生成重叠的两个主体。
        same = (p["commands"], p["fill"], p["strokeWidth"])
        if p["commands"] and same in drawn:
            continue
        drawn.add(same)
        b = p["bbox"]
        w, h = dimensions(b)
        if (
            min(w, h) < 7
            or p["fill"] != "none"
            or "C" in p["commands"]
            or w > 1500
            or h > 1100
        ):
            continue
        v = segment(p)
        if len(v) == 7 and near(v[0], v[-1]) and 2.3 * h < w < 9 * h:
            tips = [a for a in v[:-1] if abs(a[1] - center(b)[1]) < 0.32]
            if len(tips) != 2:
                continue
            yield dict(
                id=p["id"],
                form="terminal",
                bbox=b,
                paths=[p["id"]],
                tips=tips,
                dx=1 if abs(max(a[0] for a in tips) - b[2]) < 0.32 else -1,
            )
        elif (
            len(v) == 4
            and h > 45
            and w > 55
            and abs(v[0][1] - v[-1][1]) < 1.5
            and (p["strokeWidth"] or 0) > 1.2
        ):
            yield dict(id=p["id"], form="open", bbox=b, paths=[p["id"]])
        elif (
            len(v) == 5
            and near(v[0], v[-1])
            and all(axis(a, c) is not None for a, c in zip(v, v[1:]))
        ):
            yield dict(id=p["id"], form="box", bbox=b, paths=[p["id"]])
        elif (
            12 < min(w, h)
            and abs(w - h) < w * 0.14
            and len(v) > 10
            and near(v[0], v[-1])
        ):
            yield dict(id=p["id"], form="round", bbox=b, paths=[p["id"]])


def touches(o, t):
    if o["form"] == "terminal":
        return any(near(t, v) for v in o["tips"])
    x, y, u, v = o["bbox"]
    return (
        contains(o["bbox"], *t, 0.5)
        and min(abs(t[0] - x), abs(t[0] - u), abs(t[1] - y), abs(t[1] - v)) < 0.5
    )


def infrastructure(raw):
    paths = [p for p in raw["paths"] if p["kind"] == "path"]
    words = [t for t in raw["texts"] if t["source"] == "PDF text"]
    nodes = list(symbols(paths, words))
    lines = list(pieces(paths)) + list(arrows(paths))
    via = {e["id"]: e for e in lines}
    bodies = []
    for o in shapes(paths):
        b = o["bbox"]
        x, y = center(b)
        w, h = dimensions(b)
        if min(w, h) < 9 and o["form"] != "terminal":
            continue
        pts = {}
        for e in lines:
            for t, q in [(e["a"], e["b"]), (e["b"], e["a"])]:
                if touches(o, t) and not contains(b, *q, -0.5):
                    if o["form"] != "terminal" and contains(b, *center([*q, *t]), 0.15):
                        continue
                    pts[t] = e["id"]
        if not pts:
            continue
        o.update(
            ports=[dict(point=t, source=k) for t, k in pts.items()], tag="", words=[]
        )
        if o["form"] == "terminal":
            if len(pts) != 1:
                continue
            o["role"] = "in" if (next(iter(pts))[0] - x) * o["dx"] > 0 else "out"
        if o["form"] == "box" and w < 28 and h < 28:
            core = [
                p
                for p in paths
                if p["id"] != o["id"]
                and contains(b, *p["bbox"][:2], -0.1)
                and contains(b, *p["bbox"][2:], -0.1)
                and len(segment(p)) == 5
            ]
            if len(core) == 1:
                a, c, d, e, f = segment(core[0])
                if (
                    axis(a, c) == axis(e, f) == 1
                    and c[0] < d[0] < e[0]
                    and d[1] > c[1]
                    and d[1] > e[1]
                ):
                    o["form"] = "meter"
                    o["paths"].append(core[0]["id"])
        bodies.append(o)
    # 流量元件的引线必须从圆底实际接到表体，两端均不作为工艺管。
    for o in bodies:
        if o["form"] != "meter":
            continue
        tx, ty = center(o["bbox"])[0], o["bbox"][1]
        binds = []
        for p in paths:
            if p["id"] in via:
                continue
            pts = segment(p)
            if len(pts) != 2:
                continue
            a, b = sorted(pts, key=lambda t: dist(t, (tx, ty)))
            if not near(a, (tx, ty)):
                continue
            for v in nodes:
                if near(b, (center(v["bbox"])[0], v["bbox"][3])):
                    binds.append((v, p))
        if len(binds) == 1:
            v, p = binds[0]
            o.update(tag=v["tag"], lead=p["id"], instrument=v["id"])
    # 合并绘制精度引起的端点微差。共线分支只在真实端点处分段。
    # 端点按网格索引，结果与逐个比较相同，笔数多时不再平方增长。
    ends = []
    grid = {}
    size = 4.0

    def around(x0, y0, x1, y1):
        found = []
        for i in range(int((x0 - 0.5) // size), int((x1 + 0.5) // size) + 1):
            for j in range(int((y0 - 0.5) // size), int((y1 + 0.5) // size) + 1):
                found.extend(grid.get((i, j), ()))
        return sorted(found)

    for e in lines:
        for k in ["a", "b"]:
            t = e[k]
            if not any(near(t, ends[i]) for i in around(*t, *t)):
                grid.setdefault((int(t[0] // size), int(t[1] // size)), []).append(
                    len(ends)
                )
                ends.append(t)
    edges = []
    for e in lines:
        a, b = e["a"], e["b"]
        (x0, x1), (y0, y1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
        cut = sorted(
            [
                t
                for t in (ends[i] for i in around(x0, y0, x1, y1))
                if point_on(t, a, b, 0.46) or near(a, t) or near(b, t)
            ],
            key=lambda t: dist(a, t),
        )
        for t, q in zip(cut, cut[1:]):
            if dist(t, q) > 0.5:
                edges.append(dict(e, a=t, b=q))
    for o in bodies:
        for port in o["ports"]:
            port["point"] = next(
                ends[i]
                for i in around(*port["point"], *port["point"])
                if near(ends[i], port["point"])
            )
    return nodes + bodies, edges
