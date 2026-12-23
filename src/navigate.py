"""沿指定原笔走到下一处分支。选择序列可独立复算，不依赖出口搜索。"""

from compound import trunk_layer
from math import dist
from commit_raw import require
from corridor import axis, network
from field_survey import montage
from ink_view import ink
from part_graph import hits
from runtime import union, contains


def signed(k, a, b):
    i = axis(a, b)
    return k if b[i] > a[i] else -k


def initial(net, k, a, b):
    # 折线首尾同号时，以两端在主轴上的相对位置决定进入方向。
    v = net.m.v.get(k, [])
    if len(v) >= 3 and (k in net.detached or k in getattr(net, "bends", set())):
        i = axis(v[0], v[-1])
        return (k if v[-1][i] > v[0][i] else -k) * (1 if dist(a, v[0]) < net.e else -1)

    return signed(k, a, b)


def starts(net, ids, box):
    return [
        (initial(net, k, a, b), a, b)
        for k, x, y in net.port_segments()
        if k not in ids
        for a, b in [(x, y), (y, x)]
        if (
            (k not in net.detached and k not in getattr(net, "bends", set()))
            or a in (net.m.v[k][0], net.m.v[k][-1])
        )
        and contains(box, *a, net.e)
        and (
            not contains(box, *b, net.e)
            or (
                trunk_layer(net.m.s.paths[k])
                and not any(hits(b, net.m.v.get(j, []), net.e) for j in ids)
            )
        )
        and any(hits(a, net.m.v.get(j, []), net.e) for j in ids)
    ]


def follow(net, trail, *, reverse=False):
    sense = -1 if reverse else 1
    require(
        isinstance(trail, list)
        and 1 <= len(trail) <= 64
        and all(type(v) == int and v != 0 for v in trail),
        "trail 填有方向的原笔号",
    )
    from port_repair import activate

    net = activate(net, trail)
    start, *decisions = trail
    segments = [
        (a, b)
        for k, x, y in net.runs
        if k == abs(start)
        for a, b in [(x, y), (y, x)]
        if initial(net, k, a, b) == start
        and (
            k not in getattr(net, "bends", set())
            and k not in net.recovered
            or not any(j == k and dist(z, b) > net.e for j, z in net.contact(a))
        )
    ]
    if len(segments) > 1:
        # 同向的两段直角折管只允许从开口端开始。
        ends = [p for j, x, y in net.runs if j == abs(start) for p in (x, y)]
        segments = [(x, y) for x, y in segments if ends.count(x) == 1]
    require(len(segments) == 1, "起始笔应是方向唯一的直线")
    a, b = segments[0]
    k = abs(start)
    path = []
    visited = set()
    for _ in range(72):
        require((k, a, b) not in visited, "重复走回原管段，请更改分支")
        visited.add((k, a, b))
        arrow = net.arrow_extensions.get(k)
        require(
            not arrow or sense * signed(k, a, b) * arrow[1] > 0,
            "行进方向与原图箭头相反",
        )
        i = axis(a, b)
        # 先处理处于直管中间、端点确实落在直管上的支路。
        junctions = []
        for j, x, y in net.runs:
            if (
                j == k
                or (axis(x, y) == i and j not in net.recovered)
                or k in net.band_axes
                and j not in net.band_axes
            ):
                continue
            for p, q in [(x, y), (y, x)]:
                if min(dist(p, a), dist(p, b)) > net.e and hits(p, [a, b], net.e):
                    junctions.append((dist(p, a), j, p, q))
        if junctions:
            length, _, end, _ = min(junctions)
            options = [("line", k, b, end, [])] + [
                ("line", j, q, end, [])
                for d, j, p, q in junctions
                if abs(d - length) < net.e
            ]
        else:
            end = b
            options = list(net.step(k, a, end))
        path.append(("line", k, a, end))
        if k in net.band_axes and any(
            j in net.band_axes for typ, j, *_ in options if typ == "line"
        ):
            options = [r for r in options if r[0] == "end" or r[1] in net.band_axes]
        exits = [j for typ, j, y, x, cuts in options if typ == "end"]
        occupied = {p for _, _, _, _, cuts in options for c in cuts for p in c[0]}
        moves = {}
        for typ, j, y, x, cuts in options:
            if (
                j in occupied
                or typ != "line"
                or (j, x, y) in visited
                or (j == k and dist(a, y) < net.e)
            ):
                continue
            if axis(x, y) == i and (y[i] - x[i]) * (end[i] - a[i]) <= 0:
                continue
            sign = signed(j, x, y)
            if (
                j in net.arrow_extensions
                and sense * sign * net.arrow_extensions[j][1] < 0
            ):
                continue
            require(
                sign not in moves or moves[sign] == (x, y, cuts),
                "该笔含多个同向子段，需单独核对",
            )
            moves[sign] = (x, y, cuts)
        if not reverse and len(exits) == 1 and not moves:
            require(not decisions, "出口后仍有多余分支选择")
            return path + [("end", exits[0], end, end)], {}
        if len(moves) != 1:
            if not decisions:
                return path, moves
            which = decisions.pop(0)
            require(which in moves, f"分支可选 {sorted(moves)}")
        else:
            which = next(iter(moves))
        a, b, cuts = moves[which]
        k = abs(which)
        path.extend(
            ("gap", c[0], c[1], c[2]) if c[0] else ("bridge", c[3], c[1], c[2])
            for c in cuts
        )
    raise ValueError("本次追踪超过72段，请从中间的管笔分段检查")


