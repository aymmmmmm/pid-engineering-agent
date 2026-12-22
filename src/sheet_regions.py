"""从原笔重复行、列和外边线识别表格范围。仅排除完全位于范围内的线。"""

from collections import defaultdict
from runtime import contains, vertices


def tables(s):
    span = max(s.box)
    eps = span / 3000
    rows = defaultdict(list)
    columns = []
    frames = []
    produced = []
    for p in s.paths.values():
        if p["dash"] or p["fill"] != "none":
            continue
        for v in vertices(p):
            if len(v) == 5 and v[0] == v[-1]:
                xs, ys = zip(*v)
                if max(xs) - min(xs) > span * 0.4 and max(ys) - min(ys) > span * 0.25:
                    frames.append((max(xs), max(ys)))
            for (a, b), (c, d) in zip(v, v[1:]):
                if abs(a - c) < eps and abs(b - d) > 0.025 * span:
                    columns.append((a, min(b, d), max(b, d)))
                if abs(b - d) < eps and 0.038 * span < abs(a - c) < 0.85 * span:
                    x, r = sorted([a, c])
                    rows[round(x / eps), round(r / eps)].append((x, b, r))
    for lines in rows.values():
        x, _, r = lines[0]
        ys = sorted({round(y, 2) for _, y, _ in lines})
        # 图框右下角的标题栏常借用外框的两边，只另绘上边和左边。
        if len(ys) >= 2:
            for a, z in frames:
                if abs(a - r) > eps:
                    continue
                for u, t, b in columns:
                    if abs(u - x) > eps or abs(b - z) > eps or b - t > span * 0.2:
                        continue
                    if sum(t - eps <= y <= b + eps for y in ys) < 2:
                        continue
                    if any(
                        x + eps < v < r - eps
                        and abs(t - y) <= eps
                        and abs(b - end) <= eps
                        for v, y, end in columns
                    ):
                        produced.append([x - eps, t - eps, r + eps, b + eps])
        if len(ys) < 4:
            continue
        # 以同一对纵向边线切开一页内上下排列的独立表格。
        spans = set()
        for u, t, b in columns:
            if min(abs(u - x), abs(u - r)) > eps or (t, b) in spans:
                continue
            edges = [
                v
                for v, y, z in columns
                if x - eps <= v <= r + eps and abs(t - y) <= eps and abs(b - z) <= eps
            ]
            if len(edges) < 3 and max(edges) - min(edges) < r - x - eps:
                continue
            spans.add((t, b))
            dividers = [y for y in ys if t - eps <= y <= b + eps]
            if len(dividers) < 4:
                continue
            if not any(
                x + eps < v < r - eps and min(b, z) - max(t, y) > 0.45 * (b - t)
                for v, y, z in columns
            ):
                continue
            adjacent = [
                v for v in ys if b < v <= b + min(0.25 * (r - x), 0.04 * (b - t))
            ]
            produced.append([x - eps, t - eps, r + eps, max([b, *adjacent]) + eps])
    boxes = []
    for rect in produced:
        if not any(
            max(abs(a - b) for a, b in zip(rect, other)) < eps for other in boxes
        ):
            boxes.append(rect)
    yield from boxes


def excluded(box, regions):
    return any(
        contains(area, *box[:2]) and contains(area, *box[2:]) for area in regions
    )
