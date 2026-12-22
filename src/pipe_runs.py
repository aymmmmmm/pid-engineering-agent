"""无图层长线的局部连通分量。保留断点，不由线宽推断介质和方向。"""

from collections import defaultdict
from math import dist

from field_geometry import pt
from pipe_network import split, index_edges
from runtime import vertices


def groups(s):
    span = max(s.box)
    eps = span / 12000
    widths = defaultdict(list)
    for p in s.paths.values():
        if p.get("layer") or p["dash"] or p["fill"] != "none" or not p["strokeWidth"]:
            continue
        parts = vertices(p)
        # 一笔内的多条分离短划、双线轴以及闭合框不能当成连续管。
        if len(parts) != 1:
            continue
        v = list(map(pt, parts[0]))
        if not 2 <= len(v) <= 6 or dist(v[0], v[-1]) < span * 0.006:
            continue
        x, y, u, t = p["bbox"]
        if (
            x < span * 0.025
            or y < span * 0.025
            or u > s.box[2] - span * 0.025
            or t > s.box[3] - span * 0.025
        ):
            continue
        if any(
            min(abs(a - c), abs(b - d)) > eps or dist((a, b), (c, d)) < eps
            for (a, b), (c, d) in zip(v, v[1:])
        ):
            continue
        widths[round(p["strokeWidth"], 2)].append((p["id"], v))
    for width, lines in widths.items():
        if len(lines) > 1500:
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
            segments = [edges[i] for i in sorted(ids)]
            length = sum(dist(e["a"], e["b"]) for e in segments)
            if length < span * 0.035:
                continue
            branches = [p for p in nodes if len(graph[p]) > 2]
            turns = any(abs(e["a"][0] - e["b"][0]) < eps for e in segments) and any(
                abs(e["a"][1] - e["b"][1]) < eps for e in segments
            )
            yield dict(
                width=width,
                length=round(length, 2),
                tips=tips,
                branches=branches,
                turns=turns,
                segments=[dict(pen=e["id"], a=e["a"], b=e["b"]) for e in segments],
            )


def trace(s):
    runs = list(groups(s))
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

    return [
        r
        for r in runs
        if r["width"] in supported
        and not parallel(r)
        and any(dist(e["a"], e["b"]) >= max(s.box) * 0.036 for e in r["segments"])
    ]


def records(s, g):
    runs = getattr(s, "recognition", {}).get("pipeRuns", [])
    owned = {k for o in g["objects"] for k in o["paths"]}
    owned.update(k for e in g["links"] for k in e["paths"])
    return [r for r in runs if all(e["pen"] not in owned for e in r["segments"])]


def follow(runs, start, end, tolerance):
    """给定两个原图节点，返回同一无向分量内的唯一通路。闭环待核。"""
    paths = []
    for run in runs:
        graph = defaultdict(list)
        for e in run["segments"]:
            a, b = tuple(e["a"]), tuple(e["b"])
            graph[a].append((b, e["pen"]))
            graph[b].append((a, e["pen"]))
        sources = [a for a in graph if dist(a, start) <= tolerance]
        targets = [a for a in graph if dist(a, end) <= tolerance]
        if not sources or not targets:
            continue
        if (
            len(sources) != 1
            or len(targets) != 1
            or len(graph) != 1 + len(run["segments"])
        ):
            raise ValueError("存在闭环或多个匹配节点")
        root = sources[0]
        parents = {root: None}
        stack = [root]
        while stack:
            at = stack.pop()
            for nxt, pen in graph[at]:
                if nxt not in parents:
                    parents[nxt] = (at, pen)
                    stack.append(nxt)
        cur = targets[0]
        if cur == root or cur not in parents:
            continue
        points = [cur]
        pens = []
        while cur != root:
            cur, pen = parents[cur]
            points.append(cur)
            pens.append(pen)
        paths.append(dict(points=points[::-1], pens=pens[::-1], directed=False))
    if len(paths) != 1:
        raise ValueError("未找到唯一连续管段")
    return paths[0]
