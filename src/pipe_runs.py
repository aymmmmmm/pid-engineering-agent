"""无图层长线的局部连通分量。保留断点，不由线宽推断介质和方向。"""

from collections import defaultdict
from math import dist

from field_geometry import pt
from pipe_network import split, index_edges
from runtime import vertices, distance_to_segment, union
from sheet_regions import excluded


def segments(s, regions, mixed):
    span = max(s.box)
    eps = span / 12000
    for p in s.paths.values():
        if p.get("layer") or p["dash"] or p["fill"] != "none" or not p["strokeWidth"]:
            continue
        parts = vertices(p)
        if len(parts) > 1:
            if not mixed or len(parts) > 30:
                continue
            # 平行双线或同一直线上分离的短划不当作主管。
            if all(len(v) == 2 for v in parts) and (
                all(abs(a[0] - b[0]) < eps for a, b in parts)
                or all(abs(a[1] - b[1]) < eps for a, b in parts)
            ):
                continue
        for points in parts:
            v = list(map(pt, points))
            # 终点处紧贴主管的回折箭翼只贡献箭尖，不能作为新支路。
            if mixed and len(v) > 2:
                for reverse in (True, False):
                    if reverse:
                        v.reverse()
                    if len(v) > 2:
                        a, b, c = v[:3]
                        if (
                            0 < dist(a, b) < min(0.01 * span, dist(b, c) * 0.22)
                            and min(abs(a[0] - b[0]), abs(a[1] - b[1])) > eps
                            and sum((a[i] - b[i]) * (c[i] - b[i]) for i in [0, 1]) > 0
                        ):
                            v = v[1:]
                    if reverse:
                        v.reverse()
            if not 2 <= len(v) <= 6 or dist(v[0], v[-1]) < span * (
                0.003 if mixed else 0.006
            ):
                continue
            x, y, u, t = box = union([(*a, *a) for a in v])
            if (
                x < span * 0.025
                or y < span * 0.025
                or u > s.box[2] - span * 0.025
                or t > s.box[3] - span * 0.025
                or excluded(box, regions)
            ):
                continue
            if any(
                min(abs(a - c), abs(b - d)) > eps or dist((a, b), (c, d)) < eps
                for (a, b), (c, d) in zip(v, v[1:])
            ):
                continue
            if (
                mixed
                and len(v) >= 4
                and (
                    max(u - x, t - y) > 0.6 * span
                    or dist(v[0], v[-1]) < 0.3 * max(u - x, t - y)
                )
            ):
                continue
            yield p["id"], v, round(p["strokeWidth"], 3 if mixed else 2)


def groups(s, regions=(), mixed=False):
    span = max(s.box)
    eps = span / 12000
    widths = defaultdict(list)
    lookup = {}
    for pid, v, width in segments(s, regions, mixed):
        lookup[pid] = width
        widths[None if mixed else round(width, 2)].append((pid, v))
    for width, lines in widths.items():
        if len(lines) > 1800 and not getattr(s, "raw", {}).get("adaptive", {}).get(
            "fieldSurvey"
        ):
            continue
        edges = [dict(id=pid, a=a, b=b) for pid, v in lines for a, b in zip(v, v[1:])]
        try:
            edges = split(edges, eps)
        except ValueError:
            continue
        # 有重合的区段无法唯一归笔，排除重合段。
        buckets = defaultdict(list)
        for e in edges:
            buckets[tuple(sorted([e["a"], e["b"]]))].append(e)
        edges = [items[0] for items in buckets.values() if len(items) == 1]
        graph = index_edges(edges)
        seen = set()
        for start in graph:
            if start in seen:
                continue
            stack = [start]
            ids = set()
            nodes = []
            while stack:
                p = stack.pop()
                if p in seen:
                    continue
                seen.add(p)
                nodes.append(p)
                for i, sign in graph[p]:
                    ids.add(i)
                    stack.append(edges[i]["b" if sign == 1 else "a"])
            tips = [p for p in nodes if len(graph[p]) == 1]
            if len(tips) < 2:
                continue
            segments_used = [edges[i] for i in sorted(ids)]
            length = sum(dist(e["a"], e["b"]) for e in segments_used)
            if length < span * 0.035:
                continue
            branches = [p for p in nodes if len(graph[p]) > 2]
            turns = any(
                abs(e["a"][0] - e["b"][0]) < eps for e in segments_used
            ) and any(abs(e["a"][1] - e["b"][1]) < eps for e in segments_used)
            sizes = sorted({lookup[e["id"]] for e in segments_used})
            yield dict(
                width=width if width is not None else max(sizes),
                **(dict(widths=sizes) if mixed else {}),
                length=round(length, 2),
                tips=tips,
                branches=branches,
                turns=turns,
                segments=[dict(pen=e["id"], a=e["a"], b=e["b"]) for e in segments_used],
            )


