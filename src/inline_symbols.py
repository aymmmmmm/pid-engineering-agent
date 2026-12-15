"""用工艺管端点复核在线部件，分别保留设备外壳、短管和接口证据。"""

from math import dist
import re

from field_geometry import segment, row_text
from runtime import center, dimensions, union
from sheet import number, points


def process_layer(layer):
    return bool(re.search(r"(?:^|[-_ ])(?:PROCESS|PIPING|PIPE)$", layer or "", re.I))


def matches(p, q, eps):
    return max(abs(v - w) for v, w in zip(p, q)) <= eps


def nozzle(s, o, eps):
    # 两根等长平行边和端盖共同证明泵吸入口。设备位置仍由泵壳确定。
    shell = s.paths[number(o["id"])]
    x, y = center(shell["bbox"])
    d = dimensions(shell["bbox"])[0]
    rails = []
    for p in s.paths.values():
        a, b, c, h = p["bbox"]
        if (
            abs(c - x) > eps
            or abs(b - y) > 0.1 * d
            or abs(h - b) > eps
            or not 0.6 * d < c - a < 1.3 * d
            or p["dash"]
        ):
            continue
        if len(segment(p)) == 2:
            rails.append(p)
    if len(rails) != 2:
        return
    top, bottom = sorted(rails, key=lambda p: p["bbox"][1])
    left, u = top["bbox"][:2]
    v = bottom["bbox"][1]
    if not (
        u < y < v
        and abs(left - bottom["bbox"][0]) <= eps
        and abs((u + v) / 2 - y) < eps
    ):
        return
    caps = [
        p
        for p in s.paths.values()
        if "C" in p["commands"]
        and matches(p["bbox"][1:], (u, left, v), eps)
        and abs(p["bbox"][0] - left + (v - u) / 2) < eps
    ]
    if len(caps) != 1:
        return
    cap = caps[0]
    tip = (cap["bbox"][0], (u + v) / 2)
    adjacent = [
        p
        for p in s.paths.values()
        if process_layer(p.get("layer"))
        and not p["dash"]
        and len(vs := segment(p)) == 2
        and min(dist(tip, z) for z in vs) < eps
        and abs(vs[0][1] - vs[1][1]) < eps
        and min(z[0] for z in vs) < tip[0] - eps
    ]
    if len(adjacent) != 1:
        return
    ids = [p["id"] for p in [*rails, cap]]
    o["paths"].extend(ids)
    o["evidence"]["nozzle"] = dict(
        paths=ids, point=tip, source=adjacent[0]["id"], status="peerUnknown"
    )


