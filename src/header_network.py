"""以进出口接续框、主管两端和设备实接证据筛选管线，图层名只用作分组。"""

from collections import defaultdict
from math import dist
import re
from connectors import SHEET
from field_geometry import segment, pt
from native_assembly import unique
from outline_objects import entity, inside
from pipe_network import split, index_edges
from runtime import center, dimensions, vertices
from unlayered import direct


def boundaries(s, lines, eps):
    for p in s.paths.values():
        x, y, r, b = p["bbox"]
        w, h = dimensions(p["bbox"])
        if not 1.5 * h < w < 7 * h or h < eps * 8 or p["fill"] != "none":
            continue
        vs = segment(p)
        mid = (y + b) / 2
        if (
            len(vs) < 6
            or vs[0] != vs[-1]
            or not any(dist(q, (r, mid)) < eps for q in vs)
        ):
            continue
        peer = unique(
            t
            for t in s.words.values()
            if SHEET.fullmatch(t["text"]) and inside(p["bbox"], center(t["bbox"]))
        )
        if not peer:
            continue
        dirs = [
            t
            for t in s.words.values()
            if t["text"] in ["FROM", "TO"]
            and x - h * 0.25 < t["bbox"][0] < r
            and y - 1.5 * h < center(t["bbox"])[1] < y
        ]
        if len(dirs) != 1:
            continue
        inlet = dirs[0]["text"] == "FROM"
        role = "in" if inlet else "out"
        tip = pt([r if inlet else x, mid])
        e = unique(
            e
            for e in lines
            if abs(e["a"][1] - e["b"][1]) < eps
            and dist(tip, e["a" if inlet else "b"]) < eps
        )
        if not e:
            continue
        obj = entity(p, "terminal", faces=[tip], targetSheet=peer["text"])
        obj.update(
            role=role,
            name=dirs[0]["text"] + " " + peer["text"],
            captionIds=[peer["id"], dirs[0]["id"]],
        )
        yield e["layer"], obj, e["a" if inlet else "b"]


def service(s, edges):
    # 只在主管段的标注行找相邻的管径和介质缩写。
    codes = defaultdict(list)
    for e in edges:
        a, b = e["a"], e["b"]
        if abs(a[1] - b[1]) > 0.5:
            continue
        words = sorted(
            (
                t
                for t in s.words.values()
                if a[0] < center(t["bbox"])[0] < b[0]
                and 0 < a[1] - center(t["bbox"])[1] < 1.35 * dimensions(t["bbox"])[1]
            ),
            key=lambda t: t["bbox"][0],
        )
        for first, last in zip(words, words[1:]):
            if (
                re.fullmatch(r'\d+(?:"|″|MM)', first["text"])
                and re.fullmatch("[A-Z]{2,5}", last["text"])
                and last["bbox"][0] - first["bbox"][2] < dimensions(last["bbox"])[1]
            ):
                codes[first["text"] + " " + last["text"]].extend(
                    [first["id"], last["id"]]
                )
    return codes