def navigate(s, image, seen, trail, read_paths, collect=None):
    require(
        isinstance(trail, list)
        and trail
        and type(trail[0]) == int
        and abs(trail[0]) in seen,
        "先查阅起始管笔",
    )
    m = ink(s)
    net = network(m)
    path, moves = follow(net, trail)
    photos = {}
    stops = []
    section_info = []
    for typ, k, a, b in path:
        if typ == "line":
            seen.add(k)
            continue
        if typ == "end":
            photos[k] = dict(box=union(m.box[j] for j in net.frames.get(k, [k])))
            seen.add(k)
            continue
        if typ == "gap":
            seen.update(k)
            label = min(k)
            box = union(m.box[j] for j in k)
        else:
            label = k
            box = m.box[k]
        stops.append([label, typ])
        if typ == "gap":
            from journey import unequal_faces, meter_box
            from port_repair import accessory

            row = (typ, k, a, b)
            section_info.append(
                dict(
                    item=label,
                    pens=list(k),
                    unequal=unequal_faces(m, row),
                    box=meter_box(m, row),
                    pipeFitting=accessory(m, k),
                    layers=sorted({s.paths[j].get("layer") or "" for j in k}),
                )
            )
        x, y, c, d = box
        margin = max(c - x, d - y) * 0.3
        photos[label] = dict(box=[x - margin, y - margin, c + margin, d + margin])
    done = path[-1][0] == "end"
    if done:
        read_paths.add(tuple(trail))
    else:
        x, y = path[-1][-1]
        r = m.span * 0.034
        photos[0] = dict(box=[x - r, y - r, x + r, y + r])
    seen.update(abs(k) for k in moves)
    if collect is not None:
        collect.update(photos)
    return dict(
        trail=trail,
        sections=section_info,
        restored=[
            dict(net.recovered[j], at=a, to=b)
            for t, j, a, b in path
            if t == "line" and j in net.recovered
        ],
        lines=[k for t, k, a, b in path if t == "line"],
        stops=stops,
        exit=path[-1][1] if done else None,
        at=path[-1][-1],
        next={k: list(map(round, p[1])) for k, p in moves.items()},
        guide="next 为有符号的分支笔号及其终点。把选择追加到 trail 再 navigate，走到出口后用 journey 的 trail 和 types。0 号小图为断点。",
    ), montage(
        image, s, list(photos)[:24], symbols=photos
    ) if photos and collect is None else None


def frontier(m, at, seen):
    """列出断点周围可调查的原笔。接近不代表连通。"""
    x, y = at

    def distance(box):
        a, b, c, d = box
        return max(0, a - x, x - c, b - y, y - d)

    near = sorted(
        (distance(m.box[j]), j) for j in m.v if distance(m.box[j]) <= m.tol * 10
    )
    rows = []
    for _, j in near[:16]:
        seen.add(j)
        rows.append(
            dict(
                pen=j,
                box=[round(v, 1) for v in m.box[j]],
                layer=m.s.paths[j].get("layer"),
                straight=j in m.axes,
            )
        )
    return rows


def advance(s, image, seen, trails, read_paths):
    """同时观察多处管口。仅返回调用者选择后的下一处决策，不搜索终点。"""
    require(
        isinstance(trails, list) and 1 <= len(trails) <= 16, "每次检查一至十六条走法"
    )
    photos = {}
    rows = []
    for rank, trail in enumerate(trails, 1):
        local = {}
        try:
            row, _ = navigate(s, image, seen, trail, read_paths, local)
        except (ValueError, TypeError, KeyError, IndexError) as error:
            failure = dict(trail=trail, rejected=str(error))
            if (
                isinstance(trail, list)
                and 1 < len(trail) <= 64
                and all(type(j) == int for j in trail)
            ):
                # 查回最近能重现的走法，不把失败路径登记为可提交。
                for end in range(len(trail) - 1, max(0, len(trail) - 9), -1):
                    try:
                        cut = trail[:end]
                        if abs(cut[0]) not in seen:
                            break
                        path, moves = follow(network(ink(s)), cut)
                    except ValueError:
                        continue
                    at = path[-1][-1]
                    failure.update(
                        lastValid=dict(trail=cut, at=at, next=sorted(moves)),
                        frontier=frontier(ink(s), at, seen),
                        view=-rank,
                    )
                    x, y = at
                    radius = ink(s).span * 0.022
                    photos[-rank] = dict(
                        box=[x - radius, y - radius, x + radius, y + radius]
                    )
                    break
            rows.append(failure)
            continue
        row.pop("guide")
        if not row["next"] and not row["exit"]:
            row["frontier"] = frontier(ink(s), row["at"], seen)
            row["blocked"] = (
                "这里无可走的分支，回到 openPorts 或最近分支重新选择。不要编造笔号。"
            )
        if 0 in local:
            row["view"] = -rank
            photos[-rank] = local.pop(0)
        photos.update(local)
        rows.append(row)
    ordered = sorted(photos, key=lambda k: k >= 0)[:28]
    return dict(
        steps=rows,
        guide="view 负号图为分支，next 键为备选方向及管笔号，值为该笔终点。追加选定键再 advance，已有 exit 的保持原 trail 供 journey 试装。",
    ), montage(image, s, ordered, symbols=photos) if ordered else None


