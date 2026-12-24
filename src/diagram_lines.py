"""识别管线和符号共用图层、流向箭头叠在实线上的图纸。"""

from collections import defaultdict
from math import dist
import re

from connectors import frames
from field_geometry import arrows, segment
from pipe_network import fit, index_edges, orient, split
from runtime import center, dimensions, point_on
from sheet import number


def inline_symbol(p, words, eps):
    """端面和主体须来自同一笔，尺寸变化另用标注复核。"""
    vs = segment(p)
    if len(vs) < 4:
        return
    x, y, r, b = p["bbox"]
    w, h = dimensions(p["bbox"])
    if min(w, h) < 4 * eps:
        return
    cx, cy = center(p["bbox"])
    label = None
    kind = None
    if len(vs) == 5 and vs[0] == vs[-1]:
        sides = [(u, v) for u, v in zip(vs, vs[1:]) if abs(u[0] - v[0]) < eps]
        if len(sides) != 2 or any(abs((u[1] + v[1]) / 2 - cy) > eps for u, v in sides):
            return
        widths = [dist(a, z) for a, z in sorted(sides)]
        if min(widths) < 0.8 * max(widths):
            labels = [
                t
                for t in words
                if re.fullmatch(r"\d+[xX×]\d+", t["text"])
                and abs(center(t["bbox"])[0] - cx) < w / 2
                and 0 < t["bbox"][1] - b < 2 * h
            ]
            if len(labels) != 1:
                return
            label = labels[0]
            first, second = map(int, re.split("[xX×]", label["text"]))
            if (first - second) * (widths[0] - widths[1]) <= 0:
                return
            kind = "reducer"
        elif 0.9 < w / h < 1.1:
            labels = [
                t
                for t in words
                if t["text"] == "M" and dist(center(t["bbox"]), (cx, cy)) < 0.2 * w
            ]
            if len(labels) != 1 or not any(
                t["text"] == "FE"
                and abs(center(t["bbox"])[0] - cx) < w / 2
                and 0 < y - t["bbox"][3] < 3 * h
                for t in words
            ):
                return
            label, kind = labels[0], "meter"
    elif len(vs) == 4 and 1.5 < max(w, h) / min(w, h) < 2.5:
        corners = [(a, v) for a in (x, r) for v in (y, b)]
        if all(any(dist(q, z) < eps for q in vs) for z in corners) and any(
            abs(a - u) > w / 2 and abs(t - v) > h / 2
            for (a, t), (u, v) in zip(vs, vs[1:])
        ):
            kind = "valve"
    if kind:
        faces = [(cx, y), (cx, b)] if kind == "valve" and h > w else [(x, cy), (r, cy)]
        return dict(
            id=p["id"],
            kind=kind,
            form="inline",
            bbox=p["bbox"],
            paths=[p["id"]],
            ports=[],
            words=[],
            source="程序",
            tag="",
            captionIds=[label["id"]] if label else [],
            name=label["text"] if label else "",
            evidence=dict(shape=kind, faces=faces),
        )


def anchor_markers(edges, markers, eps):
    """箭头只能指定实际覆盖的管段方向，不能为断开的两条线补缺口。"""
    for e in edges:
        for m in markers:
            if not all(point_on(m[k], e["a"], e["b"], eps) for k in ("a", "b")):
                continue
            if dist(e["b"], m["b"]) >= eps and dist(e["a"], m["b"]) >= eps:
                continue
            if dist(e["a"], m["b"]) < eps:
                if e.get("markers"):
                    raise ValueError("同一管段存在相反箭头")
                e["a"], e["b"] = e["b"], e["a"]
            e["arrow"] = True
            e.setdefault("markers", []).append(m["id"])