def inline(sheet, ends, eps):
    """仅接受两侧工艺管都接触端面的符号。"""
    paths = list(sheet.paths.values())

    def at(x, y):
        hits = [pt for pt in ends if dist(pt, (x, y)) <= eps]
        return hits[0] if len(hits) == 1 else None

    def body(kind, form, parts, label, ports):
        return dict(
            id=parts[0]["id"],
            kind=kind,
            form=form,
            paths=[q["id"] for q in parts],
            bbox=union(q["bbox"] for q in parts),
            words=[],
            captionIds=[label["id"]],
            name=label["text"],
            tag="",
            ports=[],
            source="程序",
            evidence=dict(shape=form, label=label, faces=ports),
        )

    for p in paths:
        a, b, c, d = p["bbox"]
        w, h = dimensions(p["bbox"])
        if p["dash"] or not 12 * eps < h < 100 * eps or not 0.75 * h < w < 3 * h:
            continue
        x, y = center(p["bbox"])
        vs = segment(p)
        if len(vs) == 2 and abs(h - w) < eps:
            left, right = at(a, y), at(c, y)
            if not left or not right:
                continue
            faces = []
            for u in (a, c):
                q = [
                    v
                    for v in paths
                    if matches(v["bbox"], [u, b, u, d], eps)
                    and not v["dash"]
                    and len(segment(v)) == 2
                ]
                if len(q) == 1:
                    faces.extend(q)
            labels = [
                v
                for v in sheet.words.values()
                if re.fullmatch(r"(?:HV|CV|XV|V)-\d*", v["text"], re.I)
                and abs(center(v["bbox"])[0] - x) < w * 0.7
                and abs(center(v["bbox"])[1] - y) < 2 * h
            ]
            if len(faces) == 2 and len(labels) == 1:
                yield body(
                    "valve", "diagonalValve", [p, *faces], labels[0], [left, right]
                )
        elif len(vs) == 5 and dist(vs[0], vs[-1]) < eps and 1.4 * h < w < 2.6 * h:
            labels = [
                v
                for v in sheet.words.values()
                if v["text"] == "M" and dist(center(v["bbox"]), (x, y)) < 0.3 * h
            ]
            if len(labels) != 1:
                continue
            # 矩形外的两只接头圆是管口的一部分。
            collars = []
            for u, sign in [(a, -1), (c, 1)]:
                circles = [
                    q
                    for q in paths
                    if "C" in q["commands"]
                    and abs(q["bbox"][2 if sign == -1 else 0] - u) < eps
                    and abs(center(q["bbox"])[1] - y) < eps
                    and 0.1 * h < dimensions(q["bbox"])[0] < 0.5 * h
                    and abs(dimensions(q["bbox"])[0] - dimensions(q["bbox"])[1]) < eps
                ]
                if len(circles) == 1:
                    collars.extend(circles)
            if len(collars) != 2:
                continue
            left, right = at(collars[0]["bbox"][0], y), at(collars[1]["bbox"][2], y)
            if left and right:
                yield body(
                    "meter", "inlineMeter", [p, *collars], labels[0], [left, right]
                )


def terminal(sheet, pt, other, eps, *, arrow_tip=False):
    # 只在水平工艺管的孤立端点查找同侧 FROM / TO 标注或跨页框。
    x, y = pt
    if abs(other[1] - y) > eps:
        return
    sign = 1 if x > other[0] else -1
    markers = []
    for w in sheet.words.values():
        if w["text"].upper() not in ("FROM", "TO"):
            continue
        h = dimensions(w["bbox"])[1]
        if dimensions(w["bbox"])[0] < h:
            continue
        u, v = center(w["bbox"])
        if -0.5 * h < sign * (u - x) < 12 * h and abs(v - y) < 2.7 * h:
            markers.append(w)
    if len(markers) != 1:
        return
    label = markers[0]
    h = dimensions(label["bbox"])[1]
    parts = [
        w
        for w in sheet.words.values()
        if -0.5 * h < sign * (center(w["bbox"])[0] - x) < 14 * h
        and abs(center(w["bbox"])[1] - y) < 2.7 * h
        and abs(center(w["bbox"])[1] - center(label["bbox"])[1]) < 1.6 * h
    ]
    role = "in" if label["text"].upper() == "FROM" else "out"
    # TO 不能跨越被删除的出口箭头，标注与线端相邻也不构成接触。
    if role == "out" and not arrow_tip:
        return
    return dict(
        id="aux-" + str(number(label["id"])),
        kind="terminal",
        form="boundaryText",
        role=role,
        paths=[],
        words=[w["id"] for w in parts],
        ports=[],
        bbox=union(w["bbox"] for w in parts),
        name=row_text(parts),
        tag="",
        source="程序",
        evidence=dict(shape="boundaryText", label=label, faces=[pt]),
    )


def on_shell(p, pt, eps):
    """测量曲线上的实际接触距离，不将贝塞尔控制点当作表面。"""
    vs = points(p)
    if p["commands"].count("M") != 1 or len(vs) != 1 + 3 * p["commands"].count("C"):
        return False
    for i in range(0, len(vs) - 3, 3):
        for n in range(41):
            t = n / 40
            u = 1 - t
            xyz = [u**3, 3 * u * u * t, 3 * u * t * t, t**3]
            pos = [sum(w * v[j] for w, v in zip(xyz, vs[i : i + 4])) for j in (0, 1)]
            if dist(pos, pt) < eps:
                return True
    return False