def alternatives_seen(history, steps):
    """回到已看过的最近分支，仅展示尚未试过的选择，不替模型走下一段。"""
    attempted = set()
    branches = {}
    arrived = {}
    for record in history:
        if record["tool"] not in ("advance", "navigate"):
            continue
        result = record["result"]
        for row in result.get("steps", [result]):
            trail = row.get("trail")
            if (
                not isinstance(trail, list)
                or not trail
                or not all(type(k) is int for k in trail)
            ):
                continue
            seq = tuple(trail)
            attempted.update(seq[:i] for i in range(1, len(seq) + 1))
            if row.get("next"):
                branches[seq] = [int(j) for j in row["next"]]
            if row.get("exit"):
                arrived[seq] = dict(trail=trail, exit=row["exit"], stops=row["stops"])
    for row in steps:
        trail = row.get("trail")
        if (
            not isinstance(trail, list)
            or not trail
            or not all(type(k) is int for k in trail)
        ):
            continue
        if row.get("next") or row.get("exit"):
            continue
        seq = tuple(trail)
        known = [v for k, v in arrived.items() if k[0] == seq[0]]
        if known:
            row["previousExits"] = known[:4]
        for i in range(len(seq) - 1, 0, -1):
            prefix = seq[:i]
            other = [
                [*prefix, k]
                for k in branches.get(prefix, [])
                if prefix + (k,) not in attempted and k != seq[i]
            ]
            if other:
                row["backtrack"] = other
                row["action"] = (
                    "当前走法已中断，不要再追加。按图在 backtrack 中选一条完整数组重新 advance。"
                )
                break


def mouths(s, graph, seen, items):
    """按实际管口或已读轮廓查外接管，既有工程对象也可反查。"""
    from sheet import number

    require(
        isinstance(items, list)
        and 1 <= len(items) <= 16
        and all(type(k) is int for k in items),
        "提供一至十六个对象或已查阅的原笔号",
    )
    m = ink(s)
    net = network(m)
    objects = {number(o["id"]): o for o in graph["objects"]}
    rows = {}
    for k in items:
        obj = objects.get(k)
        require(obj is not None or k in seen and k in m.v, "先查看起始原笔")
        ids = [number(p) for p in obj["paths"]] if obj else [k]
        b = obj["bbox"] if obj else m.box[k]
        ports = obj.get("ports", []) if obj else []
        candidates = starts(net, ids, b)
        for port in ports:
            for j, x, y in net.runs:
                if s.paths[j]["id"] != port.get("source") or j in ids:
                    continue
                for a, c in ((x, y), (y, x)):
                    if dist(port["point"], a) < net.e and not contains(b, *c, net.e):
                        candidates.append((signed(j, a, c), a, c))
        seen.update(abs(t) for t, _, _ in candidates)
        rows[k] = [
            dict(start=t, at=a, to=c, layer=s.paths[abs(t)].get("layer", ""))
            for t, a, c in dict.fromkeys(candidates)
        ]
    return dict(
        contacts=rows,
        guide="按原图判断进出方向，选择 start 调用 advance。接触不证明流向，反查不可直接作为正向输送。",
    )


def open_ports(s, graph, seen, failures):
    """列出正式图中还没有接管的手工主体。只提供实际接触的第一笔。"""
    m = ink(s)
    net = network(m)
    rows = {}
    from sheet import number

    for obj in graph["objects"]:
        if not obj.get("sketch") or (
            obj.get("ports") and not obj.get("independentOutlet")
        ):
            continue
        item = number(obj["id"])
        ids = [number(v) for v in obj["paths"]]
        ends = starts(net, ids, obj["bbox"])
        if obj.get("independentOutlet"):
            ends = [
                (j, a, b)
                for j, a, b in ends
                if any(
                    dist(p["point"], a) < net.e and p["source"] == s.paths[abs(j)]["id"]
                    for p in obj["ports"]
                )
            ]
        seen.update(abs(j) for j, _, _ in ends)
        rows[item] = dict(
            tag=obj["tag"],
            kind=obj["kind"],
            ports={
                j: dict(
                    to=list(map(round, b)),
                    recovered=net.recovered.get(abs(j)),
                    layer=s.paths[abs(j)].get("layer", ""),
                    at=list(map(round, a)),
                )
                for j, a, b in ends
            },
        )
        if item in failures:
            rows[item]["retry"] = failures[item]
        if len(rows) >= 16:
            break
    return rows
