"""沿连续管线定位覆盖在管上的阀体和立式泵。保留原笔和切分区间。"""

from collections import defaultdict
from math import dist
import re

from field_geometry import segment
from runtime import center, dimensions, union


def layer(p, kind):
    return bool(
        re.search(rf"(?:^|[-_ ])(?:{kind})(?:[-_ ]|$)", p.get("layer") or "", re.I)
    )


def marker(p):
    """凹尾箭头由尖点、两翼和凹点组成，排除梯形与普通矩形。"""
    vs = segment(p)
    if len(vs) != 5 or vs[0] != vs[-1]:
        return
    for i, tip in enumerate(vs[:4]):
        u, v, tail = vs[(i - 1) % 4], vs[(i + 1) % 4], vs[(i + 2) % 4]
        if (
            abs(u[0] - v[0]) < 0.05
            and abs(tip[1] - tail[1]) < 0.05
            and abs((u[1] + v[1]) / 2 - tip[1]) < 0.05
            and (tip[0] - tail[0]) * (tail[0] - u[0]) > 0
            and 0.55 * dist(u, v) < dist(tip, tail) < 2.5 * dist(u, v)
        ):
            return tip, tail


def component(kind, parts, label, faces):
    return dict(
        kind=kind,
        id=parts[0]["id"],
        tag=label["text"],
        name="",
        ports=[],
        words=[],
        captionIds=[label["id"]],
        paths=[p["id"] for p in parts],
        bbox=union(p["bbox"] for p in parts),
        source="程序",
        form="overlay" if kind == "valve" else "verticalPump",
        evidence=dict(label=label, faces=faces, shape=kind),
    )


def valves(paths, labels, lo, hi, y, eps):
    for w in labels:
        x, z = center(w["bbox"])
        h = dimensions(w["bbox"])[1]
        if not lo < x < hi or not h < abs(z - y) < 3 * h:
            continue
        # 两端面须跨越管中心，且关于位号中心成对出现。
        faces = defaultdict(list)
        for p in paths:
            a, b, c, d = p["bbox"]
            if a > x + 1.7 * h or c < x - 1.7 * h or not b <= y <= d:
                continue
            vs = segment(p)
            for u, v in zip(vs, vs[1:]):
                if (
                    abs(u[0] - x) < 1.7 * h
                    and abs(u[0] - v[0]) < eps
                    and abs((u[1] + v[1]) / 2 - y) < eps
                    and 0.6 * h < abs(u[1] - v[1]) < 1.4 * h
                ):
                    faces[u[0]].append(p)
        if len(faces) != 2:
            continue
        left, right = sorted(faces)
        if not (
            lo <= left < x < right <= hi
            and abs((left + right) / 2 - x) < eps
            and 1.4 * h < right - left < 2.6 * h
        ):
            continue
        body = {p["id"]: p for p in faces[left] + faces[right]}
        for p in paths:
            a, b, c, d = p["bbox"]
            if (
                left + eps < a < c < right - eps
                and y - h < b <= d < y + h
                and d - b > eps
            ):
                body[p["id"]] = p
        if len(body) == 2 and len(set(body)) == len(faces[left]) + len(faces[right]):
            continue
        yield component("valve", list(body.values()), w, [(left, y), (right, y)])


def pumps(paths, labels, runs, eps):
    for p in paths:
        vs = segment(p)
        a, b, c, d = p["bbox"]
        w, h = dimensions(p["bbox"])
        if (
            len(vs) != 4
            or abs(vs[0][1] - b) > eps
            or abs(vs[-1][1] - b) > eps
            or not 0.5 * h < w < h
        ):
            continue
        if abs(vs[1][1] - d) > eps or abs(vs[2][1] - d) > eps:
            continue
        tags = [
            v
            for v in labels
            if abs(center(v["bbox"])[0] - (a + c) / 2) < w * 0.12
            and d < center(v["bbox"])[1] < d + 0.5 * h
        ]
        if len(tags) != 1:
            continue
        inlet = [e["b"] for e in runs if abs(e["b"][0] - a) < eps and b < e["b"][1] < d]
        outlet = [
            e["a"] for e in runs if a < e["a"][0] < c and b - h * 0.5 < e["a"][1] < b
        ]
        if len(inlet) != 1 or len(outlet) != 1:
            continue
        y = outlet[0][1]
        parts = [
            q
            for q in paths
            if q is not p
            and q["bbox"][0] >= a
            and q["bbox"][2] <= c
            and q["bbox"][1] >= y - h * 0.2
            and q["bbox"][3] <= d
        ]
        if not any(dist(outlet[0], t) < eps for q in parts for t in segment(q)):
            continue
        shafts = [
            q
            for q in parts
            if dimensions(q["bbox"])[0] < eps and dimensions(q["bbox"])[1] > 0.6 * h
        ]
        if len(shafts) == 2:
            yield component("pump", [p, *parts], tags[0], [inlet[0], outlet[0]])


