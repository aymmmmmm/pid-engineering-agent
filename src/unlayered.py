"""无图层图纸的正交主管。只接受有唯一进出口、方向一致的连接。"""

from collections import defaultdict
from math import dist
from field_geometry import pt
from outline_objects import caption, entity
from pipe_network import split, index_edges
from runtime import vertices, dimensions


def primitives(s):
    for p in s.paths.values():
        if not p["dash"]:
            for part, vs in enumerate(vertices(p)):
                yield p, part, list(map(pt, vs))


def straight(parts, eps):
    for p, i, vs in parts:
        if not p["strokeWidth"] or p["fill"] != "none" or len(vs) > 3:
            continue
        if any(
            min(abs(a[0] - b[0]), abs(a[1] - b[1])) > eps for a, b in zip(vs, vs[1:])
        ):
            continue
        for a, b in zip(vs, vs[1:]):
            if dist(a, b) > eps * 4:
                yield dict(
                    id=p["id"],
                    part=i,
                    a=min(a, b),
                    b=max(a, b),
                    width=round(p["strokeWidth"], 2),
                )


def frames(parts, eps):
    for p, i, v in parts:
        w, h = dimensions(p["bbox"])
        if (
            i
            or len(v) != 7
            or v[0] != v[-1]
            or not 2.4 * h < w < 10 * h
            or h < eps * 15
        ):
            continue
        if (
            v[0][0] + eps < v[5][0] < v[1][0] < v[2][0]
            and abs(v[2][1] - v[5][1]) <= eps
            and abs(v[0][0] - v[4][0]) <= eps
        ):
            yield p, v[2], "in"
            yield p, v[5], "out"


def terminals(parts, lines, eps):
    matches = defaultdict(list)
    for p, tip, role in frames(parts, eps):
        for e in lines:
            if (
                abs(e["a"][1] - e["b"][1]) <= eps
                and dist(tip, e["a" if role == "in" else "b"]) <= eps
            ):
                matches[e["width"]].append((p, tip, role))
    for width, ends in sorted(matches.items(), reverse=True):
        if (
            len(ends) == 2
            and {r for _, _, r in ends} == {"in", "out"}
            and ends[0][0] != ends[1][0]
        ):
            return width, ends
    raise ValueError("未确定同线宽的唯一进出口")


def main_segments(lines, bodies, width, eps):
    # 细线只在泵的两个端面分别有同宽实接时，沿相应水平轴取线。
    rows = set()
    for o in bodies:
        if o["kind"] != "pump":
            continue
        a, b = o["evidence"]["faces"]
        for left in lines:
            if not (
                left["a"][0] < a[0]
                and a[0] <= left["b"][0] <= b[0]
                and abs(left["a"][1] - a[1]) <= eps
                and abs(left["b"][1] - a[1]) <= eps
            ):
                continue
            if any(
                dist(e["a"], b) < eps
                and abs(e["b"][1] - b[1]) < eps
                and e["width"] == left["width"]
                for e in lines
            ):
                left["b"] = (round(a[0], 2), left["b"][1])
                rows.update([(left["width"], a[1]), (left["width"], b[1])])
    selected = [
        e
        for e in lines
        if e["width"] == width
        or any(
            e["width"] == w < width and max(abs(e[k][1] - y) for k in ("a", "b")) < eps
            for w, y in rows
        )
    ]
    if len(selected) > 800:
        raise ValueError("主管线宽与其他原笔无法分离")
    # 同轴重叠只允许笔宽以内的线帽。
    for e in selected:
        for f in selected:
            if (
                e["a"][1] == e["b"][1] == f["a"][1] == f["b"][1]
                and e["width"] == f["width"]
                and e["a"] < f["a"] < e["b"] < f["b"]
                and dist(f["a"], e["b"]) <= e["width"]
            ):
                e["b"] = f["a"]
    return selected


