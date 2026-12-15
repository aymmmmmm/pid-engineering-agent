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


def pieces(paths):
    # 只取有线宽依据的正交管。两条线中段相交没有自然端点时不设三通。
    for p in paths:
        if (p["strokeWidth"] or 0) < 1.5 or p["dash"]:
            continue
        vs = segment(p)
        if not vs or (len(vs) > 2 and (near(vs[0], vs[-1]) or len(vs) == 4)):
            continue
        if not all(axis(a, b) is not None for a, b in zip(vs, vs[1:])):
            continue
        for a, b in zip(vs, vs[1:]):
            if dist(a, b) > 4:
                yield dict(id=p["id"], a=a, b=b, flow=False)


def shapes(paths):
    for p in paths:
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
    ends = []
    for e in lines:
        for k in ["a", "b"]:
            t = e[k]
            if not any(near(t, a) for a in ends):
                ends.append(t)
    edges = []
    for e in lines:
        a, b = e["a"], e["b"]
        cut = sorted(
            [t for t in ends if point_on(t, a, b, 0.46) or near(a, t) or near(b, t)],
            key=lambda t: dist(a, t),
        )
        for t, q in zip(cut, cut[1:]):
            if dist(t, q) > 0.5:
                edges.append(dict(e, a=t, b=q))
    for o in bodies:
        for port in o["ports"]:
            port["point"] = next(t for t in ends if near(t, port["point"]))
    return nodes + bodies, edges
