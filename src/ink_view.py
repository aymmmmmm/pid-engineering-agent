"""按指定范围展示原笔、相贴的短笔和长直笔，不依赖工程对象库或管网。"""

from compound import equipment_layer
from io import BytesIO
from math import dist
import re
from PIL import Image, ImageDraw, ImageFont
from commit_raw import require
from field_survey import SIGNAL
from part_graph import boundary, hits
from runtime import center, dimensions, union, contains, vertices
from sheet_regions import excluded


def diagonal(v, tol):
    return any(min(abs(a[i] - b[i]) for i in (0, 1)) > tol for a, b in zip(v, v[1:]))


def band(p):
    """填充管带须由矩形或成对三角片实铺。"""
    x, y, u, t = p["bbox"]
    rings = vertices(p)
    if not rings:
        return False
    area = sum(
        abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(v, v[1:] + v[:1]))) / 2
        for v in rings
    )
    return 0.55 * (u - x) * (t - y) <= area <= 1.15 * (u - x) * (t - y)


def paired_bands(paths):
    """两片须同色同层、共用长对角线，端面可沿斜切的弯头拼合。"""
    from collections import defaultdict

    halves = defaultdict(list)
    for k, p in paths.items():
        if p.get("fill", "none") == "none" or p.get("dash"):
            continue
        w, h = dimensions(p["bbox"])
        if min(w, h) <= 0 or min(w, h) > max(w, h) * 0.17:
            continue
        rings = vertices(p)
        if len(rings) != 1:
            continue
        pts = set(rings[0])
        if len(pts) != 3:
            continue
        i = int(w < h)
        for u in pts:
            for v in pts:
                if v[i] - u[i] < 0.7 * max(w, h) or abs(v[1 - i] - u[1 - i]) != min(
                    w, h
                ):
                    continue
                z = next(iter(pts - {u, v}))
                halves[(i, u, v, p["fill"], p.get("layer"))].append((k, z))
    used = set()
    for (i, u, v, _, _), rows in halves.items():
        width = abs(u[1 - i] - v[1 - i])
        for k, a in rows:
            if k in used or a[1 - i] != v[1 - i] or abs(a[i] - u[i]) > width * 1.05:
                continue
            for j, b in rows:
                if j in used or b[1 - i] != u[1 - i] or abs(b[i] - v[i]) > width * 1.05:
                    continue
                used.update((j, k))
                yield (
                    min(k, j),
                    max(k, j),
                    (
                        i,
                        (u[1 - i] + v[1 - i]) / 2,
                        (u[i] + a[i]) / 2,
                        (v[i] + b[i]) / 2,
                    ),
                )
                break


def within(a, b, e):
    return (
        a[0] <= b[2] + e and b[0] <= a[2] + e and a[1] <= b[3] + e and b[1] <= a[3] + e
    )


def side_labels(rows):
    # 旋转 OCR 将竖排的设备名称拆成多段。只连接同列且依次紧邻的词。
    for i, q in enumerate(rows):
        if not re.fullmatch(r"[A-Z]+", q["text"]):
            continue
        parts = [q]
        for r in rows[i + 1 : i + 5]:
            prev = parts[-1]["bbox"]
            b = r["bbox"]
            width = dimensions(b)[0]
            if (
                abs(center(prev)[0] - center(b)[0])
                > max(width, dimensions(prev)[0]) * 0.5
                or not -1 <= prev[1] - b[3] <= width * 1.25
            ):
                break
            parts.append(r)
            if re.fullmatch(r"#?\d+", r["text"]) and "PUMP" in [
                p["text"] for p in parts
            ]:
                title = "".join(p["text"] for p in parts[:-2])
                yield dict(
                    text=(title + " PUMP " + r["text"]).strip(),
                    bbox=union(p["bbox"] for p in parts),
                    source="side OCR",
                )
                break


