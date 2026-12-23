"""局部选笔与重新分组。保留原笔编号和变更前的正式图。"""

from compound import equipment_layer, trunk_layer
from math import dist
from commit_raw import require
from runtime import union, dimensions, contains
from part_graph import hits
from ink_view import ink, within
from field_survey import montage
from sheet import number
from port_geometry import nozzle_groups


def groups(m):
    """把同层、端点接触且局部紧凑的线组作为另一种选笔范围。"""
    if hasattr(m, "fragments"):
        return m.fragments
    from collections import defaultdict

    pool = defaultdict(list)
    for k in m.v:
        p = m.s.paths[k]
        if p.get("layer") and max(dimensions(m.box[k])) < m.span * 0.06:
            pool[p["layer"]].append(k)
    choices = {}
    for keys in pool.values():
        left = set(keys)
        while left:
            seed = left.pop()
            items = [seed]
            for k in items:
                if len(items) > 80:
                    break
                for j in sorted(left):
                    if not within(m.box[k], m.box[j], m.tol * 0.38):
                        continue
                    if any(
                        hits(p, m.v[b], m.tol * 0.38)
                        for a, b in [(k, j), (j, k)]
                        for p in [m.v[a][0], m.v[a][-1]]
                    ):
                        left.remove(j)
                        items.append(j)
            if not 3 <= len(items) <= 80:
                continue
            b = union(m.box[k] for k in items)
            if max(dimensions(b)) > m.span * 0.085:
                continue
            # 同一部件范围内部的孤立装饰笔仍保留原编号。
            inside = [
                j
                for j in keys
                if contains(b, *m.box[j][:2]) and contains(b, *m.box[j][2:])
            ]
            ids = sorted(set(inside + items))
            from corridor import network

            ports = network(m).flange
            mates = [ports[j] for j in ids if j in ports]
            if mates and len(ids) + len(mates) <= 80:
                for j in ids:
                    choices[j] = sorted(set(ids + mates))
                continue
            body = nozzle_groups(m, ids)
            if (
                len(ids) <= 80
                and equipment_layer(m.s.paths[seed])
                and any(
                    trunk_layer(m.s.paths[j])
                    and any(
                        hits(p, m.v[k], m.tol * 0.6)
                        for k in ids
                        for p in (m.v[j][0], m.v[j][-1])
                    )
                    for j in m.axes
                    if j in m.v and within(m.box[j], b, m.tol)
                )
            ):
                body = ids
            if body:
                for k in body:
                    choices[k] = body
                continue
            if len(ids) <= 100:
                for k in items:
                    choices[k] = ids
    m.fragments = choices
    return choices


def fingerprint(m, ids):
    """按相对位置与局部形状比较同页笔组，不依赖原笔编号和绝对尺寸。"""
    b = union(m.box[j] for j in ids)
    scale = max(max(dimensions(b)), m.tol)
    return tuple(
        sorted(
            (
                len(m.v.get(k, [])),
                *(round(16 * (v - b[i % 2]) / scale) for i, v in enumerate(m.box[k])),
            )
            for k in ids
        )
    )


def dissect(s, image, items, seen):
    from corridor import network
    from sketch import matches

    m = ink(s)
    net = network(m)
    require(
        0 < len(items) <= 8 and all(type(k) == int and k in seen for k in items),
        "先查阅要拆分的原笔组",
    )
    photos = {}
    data = {}
    peers = {}
    for j, pens, _ in m.shapes():
        selected = groups(m).get(j, pens)
        peers.setdefault(fingerprint(m, selected), {}).setdefault(tuple(selected), j)

    for k in items:
        ids = groups(m).get(k, m.groups.get(k, [k]))
        b = union(m.box[j] for j in ids)
        ends = sorted(net.neighbors(ids, b))
        seen.update(ids + ends)

        def inkbox(j):
            return [round(v, 2) for v in m.box[j]]

        same = [
            j
            for group, j in peers.get(fingerprint(m, ids), {}).items()
            if set(group).isdisjoint(ids)
        ][:5]
        data[k] = dict(
            pens=ids,
            box=[round(v, 2) for v in b],
            touch=ends,
            text=list(dict.fromkeys(q["text"] for q in matches(m, b)))[:6],
            pieces={j: inkbox(j) for j in ids},
            same=same,
            outer={j: inkbox(j) for j in ends},
        )
        photos[k] = dict(box=b)
    for row in data.values():
        for j in row["same"]:
            if len(photos) >= 20:
                break
            photos[j] = dict(box=union(m.box[k] for k in groups(m).get(j, m.groups[j])))
            seen.add(j)
    return dict(
        groups=data,
        guide="same 是同形笔组，可进一步 dissect。pieces 原笔包围框，outer 外接笔。用 pens 子集拆分或合并，item 必须在所选笔中。",
    ), montage(image, s, photos, symbols=photos)