def valve_or_tap(s, parts, a, b, eps):
    x, y = a
    r = b[0]
    h = (r - x) / 2
    corners = [(x, y - h), (x, y + h), (r, y - h), (r, y + h)]
    strokes = {}
    tap = False
    for p, _, vs in parts:
        if (
            p["fill"] != "none"
            or p["bbox"][0] > r + eps
            or p["bbox"][2] < x - eps
            or len(vs) > 5
        ):
            continue

        def corner(v):
            return next((i for i, c in enumerate(corners) if dist(c, v) <= eps), -1)

        for u, v in zip(vs, vs[1:]):
            key = tuple(sorted((corner(u), corner(v))))
            if key[0] >= 0:
                strokes[key] = p["id"]
            if (
                abs(u[0] - (x + h)) < eps
                and abs(v[0] - (x + h)) < eps
                and y < min(u[1], v[1]) <= y + h
                and max(u[1], v[1]) > y + 2 * h
            ):
                tap = True
    if not {(0, 1), (2, 3)} <= strokes.keys():
        return
    ids = list(dict.fromkeys(strokes.values()))
    if {(0, 3), (1, 2)}.intersection(strokes):
        box = [x, y - h, r, y + h]
        return dict(
            entity(
                dict(id=strokes[0, 1], bbox=box),
                "valve",
                *caption(s, box, "valve"),
                faces=[a, b],
            ),
            paths=ids,
        )
    if len(ids) == 1 and {(0, 2), (1, 3)} <= strokes.keys() and tap:
        return dict(id=ids[0], a=a, b=b, interpretation="throughTap", markers=ids)


def waves(parts, at, eps):
    pair = {}
    for p, _, vs in parts:
        if len(vs) < 5 or dist(vs[0], at) > eps or abs(vs[-1][0] - at[0]) > eps:
            continue
        dy = vs[-1][1] - at[1]
        if 8 * eps < abs(dy) < 30 * eps and all(
            -eps <= (q[1] - at[1]) / dy <= 1 + eps for q in vs
        ):
            offset = max(vs, key=lambda q: abs(q[0] - at[0]))[0] - at[0]
            if 0.1 < -offset / dy < 0.45:
                pair[dy > 0] = (p["id"], abs(dy))
    if len(pair) == 2 and abs(pair[True][1] - pair[False][1]) <= eps:
        return [v[0] for v in pair.values()], pair[True][1]


def arrows(parts, eps):
    groups = defaultdict(list)
    for p, _, vs in parts:
        if (
            p["fill"] == "none"
            or len(vs) != 3
            and not (len(vs) == 4 and vs[0] == vs[-1])
        ):
            continue
        a, b, c = vs[:3]
        if dist(a, b) < eps * 6:
            continue
        axis = int(abs(a[1] - b[1]) > abs(a[0] - b[0]))
        if abs(a[1 - axis] - b[1 - axis]) < eps:
            groups[a, b, axis].append((p["id"], c[1 - axis] - b[1 - axis]))
    for (a, b, axis), rows in groups.items():
        if len(rows) == 2 and rows[0][1] * rows[1][1] < 0:
            yield a, b, axis, [k for k, _ in rows]


def direct(edges, start, end):
    # 枚举符合原图箭头与设备端面的简单路径。所有路径必须对共用管段同向。
    adj = index_edges(edges)
    stack = [(start, [], {start})]
    signs = {}
    work = 0
    while stack:
        point, path, seen = stack.pop()
        work += 1
        if work > 10000:
            raise ValueError("分支过多，需分区复核")
        if point == end:
            for i, m in path:
                if signs.setdefault(i, m) != m:
                    raise ValueError("共用管段方向不唯一")
            continue
        for i, m in adj[point]:
            e = edges[i]
            if e.get("sign", m) != m:
                continue
            nxt = e["b" if m == 1 else "a"]
            if nxt not in seen:
                stack.append((nxt, path + [(i, m)], seen | {nxt}))
    if not any(edges[i].get("markers") and edges[i].get("sign") for i in signs):
        raise ValueError("无完整的带箭头路线")
    return signs