class Ink:
    def __init__(self, s):
        self.s = s
        self.span = max(s.box)
        self.tol = self.span / 1700
        self.box = {k: p["bbox"] for k, p in s.paths.items()}
        self.v = {}
        self.axes = {}
        self.groups = {}
        self.texts = (
            list(s.words.values())
            + s.raw["adaptive"].get("words", [])
            + list(side_labels(s.raw["adaptive"].get("sideText", [])))
        )
        pairs = list(paired_bands(s.paths))
        self.bands = {i: j for i, j, _ in pairs}
        self.axes.update({i: ax for i, j, ax in pairs})
        self.scan()
        self.cluster()
        self.close_pairs()
        from port_repair import split_housings

        split_housings(self)
        from pen_parts import PartLookup

        self.box = PartLookup(self.box, s.paths, "bbox")
        self.v = PartLookup(self.v, s.paths, "points")

    def close_pairs(self):
        """不同图层的孤立曲线和折线只有两端都吻合才可配对。"""
        from collections import defaultdict

        eps = self.tol * 0.35
        singles = {
            k: v
            for k, v in self.v.items()
            if len(v) >= 3
            and self.groups.get(k) == [k]
            and dist(v[0], v[-1]) > self.tol
        }
        ends = defaultdict(list)

        def cell(pt):
            return tuple(int(a // eps) for a in pt)

        for k, v in singles.items():
            for point in (v[0], v[-1]):
                ends[cell(point)].append(k)
        pairs = defaultdict(set)
        for k, v in singles.items():
            if "C" not in self.s.paths[k]["commands"]:
                continue
            x, y = cell(v[0])
            for i in range(x - 1, x + 2):
                for j in range(y - 1, y + 2):
                    for other in ends.get((i, j), ()):
                        if "C" in self.s.paths[other]["commands"]:
                            continue
                        u = singles[other]
                        if any(
                            dist(v[0], a) < eps and dist(v[-1], b) < eps
                            for a, b in [(u[0], u[-1]), (u[-1], u[0])]
                        ):
                            pairs[k].add(other)
                            pairs[other].add(k)
        for k, neighbors in pairs.items():
            if len(neighbors) == 1 and "C" in self.s.paths[k]["commands"]:
                other = next(iter(neighbors))
                if len(pairs[other]) == 1:
                    self.groups[k] = self.groups[other] = [k, other]

    def scan(self):
        paired = set(self.bands) | set(self.bands.values())
        for k, p in self.s.paths.items():
            if k in paired:
                if SIGNAL.search(p.get("layer") or "") or excluded(
                    p["bbox"], self.s.excluded_regions
                ):
                    self.axes.pop(k, None)
                continue
            if p["dash"] or excluded(p["bbox"], self.s.excluded_regions):
                continue
            w, h = dimensions(p["bbox"])
            size = max(w, h)
            if size < self.tol * 0.85 and not (
                equipment_layer(p) and size > self.tol * 0.08
            ):
                continue
            lyr = p.get("layer") or ""
            if SIGNAL.search(lyr) and not (
                w > 1.45 * h and h > self.span * 0.006 and len(p["commands"]) < 230
            ):
                continue
            filled = p["fill"] != "none"
            v = boundary(p) if not filled else []
            if len(v) >= 2:
                self.v[k] = v
            if (
                size > self.tol * 2
                and min(w, h) < max(self.tol, size * 0.009)
                and len(v) == 2
                or filled
                and size > self.tol * 4
                and min(w, h) < size * 0.08
                and band(p)
            ):
                if SIGNAL.search(lyr):
                    continue
                i = int(w < h)
                self.axes[k] = (
                    i,
                    center(p["bbox"])[1 - i],
                    p["bbox"][i],
                    p["bbox"][i + 2],
                )

    def cluster(self):
        # 将局部相贴的短笔与弧线放在一组，长笔和独立直轴保留原编号。
        span = self.span
        eps = self.tol * 0.43
        keys = [k for k in self.v if max(dimensions(self.box[k])) < span * 0.062]
        seeds = [
            k
            for k in keys
            if len(self.v[k]) > 2 and max(dimensions(self.box[k])) >= span * 0.0028
        ]
        for k in seeds:
            if k in self.groups:
                continue
            p = self.s.paths[k]
            layer = p.get("layer") or ""
            size = max(dimensions(self.box[k]))
            near = [
                j
                for j in keys
                if (self.s.paths[j].get("layer") or "") == layer
                and within(self.box[j], self.box[k], size * 1.5)
                and max(dimensions(self.box[j])) <= max(size * 5, span * 0.025)
            ]
            group = {k}
            for _ in range(7):
                before = len(group)
                for j in near:
                    if j in group:
                        continue
                    # 直笔只在轮廓端点或弧端相接时并入，避免沿外管扩张。
                    if j in self.axes and any(
                        j != q
                        and q in self.axes
                        and self.axes[j][0] == self.axes[q][0]
                        and abs(self.axes[j][1] - self.axes[q][1]) < eps
                        and abs(self.axes[j][3] - self.axes[q][2]) < eps
                        for q in group
                    ):
                        continue
                    if any(self.attached(j, i, eps) for i in group):
                        group.update(self.groups.get(j, [j]))
                if len(group) == before:
                    break
            if len(group) > 45:
                continue
            # 闭合泵壳内单独绘制的短弧保留，外部相切的电机不属于内弧。
            if len(group) >= 2 and any(len(self.v[h]) >= 11 for h in group):
                for j in near:
                    if (
                        j not in group
                        and len(self.v[j]) >= 6
                        and dist(self.v[j][0], self.v[j][-1]) > eps
                        and any(
                            contains(self.box[h], *self.box[j][:2], -eps)
                            and contains(self.box[h], *self.box[j][2:], -eps)
                            for h in group
                            if len(self.v[h]) >= 11
                        )
                    ):
                        group.add(j)
            ids = sorted(group)
            for j in ids:
                self.groups[j] = ids

    def attached(self, j, i, eps):
        if not within(self.box[j], self.box[i], eps):
            return False
        u, v = self.v[j], self.v[i]
        # 与外壳仅相切的独立闭圆通常是电机或仪表，单独保留。
        for k, h in ((j, i), (i, j)):
            outline = self.v[k]
            if len(outline) >= 11 and dist(outline[0], outline[-1]) < eps:
                x, y, w, t = self.box[k]
                a, b, c, d = self.box[h]
                if (
                    min(w - a, c - x, t - b, d - y) <= eps
                    and max(c - a, d - b) > eps * 3
                ):
                    return False
        if any(dist(p, q) < eps for p in (u[0], u[-1]) for q in (v[0], v[-1])):
            return True
        if len(u) > 2 and len(v) > 2:
            return any(hits(p, v, eps) for p in (u[0], u[-1])) or any(
                hits(p, u, eps) for p in (v[0], v[-1])
            )
        if (
            len(u) == 2
            and len(v) == 2
            and diagonal(u, eps)
            and any(hits(pt, v, eps) for pt in u)
        ):
            return True
        if (
            len(v) == 2
            and len(u) == 2
            and diagonal(v, eps)
            and any(hits(pt, u, eps) for pt in v)
        ):
            return True
        if j in self.axes and i not in self.axes:
            return False
        if len(u) > 2 and len(v) == 2:
            return all(hits(pt, v, eps) for pt in (u[0], u[-1]))
        return False

    def shapes(self):
        for k, ids in self.groups.items():
            if k != ids[0]:
                continue
            box = union(self.box[j] for j in ids)
            w, h = dimensions(box)
            if min(w, h) < self.tol or max(w, h) < self.span * 0.004:
                continue
            yield k, ids, box


def ink(s):
    if not hasattr(s, "ink_reader"):
        s.ink_reader = Ink(s)
    return s.ink_reader


def show(s, image, rect, seen):
    m = ink(s)
    x, y, u, v = rect
    require(0 <= x < u <= 100 and 0 <= y < v <= 100, "rect 用百分数 [左,上,右,下]")
    box = [a * s.box[2 + i % 2] / 100 for i, a in enumerate(rect)]
    area = union([box])
    scale = min(1600 / (area[2] - area[0]), 1050 / (area[3] - area[1]))
    view = image.crop(
        tuple(
            round(a * image.size[i % 2] / s.box[2 + i % 2]) for i, a in enumerate(area)
        )
    )
    view = view.resize(
        tuple(max(1, round(t * scale)) for t in dimensions(area)),
        Image.Resampling.LANCZOS,
    ).convert("RGB")
    draw = ImageDraw.Draw(view)
    font = ImageFont.truetype(
        "DejaVuSans.ttf", 15, layout_engine=ImageFont.Layout.BASIC
    )
    occupied = []

    def mark(k, xy, color):
        a, b = [round((t - area[i]) * scale) for i, t in enumerate(xy)]
        w = 10 * len(str(k)) + 4
        for dx, dy in [(3, -22), (4, 5), (-w - 4, -23), (-w - 4, 4), (4, -43), (4, 21)]:
            r = [a + dx, b + dy, a + dx + w, b + dy + 18]
            if (
                r[0] < 0
                or r[1] < 0
                or r[2] >= view.width
                or r[3] >= view.height
                or any(within(r, q, 0) for q in occupied)
            ):
                continue
            draw.line(
                (a, b, r[0] if dx > 0 else r[2], r[1] if dy > 0 else r[3]), fill=color
            )
            draw.rectangle(r, fill=color)
            draw.text((r[0] + 2, r[1]), str(k), font=font, fill="white")
            occupied.append(r)
            return

    groups = {}
    bars = {}
    threshold = max(max(dimensions(area)) * 0.004, m.tol * 2)
    for k, ids, b in sorted(m.shapes(), key=lambda item: -max(dimensions(item[2]))):
        a, t = center(b)
        if (
            not contains(box, a, t)
            or max(dimensions(b)) < threshold
            or len(groups) >= 110
        ):
            continue
        groups[k] = [round(a), round(t), ids]
        seen.update(ids)
        mark(k, (a, t), "#0053a6")
    for k, (i, pos, lo, hi) in sorted(m.axes.items(), key=lambda t: t[1][2] - t[1][3]):
        if (
            not within(m.box[k], box, 0)
            or hi - lo < threshold * 1.55
            or len(bars) >= 100
        ):
            continue
        bars[k] = ["HV"[i], round(pos), round(lo), round(hi)]
        seen.add(k)
        mid = (max(lo, area[i]) + min(hi, area[i + 2])) / 2
        if k not in m.groups:
            mark(k, (pos, mid) if i else (mid, pos), "#9c4008")
    words = [
        [q["text"], *map(round, center(q["bbox"]))]
        for q in m.texts
        if contains(box, *center(q["bbox"]))
        and re.search(r"[A-Za-z]{2}|\d{2}", q["text"])
    ]
    buf = BytesIO()
    view.save(buf, format="PNG")
    return dict(
        box=box,
        shapes=groups,
        axes=bars,
        words=words[:125],
        limit=len(groups) == 110 or len(bars) == 100,
    ), buf.getvalue()


def section(m, k):
    """横切一根已选直笔所在的无限直线。返回穿越位置，不推断连接。"""
    require(k in m.axes, f"原笔 {k} 不是直笔")
    i, t, _, _ = m.axes[k]
    cuts = {}
    across = {}
    for j, ids, b in m.shapes():
        if b[1 - i] - m.tol <= t <= b[3 - i] + m.tol:
            cuts[j] = [
                round(center(b)[i]),
                round(dimensions(b)[i], 1),
                round(dimensions(b)[1 - i], 1),
            ]
    # 同一位置的多根断开短线都保留，供查阅跨线和支管。
    for j, (ax, u, a, b) in m.axes.items():
        if ax != i and a - m.tol <= t <= b + m.tol and b - a >= m.span * 0.009:
            across[j] = [round(u), round(a), round(b)]
    return cuts, across


def sight(s, image, axes, seen):
    from field_survey import montage

    m = ink(s)
    require(
        0 < len(axes) <= 12 and all(k in seen for k in axes),
        "选择 ink_view 已见直管原笔，每个方向选一根",
    )
    info = {}
    boxes = {}
    for k in axes:
        cuts, across = section(m, k)
        i, t, a, b = m.axes[k]
        cuts = dict(
            sorted(cuts.items(), key=lambda row: abs(row[1][0] - (a + b) / 2))[:35]
        )
        across = dict(
            sorted(across.items(), key=lambda row: abs(row[1][0] - (a + b) / 2))[:24]
        )
        info[k] = dict(
            direction="HV"[i], at=round(t, 1), shapes=cuts, perpendicular=across
        )
        seen.update(across)
        for j in sorted(cuts, key=lambda j: cuts[j][0]):
            seen.update(m.groups[j])
            if len(boxes) < 28:
                boxes[j] = dict(box=union(m.box[z] for z in m.groups[j]))
    return dict(
        sections=info,
        units="shapes 为坐标、沿线长、横向宽。perpendicular 为垂直直笔位置和区间。相交未必相连。",
    ), montage(image, s, boxes, symbols=boxes) if boxes else None


def measurements(s, op, seen):
    """复测模型自己提交的直笔。原始切面不带工程判断。"""
    m = ink(s)
    info = {}
    for k in (op.get("axes") or [])[:6] if isinstance(op.get("axes"), list) else []:
        if type(k) != int or k not in seen or k not in m.axes:
            continue
        i, t, a, b = m.axes[k]
        cuts, across = section(m, k)

        def nearby(rows):
            return dict(
                sorted(rows.items(), key=lambda r: abs(r[1][0] - (a + b) / 2))[:16]
            )

        shapes = nearby(cuts)
        cross = nearby(across)
        seen.update(cross)
        for j in shapes:
            seen.update(m.groups[j])
        info[k] = dict(
            axis=["HV"[i], round(t), round(a), round(b)],
            shapes=shapes,
            perpendicular=cross,
        )
    return info


def focus(s, tag, seen):
    """按调用者提供的原文定位，不标记对象类别或选择线路。"""
    m = ink(s)
    rows = [q for q in m.texts if q["text"] == tag]
    if len(rows) != 1:
        return {}
    x, y = center(rows[0]["bbox"])
    d = 0.032 * m.span
    box = [x - d, y - d, x + d, y + d]
    groups = {
        k: list(map(round, center(b))) for k, ids, b in m.shapes() if within(b, box, 0)
    }
    bars = {
        k: ["HV"[i], round(t), round(a), round(b)]
        for k, (i, t, a, b) in m.axes.items()
        if within(m.box[k], box, 0)
    }

    def near(rows):
        return dict(
            sorted(rows.items(), key=lambda r: dist(center(m.box[r[0]]), (x, y)))[:20]
        )

    groups, bars = near(groups), near(bars)
    seen.update(groups)
    seen.update(bars)
    return dict(textAt=[round(x), round(y)], shapes=groups, axes=bars)


def lettering(s):
    """给出文字的整页百分比坐标，供调用者自己选区。"""
    rows = sorted(ink(s).texts, key=lambda q: q.get("source") != "side OCR")

    def pos(q):
        return [
            q["text"],
            *[round(100 * a / b, 1) for a, b in zip(center(q["bbox"]), s.box[2:])],
        ]

    return [
        pos(q)
        for q in rows
        if q.get("source") == "side OCR"
        or re.search(r"[A-Z]{1,5}-\d", q["text"])
        or re.fullmatch("[A-Z]{4,}", q["text"])
        and q.get("confidence", 99) > 60
    ][:250]