def between_terminals(edges, roles):
    """仅保留接续框之间的网络。未识别末梢不作为新的入口或出口。"""
    pending = []
    while edges:
        nodes = index_edges(edges)
        leaves = {
            items[0][0]
            for p, items in nodes.items()
            if p not in roles and len(items) == 1
        }
        if not leaves:
            break
        pending.extend(edges[i] for i in sorted(leaves) if not edges[i].get("bridge"))
        edges = [e for i, e in enumerate(edges) if i not in leaves]
    nodes = index_edges(edges)
    used = set()
    for start in roles:
        if start not in nodes:
            continue
        seen, stack, ids = set(), [start], set()
        while stack:
            pos = stack.pop()
            if pos in seen:
                continue
            seen.add(pos)
            for i, sign in nodes[pos]:
                ids.add(i)
                stack.append(edges[i]["b" if sign == 1 else "a"])
        boundaries = {roles[p] for p in seen if p in roles}
        if len(boundaries) >= 2:
            used.update(ids)
    return [edges[i] for i in sorted(used)], pending


def valve_detail(p, pens, eps):
    """复合阀体须有交叉轮廓、居中的阀杆和两侧实接短管。"""
    vs = segment(p)
    if len(vs) < 7 or vs[-6] != vs[-1]:
        return
    mid, a, b, c, d, _ = vs[-6:]
    w, h = abs(a[0] - c[0]), abs(a[1] - b[1])
    if not (
        h > 4 * eps
        and 1.5 * h < w < 2.5 * h
        and abs(a[0] - b[0]) < eps
        and abs(c[0] - d[0]) < eps
        and abs(a[1] - c[1]) < eps
        and abs(b[1] - d[1]) < eps
        and dist(center([*b, *c]), mid) < eps
    ):
        return
    stems = [
        q
        for q in pens
        if len(segment(q)) == 2
        and dist(q["bbox"][2:], mid) < eps
        and abs(q["bbox"][0] - mid[0]) < eps
        and q["bbox"][1] < min(a[1], b[1])
    ]
    if len(stems) != 1:
        return
    faces, paths = [], [p["id"], stems[0]["id"]]
    for sign in (-1, 1):
        tip = (mid[0] + sign * w / 2, mid[1])
        leads = [
            (q, u)
            for q in pens
            if len(segment(q)) == 2
            for u, v in (segment(q), segment(q)[::-1])
            if dist(tip, v) < eps
            and abs(u[1] - mid[1]) < eps
            and eps < (u[0] - tip[0]) * sign < w
        ]
        if len(leads) != 1:
            return
        q, face = leads[0]
        faces.append(face)
        paths.append(q["id"])
    return dict(
        id=p["id"],
        kind="valve",
        form="inline",
        bbox=p["bbox"],
        paths=paths,
        ports=[],
        words=[],
        source="程序",
        tag="",
        captionIds=[],
        name="",
        evidence=dict(shape="valve", faces=faces),
    )


def symbols(paths, layers, words, eps):
    pens = [p for p in paths if p.get("layer") in layers and not p["dash"]]
    for p in pens:
        obj = inline_symbol(p, words, eps)
        if not obj:
            obj = valve_detail(p, pens, eps)
        elif obj["kind"] == "valve":
            # 蝶形阀体的另一个竖直端面可能由独立原笔绘制。
            vs = segment(p)
            if min(abs(a - b) for a, b in zip(vs[0], vs[-1])) < eps:
                faces = [
                    q
                    for q in pens
                    if len(segment(q)) == 2
                    and all(
                        any(dist(t, z) < eps for z in segment(q))
                        for t in (vs[0], vs[-1])
                    )
                ]
                if len(faces) == 1:
                    obj["paths"].append(faces[0]["id"])
        if obj:
            if obj["kind"] == "valve":
                x, y = center(obj["bbox"])
                w, h = dimensions(obj["bbox"])
                tags = [
                    t
                    for t in words
                    if re.fullmatch(r"(?:CV|HV|XV|FV|PV)-\d+[A-Z]?", t["text"])
                    and abs(center(t["bbox"])[0] - x) < w / 2
                    and 0 < t["bbox"][1] - obj["bbox"][3] < 2 * h
                ]
                if len(tags) == 1:
                    obj.update(tag=tags[0]["text"], words=[tags[0]["id"]])
            yield obj