def gap_symbol(s, a, b, eps):
    x, y = a
    r = b[0]
    w = r - x
    if not 6 * eps < w < 80 * eps:
        return
    paths = []
    for p in s.paths.values():
        l, t, u, z = p["bbox"]
        if (
            l < x - eps
            or u > r + eps
            or t < y - w
            or z > y + w
            or p["fill"] != "none"
            or p["dash"]
        ):
            continue
        v = segment(p)
        if len(v) == 2:
            paths.append((p, v))
        if (
            len(v) not in (4, 5)
            or not 0.25 * w < z - t < 1.5 * w
            or abs(t + z - 2 * y) > eps
        ):
            continue
        if not all(
            min(abs(q[0] - x), abs(q[0] - r)) < eps
            and min(abs(q[1] - t), abs(q[1] - z)) < eps
            for q in v
        ):
            continue
        sides = [
            m[0]
            for m, n in zip(v, v[1:])
            if abs(m[0] - n[0]) < eps and abs(m[1] - n[1]) > eps
        ]
        if (
            len(sides) == 2
            and abs(abs(sides[1] - sides[0]) - w) < eps
            and any(
                abs(m[0] - n[0]) > eps and abs(m[1] - n[1]) > eps
                for m, n in zip(v, v[1:])
            )
        ):
            return entity(p, "valve", faces=[a, b])
    faces = []
    for q in (a, b):
        face = unique(
            (p, sorted(v))
            for p, v in paths
            if dist(center(p["bbox"]), q) < eps
            and abs(v[0][0] - v[1][0]) < eps
            and 0.3 * w < dist(*v) < 1.6 * w
        )
        if not face:
            return
        faces.append(face)
    if abs(dist(*faces[0][1]) - dist(*faces[1][1])) < eps:
        return
    sides = [
        unique(
            p["id"]
            for p, v in paths
            if all(dist(c, d) < eps for c, d in zip(sorted(v), (left, right)))
        )
        for left, right in zip(faces[0][1], faces[1][1])
    ]
    if all(sides):
        ids = [f[0]["id"] for f in faces] + sides
        return dict(id=ids[0], a=a, b=b, interpretation="diameterChange", markers=ids)


def trace(s, bodies, lines):
    eps = max(s.box) / 5000
    groups = defaultdict(list)
    for layer, obj, tip in boundaries(s, lines, eps):
        groups[layer].append((obj, tip))
    choices = []
    for layer, ends in groups.items():
        if len(ends) != 2 or {o["role"] for o, _ in ends} != {"in", "out"}:
            continue
        members = [e for e in lines if e["layer"] == layer]
        if len(members) > 700:
            continue
        try:
            result = connect(s, bodies, members, ends, eps)
        except ValueError:
            continue
        choices.append(result)
    return unique(choices)


def band_arrows(paths, edge, eps):
    # 填充箭头被拆成上下或左右对称的细带。靠轴两带的宽边在尾部齐平，尖端在轴上相交。
    a, b = edge["a"], edge["b"]
    axis = int(abs(b[1] - a[1]) > abs(b[0] - a[0]))
    j = 1 - axis
    half = [[], []]
    for p in paths:
        box = p["bbox"]
        size = dimensions(box)
        if not (size[axis] > 8 * eps and 0 < size[j] < 0.2 * size[axis]):
            continue
        if box[axis] < a[axis] - eps or box[axis + 2] > b[axis] + eps:
            continue
        if min(abs(box[j] - a[j]), abs(box[j + 2] - a[j])) > eps * 0.5:
            continue
        points = [v for part in vertices(p) for v in part]
        inner = [v[axis] for v in points if abs(v[j] - a[j]) < eps * 0.5]
        outer = [v[axis] for v in points if abs(v[j] - a[j]) >= eps * 0.5]
        if not inner or not outer:
            continue
        if abs(min(inner) - min(outer)) < eps and max(inner) - max(outer) > eps:
            sign = 1
        elif abs(max(inner) - max(outer)) < eps and min(outer) - min(inner) > eps:
            sign = -1
        else:
            continue
        half[int(center(box)[j] > a[j])].append((p["id"], sign, min(inner), max(inner)))
    for pid, sign, lo, hi in half[0]:
        for other, direction, x, y in half[1]:
            if sign == direction and abs(x - lo) + abs(y - hi) < eps:
                yield sign, [pid, other]