def trace(s, regions=()):
    mixed = getattr(s, "raw", {}).get("adaptive", {}).get("parts", False)
    runs = list(groups(s, regions, mixed))
    # 取具有多条独立长折线或真实三通的线宽，单根直线不足以确定主管。
    supported = {r["width"] for r in runs if r["branches"] and r["turns"]}
    for width in {r["width"] for r in runs}:
        if sum(r["turns"] and r["width"] == width for r in runs) >= 2:
            supported.add(width)

    # 同长度且两端都很接近的平行直边可能是壁厚或双线轴。
    def parallel(r):
        if len(r["segments"]) != 1:
            return False
        a, b = sorted(r["tips"])
        return any(
            other is not r
            and len(other["segments"]) == 1
            and other["width"] == r["width"]
            and max(dist(a, min(other["tips"])), dist(b, max(other["tips"])))
            < 0.06 * r["length"]
            for other in runs
        )

    def long_enough(r):
        # 同一原笔的直段在三通处分割后仍按原来的连续长度计算。
        limit = max(s.box) * (0.022 if mixed else 0.036)
        length = 0
        previous = None
        for e in r["segments"]:
            a, b = e["a"], e["b"]
            axis = abs(a[0] - b[0]) < abs(a[1] - b[1])
            if not mixed or previous != (e["pen"], a, axis):
                length = 0
            length += dist(a, b)
            if length >= limit:
                return True
            previous = (e["pen"], b, axis)
        return False

    candidates = [
        r
        for r in runs
        if (r["width"] in supported or any(w in supported for w in r.get("widths", [])))
        and not parallel(r)
        and long_enough(r)
    ]

    if getattr(s, "raw", {}).get("adaptive", {}).get("ownership"):
        from sheet_regions import annotations

        excluded = annotations(s, candidates)
        s.rejected_runs = [
            dict(reason=why, segments=candidates[i]["segments"])
            for i, why in excluded.items()
        ]
        return [r for i, r in enumerate(candidates) if i not in excluded]
    return candidates


def records(s, g):
    runs = getattr(s, "recognition", {}).get("pipeRuns", [])
    owned = {k for o in g["objects"] for k in o["paths"]}
    owned.update(k for e in g["links"] for k in e["paths"])
    return [r for r in runs if all(e["pen"] not in owned for e in r["segments"])]


def locate(edges, point, tolerance):
    nodes = {p for e in edges for p in (e["a"], e["b"]) if dist(p, point) <= tolerance}
    if nodes:
        ordered = sorted(nodes, key=lambda p: dist(p, point))
        if (
            len(ordered) > 1
            and dist(ordered[1], point) - dist(ordered[0], point) < 0.1 * tolerance
        ):
            return
        return ordered[0]
    hits = []
    for i, e in enumerate(edges):
        a, b = e["a"], e["b"]
        if distance_to_segment(point, a, b) > tolerance:
            continue
        axis = int(abs(a[1] - b[1]) > abs(a[0] - b[0]))
        fraction = (point[axis] - a[axis]) / (b[axis] - a[axis])
        if 0 < fraction < 1:
            hits.append(
                (i, tuple(round(a[j] + fraction * (b[j] - a[j]), 5) for j in (0, 1)))
            )
    if len(hits) == 1:
        i, p = hits[0]
        e = edges[i]
        edges[i] = dict(e, b=p)
        edges.append(dict(e, a=p))
        return p


def follow(runs, start, end, tolerance):
    """从原笔上的两点查唯一通路。拒绝需要穿越有歧义环路的查询。"""
    matches = []
    for run in runs:
        edges = [dict(e, a=tuple(e["a"]), b=tuple(e["b"])) for e in run["segments"]]
        root = locate(edges, start, tolerance)
        target = locate(edges, end, tolerance)
        if root is None or target is None or root == target:
            continue
        graph = defaultdict(list)
        for i, e in enumerate(edges):
            graph[e["a"]].append((e["b"], i))
            graph[e["b"]].append((e["a"], i))
        parents = {root: None}
        stack = [root]
        while stack:
            at = stack.pop()
            for nxt, i in graph[at]:
                if nxt not in parents:
                    parents[nxt] = (at, i)
                    stack.append(nxt)
        if target not in parents:
            continue
        cur = target
        points = [cur]
        pens = []
        walk = set()
        while cur != root:
            cur, i = parents[cur]
            points.append(cur)
            pens.append(edges[i]["pen"])
            walk.add(i)
        # 移去主路径后，任一剩余分支都不能接回主路径的另一个点。
        if len(edges) >= len(graph):
            owner = {p: p for p in points}
            stack = points.copy()
            while stack:
                at = stack.pop()
                for nxt, i in graph[at]:
                    if i in walk:
                        continue
                    if nxt in owner and owner[nxt] != owner[at]:
                        raise ValueError("两个核验点之间有多条路径")
                    if nxt not in owner:
                        owner[nxt] = owner[at]
                        stack.append(nxt)
        matches.append(dict(points=points[::-1], pens=pens[::-1], directed=False))
    if len(matches) != 1:
        raise ValueError("未找到唯一连续管段")
    return matches[0]
