"""从带工艺图层的正交管段、箭头和实际端面生成可追溯的局部网络。"""

from collections import defaultdict
from math import dist
from field_geometry import segment, pt
from inline_symbols import process_layer, inline, terminal, nozzle, on_shell
from runtime import center
from sheet import number


def arrowheads(sheet, lines, eps):
    """三角形外框必须以底边中点接在同线宽工艺管上。"""
    for p in sheet.paths.values():
        if p["dash"] or not p["strokeWidth"]:
            continue
        vs = segment(p)
        if len(vs) != 4 or vs[0] != vs[-1]:
            continue
        for i, tip in enumerate(vs[:3]):
            u, v = [q for j, q in enumerate(vs[:3]) if i != j]
            a = pt(center([*u, *v]))
            w = dist(u, v)
            if not 4 * eps < w < 48 * eps or not 1.45 * w < dist(a, tip) < 5 * w:
                continue
            j = int(abs(u[1] - v[1]) < eps)
            if abs(u[j] - v[j]) > eps or abs(a[1 - j] - tip[1 - j]) > eps:
                continue
            if any(
                e["width"] == p["strokeWidth"]
                and dist(a, b) < eps
                and abs(z[1 - j] - a[1 - j]) < eps
                and (z[j] - a[j]) * (tip[j] - a[j]) < 0
                for e in lines
                for b, z in ((e["a"], e["b"]), (e["b"], e["a"]))
            ):
                yield dict(id=p["id"], a=a, b=tip, arrow=True, width=p["strokeWidth"])
                break


def split(lines, eps):
    """端点落在管段内部时切分。中段交叉没有端点，保持分离。"""
    from bisect import bisect_left, bisect_right
    from math import floor

    buckets = defaultdict(list)
    nodes = []

    def node(p):
        x, y = (floor(c / eps) for c in p)
        near = [
            q
            for i in range(x - 1, x + 2)
            for j in range(y - 1, y + 2)
            for q in buckets.get((i, j), ())
            if dist(p, q) <= eps
        ]
        if len(near) > 1:
            raise ValueError("多个管端同时落入容差")
        if near:
            return near[0]
        buckets[x, y].append(p)
        nodes.append(p)
        return p

    normalized = [dict(e, a=node(e["a"]), b=node(e["b"])) for e in lines]
    # 按垂直于管段的坐标找端点，跨网格的长管仍查全长。
    ordered = [sorted((p[1 - i], p) for p in nodes) for i in (0, 1)]
    coords = [[v for v, _ in group] for group in ordered]
    out = []
    for e in normalized:
        a, b = e["a"], e["b"]
        axis = int(abs(a[1] - b[1]) > abs(a[0] - b[0]))
        lo, hi = sorted([a[axis], b[axis]])
        c = a[1 - axis]
        start = bisect_left(coords[axis], c - eps)
        stop = bisect_right(coords[axis], c + eps)
        mid = [
            p
            for _, p in ordered[axis][start:stop]
            if lo + eps < p[axis] < hi - eps and abs(p[1 - axis] - a[1 - axis]) < eps
        ]
        if mid and e.get("arrow"):
            raise ValueError("箭头内部有分支")
        chain = [a, *sorted(mid, key=lambda p: dist(a, p)), b]
        for u, v in zip(chain, chain[1:]):
            if u != v:
                out.append(dict(id=e["id"], a=u, b=v, arrow=e.get("arrow", False)))
    return out


def index_edges(edges):
    incident = defaultdict(list)
    for i, e in enumerate(edges):
        incident[e["a"]].append((i, 1))
        incident[e["b"]].append((i, -1))
    return incident


def fit(s, o, p, eps, width):
    x, y = p
    a, b, c, d = o["bbox"]
    if o["evidence"].get("faces"):
        return p in o["evidence"]["faces"]
    if o["form"] == "vessel":
        from adaptive_lines import side

        return any(side(s, o, p, f, eps) for f in (0, 2))
    if o["form"] != "volute" or not b <= y <= d:
        return False
    if abs(x - a) < width + eps:
        return on_shell(s.paths[number(o["id"])], p, width / 2 + eps)
    if abs(x - c) > eps:
        return False
    for pen in o["paths"]:
        vs = segment(s.paths[number(pen)])
        if any(
            max(abs(u - x), abs(v - x), abs(y - (r + t) / 2)) < eps
            and abs(r - t) > 2 * eps
            for (u, r), (v, t) in zip(vs, vs[1:])
        ):
            return True
    return False