def connect(s, bodies, members, ends, eps):
    edges = split(members, eps)
    filled = [
        p
        for p in s.paths.values()
        if p["fill"] != "none"
        and p["commands"].count("L") >= 2
        and max(dimensions(p["bbox"])) > eps * 8
    ]
    for e in edges:
        for sign, ids in band_arrows(filled, e, eps):
            if e.setdefault("sign", sign) != sign:
                raise ValueError("同管段箭头方向冲突")
            e.setdefault("markers", []).extend(ids)
    nodes = index_edges(edges)
    free = {q for q, items in nodes.items() if len(items) == 1}
    if len(free) > 150:
        raise ValueError("管端数量超出局部推断范围")
    stops = {}
    added = []
    roles = {}
    for obj, q in ends:
        if q not in free:
            raise ValueError("边界不唯一")
        free.remove(q)
        stops[q] = obj["id"]
        added.append(obj)
        roles[obj["role"]] = q
        edge = edges[nodes[q][0][0]]
        if edge.setdefault("sign", 1) != 1:
            raise ValueError("箭头与图纸进出口冲突")
        edge.setdefault("markers", []).append(obj["id"])

    def bridge(o, a, b):
        free.remove(a)
        free.remove(b)
        stops[a] = stops[b] = o["id"]
        edge = dict(a=a, b=b, id=o["id"], bridge=True)
        if o["kind"] == "pump":
            edge.update(sign=1)
        edges.append(edge)

    count = 0
    for o in bodies:
        if o["form"] == "canPump":
            pair = [
                unique(v for v in free if dist(v, q) < eps)
                for q in o["evidence"]["faces"]
            ]
        elif o["form"] == "reservoir":
            pair = sorted(
                q
                for q in free
                if inside(o["bbox"], q)
                and abs(edges[nodes[q][0][0]]["a"][0] - edges[nodes[q][0][0]]["b"][0])
                < eps
            )
        else:
            continue
        if len(pair) == 2 and all(pair) and pair[0] != pair[1]:
            bridge(o, *pair)
            count += 1
    if not count:
        raise ValueError("无设备实接")
    for a in sorted(free):
        if a not in free:
            continue
        b = min(
            (q for q in free if q[0] > a[0] + eps and abs(q[1] - a[1]) < eps),
            default=None,
        )
        if not b or edges[nodes[a][0][0]]["b"] != a or edges[nodes[b][0][0]]["a"] != b:
            continue
        gap = gap_symbol(s, a, b, eps)
        if not gap:
            continue
        if gap.get("kind"):
            added.append(gap)
            bridge(gap, a, b)
        else:
            free.difference_update([a, b])
            edges.append(gap)
    signs = direct(edges, roles["in"], roles["out"])
    # 断口两侧可分别追到边界时保留局部邻接，绝不生成越过空白的边。
    for q in sorted(free):
        choices = []
        for start, end in [(roles["in"], q), (q, roles["out"])]:
            try:
                partial = direct(edges, start, end)
            except ValueError:
                continue
            if all(signs.get(i, m) == m for i, m in partial.items()):
                choices.append(partial)
        if len(choices) == 1:
            signs.update(choices[0])
    if any(i not in signs and e.get("bridge") for i, e in enumerate(edges)):
        raise ValueError("存在未贯通的设备")
    ports = defaultdict(list)
    directed = []
    for i, m in signs.items():
        e = edges[i]
        if e.get("bridge"):
            continue
        a, b = (e["a"], e["b"]) if m == 1 else (e["b"], e["a"])
        directed.append(dict(e, a=a, b=b, inferred=True, flow=True))
        for q, direction in [(a, "out"), (b, "in")]:
            if q in stops:
                ports[stops[q]].append(
                    dict(point=q, source=e["id"], direction=direction)
                )
    active = [edges[i] for i in signs if not edges[i].get("bridge")]
    codes = service(s, active)
    for obj, q in ends:
        # 仅使用由该接续口向内、经过首个阀门前后可见的同口径标注。
        nearby = [
            e
            for e in active
            if abs(e["a"][1] - q[1]) < eps
            and abs(e["b"][1] - q[1]) < eps
            and min(dist(q, e["a"]), dist(q, e["b"])) < max(s.box) * 0.15
        ]
        labels = service(s, nearby)
        if len(labels) == 1:
            key = next(iter(labels))
            obj["evidence"]["connector"] = dict(
                peer=obj["evidence"]["targetSheet"], key=key, words=labels[key]
            )
    return dict(
        ports=dict(ports),
        lines=directed,
        additions=added,
        pending=[e for i, e in enumerate(edges) if i not in signs],
        services=dict(codes),
        openTips=sorted(free),
    )