def network(s, bodies):
    eps = max(s.box) / 5000
    parts = list(primitives(s))
    lines = list(straight(parts, eps))
    width, ends = terminals(parts, lines, eps)
    main = main_segments(lines, bodies, width, eps)
    edges = split(main, eps)
    for e in edges:
        sources = [
            f
            for f in main
            if e["id"] == f["id"]
            and all(
                dist(f["a"], q) + dist(q, f["b"]) < dist(f["a"], f["b"]) + 2 * eps
                for q in (e["a"], e["b"])
            )
        ]
        if len(sources) != 1:
            raise ValueError("复合原笔的管段归属不唯一")
        source = sources[0]
        e.update(part=source["part"], width=source["width"])
    nodes = index_edges(edges)
    free = {p for p, items in nodes.items() if len(items) == 1}

    def match(q):
        options = [v for v in free if dist(v, q) <= eps]
        return options[0] if len(options) == 1 else None

    stops = {}
    roles = {}
    added = []
    for p, q, role in ends:
        tip = match(q)
        if not tip:
            raise ValueError("边界不在末端")
        free.remove(tip)
        added.append(dict(entity(p, "terminal"), role=role))
        stops[tip] = p["id"]
        roles[role] = tip

    def bridge(o, a, b):
        free.difference_update((a, b))
        stops[a] = stops[b] = o["id"]
        edge = dict(a=a, b=b, id=o["id"], bridge=True)
        if o["kind"] == "pump":
            edge["sign"] = 1
        edges.append(edge)

    for o in bodies:
        if o["kind"] in ("meter", "pump"):
            a, b = map(match, o["evidence"]["faces"])
            if a and b and a != b:
                bridge(o, a, b)
    if len(free) > 120:
        raise ValueError("未接端点过多")
    for a in sorted(free):
        if a not in free:
            continue
        right = [b for b in free if b[0] > a[0] + eps and abs(b[1] - a[1]) < eps]
        if not right:
            continue
        b = min(right)
        first, last = [edges[nodes[v][0][0]] for v in (a, b)]
        if (
            first["width"] != last["width"]
            or first["a"][0] >= a[0]
            or last["b"][0] <= b[0]
        ):
            continue
        if 10 * eps < dist(a, b) < 80 * eps:
            obj = valve_or_tap(s, parts, a, b, eps)
            if obj:
                if obj.get("kind"):
                    added.append(obj)
                    bridge(obj, a, b)
                else:
                    edges.append(obj)
                    free.difference_update((a, b))
                continue
        l, r = waves(parts, a, eps), waves(parts, b, eps)
        if l and r and abs(l[1] - r[1]) < eps and 2 * l[1] < dist(a, b) < 40 * l[1]:
            edges.append(
                dict(
                    id=l[0][0],
                    a=a,
                    b=b,
                    interpretation="pairedBreak",
                    markers=l[0] + r[0],
                )
            )
            free.difference_update((a, b))
    for a, b, k, ids in arrows(parts, eps):
        for e in edges:
            if "part" not in e:
                continue
            u, v = e["a"], e["b"]
            if abs(u[1 - k] - b[1 - k]) > eps or abs(v[1 - k] - b[1 - k]) > eps:
                continue
            if (
                min(u[k], v[k]) - eps <= min(a[k], b[k])
                and max(a[k], b[k]) <= max(u[k], v[k]) + eps
            ):
                sign = 1 if (v[k] - u[k]) * (b[k] - a[k]) > 0 else -1
                if e.setdefault("sign", sign) != sign:
                    raise ValueError("同一段箭头冲突")
                e.setdefault("markers", []).extend(ids)
    signs = direct(edges, roles["in"], roles["out"])
    ports = defaultdict(list)
    directed = []
    pending = []
    for i, e in enumerate(edges):
        if i not in signs:
            pending.append(e)
            continue
        if e.get("bridge"):
            continue
        a, b = e["a"], e["b"]
        if signs[i] < 0:
            a, b = b, a
        directed.append(
            dict(e, a=a, b=b, flow=True, inferred="sign" not in e, arrow="sign" in e)
        )
        for q, d in [(a, "out"), (b, "in")]:
            if q in stops:
                ports[stops[q]].append(dict(source=e["id"], point=q, direction=d))
    return dict(
        unlayered=True,
        lines=directed,
        ports=dict(ports),
        additions=[o for o in added if o["id"] in ports],
        pending=pending,
    )