def diagram_network(s, bodies, lines, eps):
    from overlay import layer

    pipes = [
        e
        for e in lines
        if (e["layer"] or "").upper().endswith(("DIAG-SYMB", "DIAG-EQPM-EX"))
        and not layer(e, "E|FUT|SIGNAL")
        and dist(e["a"], e["b"]) > 40 * eps
    ]
    if not pipes:
        return
    words = list(s.words.values())
    terminals = list(frames(s.paths.values(), words))
    if not terminals:
        return
    # 同一条线反复描画时用一份几何证据，避免把重合笔当成并联管道。
    unique = {}
    for e in pipes:
        unique.setdefault(tuple(sorted([e["a"], e["b"]])), e)
    edges = split(list(unique.values()), eps)
    markers = list(arrows(s.paths.values()))
    anchor_markers(edges, markers, eps)
    # 另一种箭头恰好填满管段端点和接续框之间的距离。
    for m in markers:
        if any(m["id"] in e.get("markers", []) for e in edges):
            continue
        if not any(
            o["role"] == "out" and dist(o["evidence"]["faces"][0], m["b"]) < eps
            for o in terminals
        ):
            continue
        touching = [
            t
            for e in edges
            for t, u in ((e["a"], e["b"]), (e["b"], e["a"]))
            if dist(t, m["a"]) < eps and point_on(t, u, m["b"], eps)
        ]
        if len(touching) == 1:
            edges.append(
                dict(id=m["id"], a=touching[0], b=m["b"], arrow=True, markers=[m["id"]])
            )
    nodes = index_edges(edges)
    tips = {p for p, attached in nodes.items() if len(attached) == 1}
    layers = {e["layer"] for e in pipes}
    shapes = list(symbols(s.paths.values(), layers, words, eps))
    matched = {}
    ports = defaultdict(list)
    roles = {}
    for p in sorted(tips):
        edge = edges[nodes[p][0][0]]
        width = s.paths[number(edge["id"])]["strokeWidth"]
        candidates = [
            o
            for o in terminals + shapes
            if any(dist(f, p) < eps for f in o["evidence"]["faces"])
        ]
        candidates.extend(
            o
            for o in bodies
            if o["form"] in ("volute", "vessel") and fit(s, o, p, eps, width)
        )
        if len(candidates) > 1:
            raise ValueError("共层管线的端点归属不唯一")
        if candidates:
            o = candidates[0]
            matched[o["id"]] = o
            ports[o["id"]].append(dict(source=edge["id"], point=p))
            if o["kind"] == "terminal":
                roles[p] = o["role"]
            elif o["kind"] == "tank":
                roles[p] = "tank"
    for key, ends in ports.items():
        if len(ends) == 2 and matched[key]["kind"] != "tank":
            edges.append(
                dict(bridge=True, a=ends[0]["point"], b=ends[1]["point"], arrow=False)
            )
    edges, pending = between_terminals(edges, roles)
    if not any(e.get("markers") for e in edges):
        return
    nodes = index_edges(edges)
    roles = {p: v for p, v in roles.items() if p in nodes and v != "tank"}
    directed = orient(edges, roles)
    for e, raw in zip(directed, (v for v in edges if not v.get("bridge")), strict=True):
        if raw.get("markers"):
            e.update(markers=raw["markers"])
    additions, confirmed = [], {}
    for key, ends in ports.items():
        if matched[key]["kind"] == "tank":
            ends = [t for t in ends if t["point"] in nodes]
        if not ends or not all(t["point"] in nodes for t in ends):
            continue
        obj = matched[key]
        if obj["kind"] != "tank" and len(ends) != (
            1 if obj["kind"] == "terminal" else 2
        ):
            raise ValueError("管口没有成对归属")
        for end in ends:
            edge = next(
                (
                    e
                    for e in directed
                    if e["id"] == end["source"] and end["point"] in (e["a"], e["b"])
                ),
                None,
            )
            if edge is None:
                raise ValueError("管口来源笔不在已定向的管网内")
            end["direction"] = "out" if end["point"] == edge["a"] else "in"
        if obj not in bodies:
            additions.append(obj)
        confirmed[key] = ends
    # 夹在两支未定向管段间的带位号阀门可以定位，暂不发布有方向的管口。
    for key, ends in ports.items():
        obj = matched[key]
        if (
            key not in confirmed
            and obj["kind"] == "valve"
            and obj.get("tag")
            and len(ends) == 2
        ):
            obj["evidence"]["contacts"] = ends
            additions.append(obj)
    return dict(lines=directed, additions=additions, ports=confirmed, pending=pending)
