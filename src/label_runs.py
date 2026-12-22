"""从同一行的填充笔画定位短标签，保留局部 OCR 的各次原读数。"""

from runtime import center, dimensions, union


def glyph_regions(raw):
    scale = max(raw["width"], raw["height"]) / 1200
    boxes = {
        tuple(p["bbox"])
        for p in raw["paths"]
        if p["fill"] != "none"
        and 0.6 * scale < dimensions(p["bbox"])[0] < 10 * scale
        and 2.4 * scale < dimensions(p["bbox"])[1] < 10 * scale
    }
    rows = []
    for b in sorted(boxes, key=lambda b: (center(b)[1], b[0])):
        if not rows or center(b)[1] - center(rows[-1][0])[1] > scale:
            rows.append([])
        rows[-1].append(b)
    for i, row in enumerate(rows):
        groups = []
        for b in sorted(row):
            if not groups or b[0] - groups[-1][-1][2] > 1.35 * dimensions(b)[1]:
                groups.append([])
            groups[-1].append(b)
        for j, group in enumerate(groups):
            if 3 <= len(group) <= 24:
                x, y, u, v = union(group)
                if 1.6 * (v - y) < u - x < 10 * (v - y):
                    pad = 0.25 * (v - y)
                    yield (
                        f"run-{i}-{j}",
                        "run",
                        [x - pad, y - pad, u + 3.6 * pad, v + pad],
                    )


def split_circles(raw):
    """两段圆弧须满足同心、等半径，且开口留在文字行两侧。"""
    from field_geometry import segment
    from math import dist

    scale = max(raw["width"], raw["height"]) / 1200
    arcs = []
    for p in raw["paths"]:
        w, h = dimensions(p["bbox"])
        if not (
            9 * scale < w < 45 * scale
            and 0 < h < 0.85 * w
            and p["fill"] == "none"
            and not p["dash"]
        ):
            continue
        vs = segment(p)
        if (
            len(vs) >= 10
            and abs(vs[0][1] - vs[-1][1]) < scale * 0.3
            and abs(vs[0][0] - vs[-1][0]) > 0.8 * w
        ):
            arcs.append((p, vs))
    for top, vs in arcs:
        a, t, b, y = top["bbox"]
        width = b - a
        if abs(vs[0][1] - y) > 0.02 * width:
            continue
        c = ((a + b) / 2, t + width / 2)
        if max(abs(dist(c, p) - width / 2) for p in vs) > 0.025 * width:
            continue
        candidates = []
        for bottom, points in arcs:
            x, z, u, v = bottom["bbox"]
            if not (
                0 < z - y < 0.4 * width
                and abs(v - t - width) < 0.02 * width
                and abs((x + u) / 2 - c[0]) < 0.02 * width
                and abs(points[0][1] - z) < 0.02 * width
            ):
                continue
            if max(abs(dist(c, p) - width / 2) for p in points) < 0.025 * width:
                candidates.append(bottom)
        if len(candidates) == 1:
            yield top, candidates[0]


def arc_regions(raw):
    for top, bottom in split_circles(raw):
        a, t, b, y = top["bbox"]
        w = b - a
        z = bottom["bbox"][1]
        yield (
            top["id"],
            "code",
            [a + 0.23 * w, t + 0.19 * w, b - 0.23 * w, t + 0.475 * w],
        )
        yield (
            bottom["id"],
            "number",
            [a + 0.09 * w, y - 0.03 * w, b - 0.09 * w, z + 0.03 * w],
        )
