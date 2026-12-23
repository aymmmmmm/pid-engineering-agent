"""按 PDF 原笔的绘制命令分段。派生段只供显式选择，不参加整页自动聚类。"""

import re
from math import dist
from functools import lru_cache
from commit_raw import require
from sheet import number
from part_graph import boundary

BASE = 1_000_000_000
STRIDE = 100_000


def parent(k):
    return (k - BASE) // STRIDE if k >= BASE else k


@lru_cache(maxsize=256)
def commands(data):
    """保留每条直线或三次贝塞尔曲线的起点和原始控制点。"""
    parts = []
    current = first = None
    for op, tail in re.findall(r"([MLCZ])([^MLCZ]*)", data):
        points = list(map(float, tail.split()))
        if op == "M":
            first = current = tuple(points)
            continue
        if current is None:
            continue
        if op == "Z":
            op = "L"
            points = list(first)
        end = tuple(points[-2:])
        if op == "C" or dist(current, end) > 1e-6:
            parts.append((current, op, tuple(points)))
        current = end
    return tuple(parts)


def segment(p, index):
    parts = commands(p["commands"])
    if p["fill"] != "none" or not 1 <= index <= len(parts) < STRIDE:
        raise KeyError(index)
    start, op, coords = parts[index - 1]
    key = BASE + number(p["id"]) * STRIDE + index
    d = f"M{start[0]} {start[1]} {op}" + " ".join(map(str, coords))
    coords = start + coords
    xs, ys = coords[::2], coords[1::2]
    return dict(
        id=f"geo-{key}",
        kind="path",
        layer=p.get("layer", ""),
        shape="曲线" if op == "C" else "单段直线",
        commands=d,
        strokeWidth=p.get("strokeWidth"),
        dash=p.get("dash", []),
        fill="none",
        stroke=p.get("stroke"),
        bbox=[min(xs), min(ys), max(xs), max(ys)],
        parent=p["id"],
        command=index,
    )


class PartLookup(dict):
    """保持原笔表的遍历顺序，按需从原命令复算子段。"""

    def __init__(self, items, paths=None, field=None):
        super().__init__(items)
        self.paths = paths
        self.field = field
        self.supplement = {}

    def __missing__(self, k):
        if k in self.supplement:
            return self.supplement[k]
        if type(k) != int or k < BASE:
            raise KeyError(k)
        if self.paths is None:
            if not dict.__contains__(self, parent(k)):
                raise KeyError(k)
            return segment(self[parent(k)], (k - BASE) % STRIDE)
        row = self.paths[k]
        if self.field == "bbox":
            return row["bbox"]
        points = boundary(row)
        if not points:
            raise KeyError(k)
        return points

    def get(self, k, default=None):
        try:
            return self[k]
        except KeyError:
            return default

    def __contains__(self, k):
        return (
            dict.__contains__(self, k)
            or type(k) == int
            and k >= BASE
            and self.get(k) is not None
        )


def divide(s, k, seen, offset):
    require(
        type(k) == int and k in seen and k < BASE and k in s.paths, "先查看原笔整数编号"
    )
    p = s.paths[k]
    require(p["fill"] == "none", "填充面的封闭边界不能按线段拆分")
    parts = commands(p["commands"])
    require(
        type(offset) == int and 0 <= offset < len(parts) < STRIDE,
        "offset 为从零开始的分段偏移",
    )
    rows = {}
    for j in range(offset + 1, min(offset + 24, len(parts)) + 1):
        part = segment(p, j)
        key = number(part["id"])
        seen.add(key)
        rows[key] = part["commands"]
    return dict(
        parent=k,
        total=len(parts),
        segments=rows,
        guide="按段号组合 pens，item 取其中一段。不能同时占用母笔。",
    )


def check_parts(s, objects):
    owned = set()
    parents = set()
    whole = set()
    for o in objects:
        for key in o.get("paths", []):
            k = number(key)
            if k >= BASE:
                require(k in s.paths and k not in owned, "子段无效或重复归属")
                owned.add(k)
                parents.add(parent(k))
            else:
                whole.add(k)
    require(not whole & parents, "母笔和分段不能同时归属")
