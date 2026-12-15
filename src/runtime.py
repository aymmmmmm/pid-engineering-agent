"""共用的坐标、距离和矢量路径操作。"""

import math
import re

NUMBER = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?")


def ensure(value, message):
    if not value:
        raise ValueError(message)


def index(rows):
    values = {r["id"]: r for r in rows}
    ensure(len(values) == len(rows), "编号重复")
    return values


def center(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def dimensions(box):
    return box[2] - box[0], box[3] - box[1]


def union(boxes):
    boxes = list(boxes)
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def contains(b, x, y, margin=0.05):
    return b[0] - margin <= x <= b[2] + margin and b[1] - margin <= y <= b[3] + margin


def axis(a, b):
    return 0 if abs(a[1] - b[1]) < 0.04 else 1 if abs(a[0] - b[0]) < 0.04 else None


def distance_to_segment(point, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    den = dx * dx + dy * dy
    if not den:
        return math.dist(point, a)
    ratio = max(0, min(1, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / den))
    return math.dist(point, (a[0] + ratio * dx, a[1] + ratio * dy))


def point_on(p, a, b, tol=0.045):
    return distance_to_segment(p, a, b) <= tol


def vertices(row):
    commands = row.get("commands", "")
    if "C" in commands:
        return []
    parts = []
    for chunk in commands.split("M")[1:]:
        numbers = [float(x) for x in NUMBER.findall(chunk)]
        points = list(zip(numbers[::2], numbers[1::2]))
        if len(points) >= 2:
            if "Z" in chunk and points[-1] != points[0]:
                points.append(points[0])
            parts.append(points)
    return parts


def point(v, n):
    return (
        isinstance(v, list)
        and len(v) == n
        and all(
            type(x) in (float, int) and math.isfinite(x) and 0 <= x <= 1000 for x in v
        )
    )
