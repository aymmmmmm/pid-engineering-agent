"""沿细实线和横向端面的仪表阀核实取压点。测量支路不进入输送路线。"""

from math import dist
from pipe_network import index_edges, split
from runtime import center, dimensions, point_on
from unlayered import primitives, straight
from outline_objects import entity


def fittings(parts, eps):
    for p, i, v in parts:
        if (
            i
            or len(v) != 5
            or v[0] != v[-1]
            or p["fill"] != "none"
            or len(p["subpaths"]) != 1
        ):
            continue
        x, y = center(p["bbox"])
        w, h = dimensions(p["bbox"])
        if not 7 * eps < h < 40 * eps or abs(w - h) > eps:
            continue
        # 两道水平端面和对角线，排除管线上垂直端面的主阀。
        if any(abs(abs(u[0] - z[0]) - w) > eps for u, z in zip(v, v[1:])):
            continue
        if sum(abs(u[1] - z[1]) < eps for u, z in zip(v, v[1:])) != 2:
            continue
        yield dict(id=p["id"], a=(x, y - h / 2), b=(x, y + h / 2), body=p)


def follow(o, thin, valves, main, eps):
    x, y = center(o["bbox"])
    w, h = dimensions(o["bbox"])
    tip = (x, y + h / 2)

    def nearby(p):
        return abs(p[0] - x) < 2 * w and y - h <= p[1] < y + 4 * h

    local = [e for e in thin if nearby(e["a"]) and nearby(e["b"])]
    local.extend(v for v in valves.values() if nearby(v["a"]) and nearby(v["b"]))
    if not local or len(local) > 60:
        return
    try:
        edges = split(local, eps)
    except ValueError:
        return
    nodes = index_edges(edges)
    starts = [p for p in nodes if dist(p, tip) < eps]
    if len(starts) != 1 or len(nodes[starts[0]]) != 1:
        return
    stack = [(starts[0], [], {starts[0]})]
    hits = []
    while stack:
        p, walk, seen = stack.pop()
        touched = [e for e in main if point_on(p, e["a"], e["b"], eps)]
        if touched:
            hits.extend((e, p, walk) for e in touched)
            continue
        if len(walk) >= 12:
            continue
        for i, m in nodes[p]:
            e = edges[i]
            q = e["b" if m == 1 else "a"]
            if q not in seen and q[1] >= p[1] - eps:
                stack.append((q, walk + [e], seen | {q}))
    if len(hits) != 1:
        return
    pipe, at, walk = hits[0]
    bodies = [e["id"] for e in walk if e["id"] in valves]
    legs = [e for e in walk if e["id"] not in valves]
    if not bodies or len(legs) < 2:
        return
    return dict(
        instrument=o["id"],
        main=pipe["id"],
        at=list(at),
        fitting=bodies[0],
        legs=[e["id"] for e in legs],
        directed=False,
        segments=legs,
        valves=bodies,
    )


def annotate(s, objects, network):
    eps = max(s.box) / 5000
    main = [
        e for e in network["lines"] if "part" in e and abs(e["a"][1] - e["b"][1]) < eps
    ]
    if not main:
        return objects
    parts = list(primitives(s))
    width = max(v["width"] for v in main)
    ids = {v["id"] for v in main}
    thin = [
        e
        for e in straight(parts, eps)
        if eps < e["width"] < width and e["id"] not in ids
    ]
    used = {k for o in objects for k in o["paths"]}
    valves = {v["id"]: v for v in fittings(parts, eps) if v["id"] not in used}
    result = []
    added = {}
    for o in objects:
        if o["kind"] == "instrument" and o.get("tag", "").startswith(
            ("PI-", "PIT-", "PSH-", "PT-")
        ):
            branch = follow(o, thin, valves, main, eps)
            if branch:
                o = dict(o, pressureBranch=branch)
                for k in branch["valves"]:
                    added[k] = entity(valves[k]["body"], "fitting")
        result.append(o)
    return result + list(added.values())
