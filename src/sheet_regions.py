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
        # 多重图框和分区线也会形成网格。覆盖主图且有工艺管线时，不能整区排除。
        if (rect[2] - rect[0]) * (rect[3] - rect[1]) > 0.45 * s.box[2] * s.box[3]:
            from compound import trunk_layer

            if any(
                trunk_layer(p) and not p.get("dash") and excluded(p["bbox"], [rect])
                for p in s.paths.values()
            ):
                continue
        if not any(
            max(abs(a - b) for a, b in zip(rect, other)) < eps for other in boxes
        ):
            boxes.append(rect)
    yield from boxes


def excluded(box, regions):
    return any(
        contains(area, *box[:2]) and contains(area, *box[2:]) for area in regions
    )


def note_frame(s, box):
    """说明框左上有标题，框内有多行普通文字。"""
    x, y, u, b = box
    if min(u - x, b - y) < max(s.box) * 0.04:
        return False
    from runtime import center

    texts = [w for w in s.words.values() if contains(box, *center(w["bbox"]))]
    return len(texts) > 8 and any(
        w["text"].upper().rstrip(":") in ("NOTES", "LEGEND", "REMARKS")
        and w["bbox"][0] < x + 0.33 * (u - x)
        and w["bbox"][1] < y + 0.18 * (b - y)
        for w in texts
    )


def annotations(s, runs):
    """用尺寸文字和投影线、分图标题或仪表圆框核对独立直线。"""
    from runtime import center, dimensions
    import re

    straight = {}
    for i, r in enumerate(runs):
        if r["turns"] or r["branches"] or len(r["tips"]) != 2:
            continue
        a, b = sorted(r["tips"])
        vertical = abs(a[0] - b[0]) < abs(a[1] - b[1])
        if vertical:
            a, b = sorted(r["tips"], key=lambda p: p[1])
        straight[i] = (vertical, *a, *b)
    drop = {}
    words = list(s.words.values())
    for i, (vertical, x, y, u, b) in straight.items():
        for word in words:
            text = word["text"].upper()
            rect = word["bbox"]
            cx, cy = center(rect)
            w, h = dimensions(rect)
            if not w or not h:
                continue
            if (
                not vertical
                and text
                in {
                    "P&ID",
                    "DIAGRAM",
                    "MECHANICAL",
                    "STATION",
                    "SCHEMATIC",
                    "DETAIL",
                    "SECTION",
                    "PLAN",
                }
                and x <= cx <= u
                and -0.2 * h < y - rect[3] < 0.32 * h
            ):
                row = [
                    q
                    for q in words
                    if x <= center(q["bbox"])[0] <= u
                    and abs(center(q["bbox"])[1] - cy) < 0.3 * h
                ]
                if sum(dimensions(q["bbox"])[0] for q in row) > 0.21 * (u - x) or (
                    text == "P&ID" and abs(rect[0] - x) < h * 0.25
                ):
                    drop[i] = "标题下划线"
            if re.fullmatch(r"\d+(?:\.\d+)?['′](?:-?\d+[\"])?", text):
                if (
                    vertical
                    and abs(cx - x) < w * 0.8
                    and abs(cy - (y + b) / 2) < 0.12 * (b - y)
                    and b - y > 6 * h
                ):
                    drop[i] = "竖向尺寸"
                if (
                    not vertical
                    and abs(cx - (x + u) / 2) < 0.1 * (u - x)
                    and 0 < y - cy < 1.5 * h
                    and u - x > 6 * w
                ):
                    ends = [
                        [
                            j
                            for j, (v, a, c, d, e) in straight.items()
                            if v
                            and abs(a - end) < h
                            and min(abs(c - y), abs(e - y)) < h
                        ]
                        for end in (x, u)
                    ]
                    if all(len(side) == 1 for side in ends) and ends[0] != ends[1]:
                        drop[i] = "水平尺寸"
                        for side in ends:
                            drop[side[0]] = "尺寸界线"
            if (
                vertical
                and re.fullmatch(r"(?:LS|LA|PS|TS|FS)[HLMA]{1,3}", text)
                and abs(cx - x) < h * 0.2
                and 0 < y - cy < 1.75 * h
            ):
                if any(
                    "C" in p["commands"]
                    and contains(p["bbox"], cx, cy)
                    and abs(p["bbox"][3] - y) < 0.1 * h
                    and max(dimensions(p["bbox"])) < 3 * h
                    for p in s.paths.values()
                ):
                    drop[i] = "仪表引线"
    return drop