def orient(edges, roles):
    """端点只能通过同一对象的两个管口传递方向。分支上有多解时暂不定向。"""
    incident = index_edges(edges)
    signs = {}

    def put(i, sign):
        if i in signs and signs[i] != sign:
            raise ValueError("箭头和边界方向冲突")
        signs[i] = sign

    for i, e in enumerate(edges):
        if e.get("arrow"):
            put(i, 1)
    for p, role in roles.items():
        if len(incident[p]) != 1:
            raise ValueError("边界端口不唯一")
        i, m = incident[p][0]
        put(i, m if role == "in" else -m)
    while True:
        old = len(signs)
        for pairs in incident.values():
            if len(pairs) < 2:
                continue
            fixed = {signs[i] * m for i, m in pairs if i in signs}
            unknown = [(i, m) for i, m in pairs if i not in signs]
            if len(fixed) != 1:
                continue
            if not unknown:
                raise ValueError("节点只有汇入或只有流出")
            if len(unknown) == 1:
                i, m = unknown[0]
                put(i, -m * next(iter(fixed)))
        if len(signs) == old:
            break
    if len(signs) < len(edges):
        raise ValueError("无法唯一确定全部管段方向")
    return [
        dict(
            id=e["id"],
            a=e["a"] if signs[i] > 0 else e["b"],
            b=e["b"] if signs[i] > 0 else e["a"],
            flow=True,
            inferred=not e["arrow"],
        )
        for i, e in enumerate(edges)
        if not e.get("bridge")
    ]


def trace(s, bodies, lines, eps):
    pipes = [e for e in lines if process_layer(e["layer"])]
    if not pipes:
        return None
    arrows = list(arrowheads(s, pipes, eps))
    if not arrows:
        return None
    edges = split([*pipes, *arrows], eps)
    incident = index_edges(edges)
    tips = {p for p, items in incident.items() if len(items) == 1}
    additions = list(inline(s, tips, eps))
    ports = defaultdict(list)
    roles = {}
    for p in sorted(tips):
        i, m = incident[p][0]
        e = edges[i]
        pen = s.paths[number(e["id"])]
        matches = [
            o for o in bodies + additions if fit(s, o, p, eps, pen["strokeWidth"])
        ]
        if len(matches) > 1:
            raise ValueError("管端接触多个对象")
        if matches:
            o = matches[0]
        else:
            o = terminal(
                s, p, e["b" if m == 1 else "a"], eps, arrow_tip=e["arrow"] and m == -1
            )
            if not o:
                continue
            roles[p] = o["role"]
            additions.append(o)
        ports[o["id"]].append(dict(source=e["id"], point=p))
    if not roles:
        return None
    # 仅保留两端能到达对象的管段，未归属的末梢另存。
    stops = {v["point"] for item in ports.values() for v in item}
    pending = []
    while True:
        incident = index_edges(edges)
        dead = {
            items[0][0]
            for p, items in incident.items()
            if p not in stops and len(items) == 1
        }
        if not dead:
            break
        pending.extend(edges[i] for i in sorted(dead))
        edges = [e for i, e in enumerate(edges) if i not in dead]
    nodes = index_edges(edges)
    # 不能因删除未识别支路而把有向支管误判为直通。
    if any(e["arrow"] for e in pending):
        raise ValueError("存在未接到可验证端口的箭头")

    if not any(e["arrow"] for e in edges):
        return None
    for o in bodies + additions:
        ends = ports.get(o["id"], [])
        if not ends:
            continue
        if any(v["point"] not in nodes for v in ends):
            raise ValueError("对象管口与管网断开")
        if o["kind"] in ("terminal", "tank"):
            continue
        if len(ends) != 2:
            raise ValueError("设备管口不完整")
        edges.append(
            dict(a=ends[0]["point"], b=ends[1]["point"], bridge=True, arrow=False)
        )
    directed = orient(edges, roles)
    for item in ports.values():
        for port in item:
            e = next(
                (
                    e
                    for e in directed
                    if e["id"] == port["source"] and port["point"] in (e["a"], e["b"])
                ),
                None,
            )
            if e is None:
                raise ValueError("管口来源笔不在已定向的管网内")
            port["direction"] = "out" if port["point"] == e["a"] else "in"

    return dict(lines=directed, additions=additions, ports=dict(ports), pending=pending)


def extend(s, recognition, lines, eps):
    bodies = recognition["bodies"]
    for o in bodies:
        if o["form"] == "doubleCasing":
            nozzle(s, o, eps)
    try:
        result = trace(s, bodies, lines, eps)
        if not result:
            from overlay import overlay

            result = overlay(s, lines, eps)
        if not result:
            from diagram_lines import diagram_network

            result = diagram_network(s, bodies, lines, eps)
    except ValueError as exc:
        recognition["networkReview"] = str(exc)
        return
    if result:
        recognition["network"] = result
        new = {e["id"] for e in result["lines"]}
        new.update(k for e in result["lines"] for k in e.get("markers", []))
        s.lines = [e for e in s.lines if e["id"] not in new] + result["lines"]
