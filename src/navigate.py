"""沿指定原笔走到下一处分支。选择序列可独立复算，不依赖出口搜索。"""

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


def starts(net, ids, box):
    return [
        (signed(k, a, b), a, b)
        for k, x, y in net.runs
        if k not in ids
        for a, b in [(x, y), (y, x)]
        if contains(box, *a, net.e)
        and not contains(box, *b, net.e)
        and any(hits(a, net.m.v.get(j, []), net.e) for j in ids)
    ]


def follow(net, trail):
    require(
        isinstance(trail, list)
        and 1 <= len(trail) <= 64
        and all(type(v) == int and v != 0 for v in trail),
        "trail 填有方向的原笔号",
    )
    start, *decisions = trail
    segments = [
        (a, b)
        for k, x, y in net.runs
        if k == abs(start)
        for a, b in [(x, y), (y, x)]
        if signed(k, a, b) == start
    ]
    require(len(segments) == 1, "起始笔应是方向唯一的直线")
    a, b = segments[0]
    k = abs(start)
    path = []
    visited = set()
    for _ in range(72):
        require((k, a, b) not in visited, "重复走回原管段，请更改分支")
        visited.add((k, a, b))
        arrow = net.arrow_extensions.get(k)
        require(not arrow or signed(k, a, b) * arrow[1] > 0, "行进方向与原图箭头相反")
        i = axis(a, b)
        # 先处理处于直管中间、端点确实落在直管上的支路。
        junctions = []
        for j, x, y in net.runs:
            if j == k or axis(x, y) == i:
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
            if j in net.arrow_extensions and sign * net.arrow_extensions[j][1] < 0:
                continue
            require(
                sign not in moves or moves[sign] == (x, y, cuts),
                "该笔含多个同向子段，需单独核对",
            )
            moves[sign] = (x, y, cuts)
        if len(exits) == 1 and not moves:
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


def navigate(s, image, seen, trail, read_paths):
    require(trail and type(trail[0]) == int and abs(trail[0]) in seen, "先查阅起始管笔")
    m = ink(s)
    net = network(m)
    path, moves = follow(net, trail)
    photos = {}
    stops = []
    for typ, k, a, b in path:
        if typ == "line":
            seen.add(k)
            continue
        if typ == "end":
            photos[k] = dict(box=m.box[k])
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
        photos[label] = dict(box=box)
    done = path[-1][0] == "end"
    if done:
        read_paths.add(tuple(trail))
    else:
        x, y = path[-1][-1]
        r = m.span * 0.034
        photos[0] = dict(box=[x - r, y - r, x + r, y + r])
    seen.update(abs(k) for k in moves)
    return dict(
        trail=trail,
        lines=[k for t, k, a, b in path if t == "line"],
        stops=stops,
        exit=path[-1][1] if done else None,
        at=path[-1][-1],
        next={k: list(map(round, p[1])) for k, p in moves.items()},
        guide="next 为有符号的分支笔号及其终点。把选择追加到 trail 再 navigate，走到出口后用 journey 的 trail 和 types。0 号小图为断点。",
    ), montage(image, s, list(photos)[:24], symbols=photos)