def regroup(s, g, op, seen):
    from drawing_tools import rebuild_all
    from sketch import save

    from pen_parts import parent

    ids = op["items"]
    parts = op["parts"]
    require(
        isinstance(ids, list)
        and 1 <= len(ids) <= 16
        and all(type(k) == int for k in ids)
        and len(set(ids)) == len(ids),
        "items 填原有主体编号",
    )
    require(
        isinstance(parts, list) and 1 <= len(parts) <= 16,
        "parts 填拆分或合并后的主体数组",
    )
    old = {s.paths[k]["id"] for k in ids}
    objects = [o for o in g["objects"] if o["id"] in old]
    require(
        len(objects) == len(old)
        and all(
            o.get("sketch") and not o["ports"] and not o.get("connection")
            for o in objects
        ),
        "只可重组未接管的手工主体",
    )
    used = {number(p) for o in objects for p in o["paths"]}
    require(used.issubset(seen), "先查阅原主体")
    stage = rebuild_all(s, [o for o in g["objects"] if o["id"] not in old])
    claimed = set()
    for row in parts:
        require(
            isinstance(row, dict)
            and isinstance(row.get("pens"), list)
            and all(type(j) is int for j in row["pens"])
            and type(row.get("item")) is int
            and row["item"] in row["pens"]
            and {parent(k) for k in row["pens"]} & {parent(k) for k in used},
            "pens 用整数数组，item 改成所保留笔中的一个编号，每个新主体至少保留一条旧笔或子段",
        )
        require(
            not claimed.intersection(row["pens"])
            and not any(
                o["id"] == s.paths[row["item"]]["id"] for o in stage["objects"]
            ),
            "同一原笔不能重复归属",
        )
        claimed.update(row["pens"])
        stage = save(s, stage, row, seen)
    require(stage != g, "分组没有变化")
    return stage


def supported(m, ids, b):
    """检查闭合轮廓或多笔围成的外壳，并独立检查外接原笔。"""
    from corridor import network

    if len(ids) < 3 or not network(m).neighbors(ids, b):
        return False
    if any(j not in m.v for j in ids):
        return False
    # 只认可能在笔组中形成闭合回路的笔段，允许同一原笔带短支架。
    graph = []
    for k in ids:
        for a, c in zip(m.v[k], m.v[k][1:]):
            if dist(a, c) > m.tol * 0.4:
                graph.append((a, c))
    if not graph or len(graph) > 800:
        return False
    # 只合并相邻的端点，不能靠包围框重叠认定闭合。
    pts = []
    edges = set()

    def node(p):
        for i, q in enumerate(pts):
            if dist(p, q) < m.tol * 0.52:
                return i
        pts.append(p)
        return len(pts) - 1

    for a, c in graph:
        i, j = node(a), node(c)
        if i != j:
            edges.add(tuple(sorted((i, j))))
    from collections import Counter

    while edges:
        degree = Counter(q for pair in edges for q in pair)
        keep = {p for p in edges if min(degree[i] for i in p) > 1}
        if len(keep) == len(edges):
            break
        edges = keep
    if not edges:
        # 成对法兰加上设备层的封闭多弧壳体。外管端面独立于泵的上盖。
        pairs = network(m).flange
        return (
            any(k in ids and j in ids for k, j in pairs.items())
            and sum(len(m.v[k]) > 10 and equipment_layer(m.s.paths[k]) for k in ids)
            >= 4
            and all(equipment_layer(m.s.paths[k]) or k in pairs.values() for k in ids)
        )
    core = union([*pts[i], *pts[i]] for pair in edges for i in pair)
    return (
        min(dimensions(core)) > 2 * m.tol
        and max(dimensions(core)) >= max(dimensions(b)) * 0.42
    )
