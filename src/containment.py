"""事后核验设备内部图示。先核验原提案，再以相同规则独立扫描，不改变模型原答。"""

from itertools import combinations
from math import dist

from runtime import index
from sheet import near_box, number, points


def inside(p, b):
    return all(b[0] < x < b[2] and b[1] < y < b[3] for x, y in points(p))


def internal(s, a):
    if a.get("kind") not in ("part", "symbol") or a.get("words") or a.get("lines"):
        return False
    owner = index(s.base["objects"]).get(s.owners.get(a.get("peer")))
    if not owner or owner["kind"] != "tank" or len(a.get("body", [])) != 4:
        return False
    pens = [s.paths.get(i) for i in a["body"]]
    if any(not p or not inside(p, owner["bbox"]) for p in pens):
        return False
    bars = [
        p["bbox"]
        for p in pens
        if len(points(p)) == 2 and p["bbox"][3] - p["bbox"][1] < 0.1
    ]
    triangles = [
        points(p)
        for p in pens
        if len(points(p)) == 4 and dist(points(p)[0], points(p)[-1]) < 0.1
    ]
    if len(bars) != 3 or len(triangles) != 1:
        return False
    a, b, c = sorted(bars, key=lambda t: t[1])
    tip = max(triangles[0], key=lambda t: t[1])
    return (
        a[0] < b[0] < c[0] < c[2] < b[2] < a[2]
        and a[0] < tip[0] < a[2]
        and abs(tip[1] - a[1]) < 0.25
        and 0 < b[1] - a[1] < 8
        and 0 < c[1] - b[1] < 8
    )


def search(s):
    for o in s.base["objects"]:
        if o["kind"] != "tank" or len(o["paths"]) != 1:
            continue
        free = [(i, p) for i, p in s.unindexed() if inside(p, o["bbox"])]
        for k, p in free:
            if len(points(p)) != 4 or dist(points(p)[0], points(p)[-1]) > 0.1:
                continue
            tip = max(points(p), key=lambda v: v[1])
            bars = [
                i
                for i, t in free
                if len(points(t)) == 2
                and t["bbox"][3] - t["bbox"][1] < 0.1
                and near_box(tip, t["bbox"]) < 17
            ]
            for group in combinations(bars, 3):
                a = dict(
                    kind="symbol",
                    body=[k, *group],
                    peer=number(o["paths"][0]),
                    words=[],
                    lines=[],
                    why="同一设备内的闭合三角和三条逐层缩短的水平线",
                )
                if internal(s, a):
                    yield "包含扫描", a