def overlay(sheet, lines, eps):
    pens = list(sheet.paths.values())
    valve_paths = [p for p in pens if layer(p, "VALV|VALVE") and not p["dash"]]
    if not valve_paths:
        return
    arrows = [
        (p["id"], m)
        for p in pens
        if layer(p, "PIPE|PIPING") and not p["dash"] and (m := marker(p))
    ]
    runs = []
    for e in lines:
        if not layer(e, "PIPE|PIPING") or abs(e["a"][1] - e["b"][1]) > eps:
            continue
        left, right = sorted([e["a"], e["b"]])
        votes = [
            (k, tip[0] > tail[0])
            for k, (tip, tail) in arrows
            if abs(tip[1] - left[1]) < eps
            and left[0] - eps <= tip[0] <= right[0] + eps
            and left[0] < tail[0] < right[0]
        ]
        if not votes or len({v for _, v in votes}) != 1:
            continue
        run = dict(
            id=e["id"],
            a=left,
            b=right,
            flow=True,
            inferred=True,
            markers=[k for k, v in votes],
        )
        if not votes[0][1]:
            run.update(a=right, b=left)
        runs.append(run)
    if not runs:
        return
    words = list(sheet.words.values())
    vl = [v for v in words if re.fullmatch(r"[A-Z]{1,4}V\d*-\d+[A-Z]?", v["text"])]
    pl = [v for v in words if re.fullmatch(r"(?:PMP|P)-\d+[A-Z]?", v["text"])]
    bodies = list(pumps([p for p in pens if layer(p, "EQPM|EQUIPMENT")], pl, runs, eps))
    ports = defaultdict(list)
    fragments = []
    for e in runs:
        a, b = e["a"], e["b"]
        lo, hi = sorted([a[0], b[0]])
        items = sorted(
            valves(valve_paths, vl, lo, hi, a[1], eps),
            key=lambda o: o["bbox"][0],
            reverse=a[0] > b[0],
        )
        if not items:
            continue
        # 连续管段可能覆盖尚未识别的阀体，不能跨越缺失端面。
        used = {i for o in items for i in o["paths"]}
        for p in valve_paths:
            if p["id"] in used:
                continue
            vs = segment(p)
            if any(
                abs(u[0] - v[0]) < eps
                and lo < u[0] < hi
                and min(u[1], v[1]) + eps < a[1] < max(u[1], v[1]) - eps
                for u, v in zip(vs, vs[1:])
            ):
                raise ValueError("管内仍有未归属的阀门端面")
        for o in bodies:
            if o["kind"] != "pump":
                continue
            for j, p in enumerate(o["evidence"]["faces"]):
                if dist(p, [b, a][j]) < eps:
                    ports[o["id"]].append(
                        dict(point=p, source=e["id"], direction=["in", "out"][j])
                    )
        cursor = a
        for o in items:
            u, v = o["evidence"]["faces"][:: 1 if a[0] < b[0] else -1]
            if (u[0] - cursor[0]) * (b[0] - a[0]) <= 0:
                raise ValueError("阀体投影重叠")
            fragments.append(dict(e, a=cursor, b=u))
            ports[o["id"]] = [
                dict(point=t, source=e["id"], direction=d)
                for t, d in [(u, "in"), (v, "out")]
            ]
            cursor = v
        fragments.append(dict(e, a=cursor))
        bodies.extend(items)
    if not fragments:
        return
    if any(len(ports[o["id"]]) != 2 for o in bodies):
        raise ValueError("连续管段上的管口不完整")
    return dict(
        lines=fragments, ports=dict(ports), additions=bodies, pending=[], scope="local"
    )
