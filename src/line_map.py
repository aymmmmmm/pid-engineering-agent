"""把原图上的直管、折线、间隔和交点提供给读图者。测量阶段不选择路线。"""

from collections import Counter, defaultdict
from itertools import combinations
from math import dist
import re

from commit_raw import require
from equipment import Symbols
from field_survey import SIGNAL, montage
from part_graph import boundary, hits
from runtime import center, contains, dimensions, union, vertices
from sheet import number
from sheet_regions import excluded

PROCESS = re.compile(r"PIPE|PIPING|PROCESS|FLOW|WATER|SEWER|SLUDGE|RWW", re.I)
TAG = re.compile(r"(?:P|PU|PMP)-?\d{2,6}[A-Z]?", re.I)


def axis(a, b):
    return int(abs(a[1] - b[1]) > abs(a[0] - b[0]))


def arrow(p, eps):
    v = vertices(p)
    if not v or len(v) != 1:
        return
    tri = list(dict.fromkeys(v[0]))
    if len(tri) != 3:
        return
    for a, b in combinations(tri, 2):
        if min(abs(a[i] - b[i]) for i in (0, 1)) > eps:
            continue
        tip = next(q for q in tri if q not in (a, b))
        mid = tuple((x + y) / 2 for x, y in zip(a, b))
        if (
            dist(mid, tip) > dist(a, b) * 1.15
            and min(abs(mid[i] - tip[i]) for i in (0, 1)) <= eps
        ):
            return mid, tip


def contacts(v, w, eps):
    """返回实际接触点及无圆点交叉。交叉默认不连通。"""
    result = {}
    for a, b in zip(v, v[1:]):
        for c, d in zip(w, w[1:]):
            i = axis(a, b)
            if i == axis(c, d):
                for p in (a, b):
                    if hits(p, [c, d], eps):
                        result[p] = "touch"
                for p in (c, d):
                    if hits(p, [a, b], eps):
                        result[p] = "touch"
            else:
                q = (c[0], a[1]) if i == 0 else (a[0], c[1])
                if hits(q, [a, b], eps) and hits(q, [c, d], eps):
                    result[q] = (
                        "touch" if any(dist(q, x) < eps for x in (a, b, c, d)) else "X"
                    )
    return result


def facing(v, w, eps, span):
    for a, b in [(v[1], v[0]), (v[-2], v[-1])]:
        for c, d in [(w[0], w[1]), (w[-1], w[-2])]:
            i = axis(a, b)
            if (
                i == axis(c, d)
                and abs(b[1 - i] - c[1 - i]) < eps
                and eps < dist(b, c) < span * 0.039
                and (b[i] - a[i]) * (c[i] - b[i]) > 0
                and (d[i] - c[i]) * (c[i] - b[i]) > 0
            ):
                yield b, c


class Map:
    def __init__(self, s):
        self.s = s
        self.span = max(s.box)
        self.eps = self.span / 5500
        self.ink = {}
        self.lines = {}
        self.markers = defaultdict(list)
        self.joins = defaultdict(dict)
        self.blocks = {}
        self.outlets = {}
        self.words = list(s.words.values()) + [
            t for t in s.raw.get("texts", []) if t.get("source") == "AutoCAD SHX"
        ]
        self.words = self.words or s.raw.get("adaptive", {}).get("words", [])
        self.scan()
        self.measure()
        self.endpoints()

    def scan(self):
        marks = []
        pool = {}
        for i, p in self.s.paths.items():
            layer = p.get("layer") or ""
            if (
                p["dash"]
                or SIGNAL.search(layer)
                or excluded(p["bbox"], self.s.excluded_regions)
            ):
                continue
            if p["fill"] != "none":
                mark = arrow(p, self.eps)
                if mark:
                    marks.append((i, *mark))
                continue
            v = boundary(p)
            if len(v) < 2:
                continue
            self.ink[i] = v
            if layer and not PROCESS.search(layer):
                continue
            if (
                2 <= len(v) <= 7
                and dist(v[0], v[-1]) > self.span * 0.0035
                and all(
                    min(abs(x - u), abs(y - t)) < self.eps
                    for (x, y), (u, t) in zip(v, v[1:])
                )
            ):
                pool[i] = v
        # 无图层时，先查与流向箭头重合的线宽。避免把字形、边框都交给模型。
        styles = Counter()
        for i, v in pool.items():
            for k, base, tip in marks:
                if hits(base, v, self.eps) and hits(tip, v, self.eps):
                    self.markers[i].append((k, base, tip))
        weights = defaultdict(list)
        for i, marks in self.markers.items():
            for k, _, _ in marks:
                weights[k].append(self.s.paths[i]["strokeWidth"])
        styles = Counter(max(widths) for widths in weights.values())
        for i, v in pool.items():
            p = self.s.paths[i]
            if (
                p.get("layer")
                or styles[p["strokeWidth"]]
                and (
                    styles[p["strokeWidth"]] >= max(styles.values()) * 0.25
                    or len(styles) == 1
                )
            ):
                self.lines[i] = v
        require(len(self.lines) <= 600, "候选线超过600根，请分区查原笔")

    def gap(self, a, b):
        i = axis(a, b)
        lo, hi = sorted([a[i], b[i]])
        size = hi - lo
        eps = self.eps
        cross = []
        parts = []
        for j, v in self.ink.items():
            if j in self.lines:
                continue
            if (
                len(v) == 2
                and abs(v[0][i] - v[1][i]) < eps
                and lo + eps < v[0][i] < hi - eps
                and min(p[1 - i] for p in v) < a[1 - i] < max(p[1 - i] for p in v)
            ):
                cross.append(j)
            if all(
                lo - eps <= pt[i] <= hi + eps
                and abs(pt[1 - i] - a[1 - i]) <= size * 0.45 + eps
                for pt in v
            ):
                parts.append(j)
        parts = [
            j
            for j in parts
            if min(p[1 - i] for p in self.ink[j]) - eps <= a[1 - i] + size * 0.2
            and max(p[1 - i] for p in self.ink[j]) + eps >= a[1 - i] - size * 0.2
        ]
        bars = [
            j
            for j in parts
            if len(self.ink[j]) == 2
            and abs(self.ink[j][0][i] - self.ink[j][1][i]) < eps
        ]
        ends = all(any(hits(pt, self.ink[j], eps) for j in bars) for pt in (a, b))
        slopes = [
            k
            for k in parts
            if any(
                min(abs(p[l] - q[l]) for l in (0, 1)) > eps
                for p, q in zip(self.ink[k], self.ink[k][1:])
            )
        ]
        if any(
            any(
                hits(q, [a, b], eps) and lo + eps < q[i] < hi - eps
                for q in (v[0], v[-1])
            )
            for v in self.lines.values()
            if axis(v[0], v[-1]) == i
        ):
            return
        if ends and slopes and len(parts) <= 26:
            return "faces", parts
        if size < self.span * 0.009:
            cross += [
                j
                for j, v in self.lines.items()
                if any(
                    axis(p, q) != i
                    and lo + eps < p[i] < hi - eps
                    and min(p[1 - i], q[1 - i]) < a[1 - i] < max(p[1 - i], q[1 - i])
                    for p, q in zip(v, v[1:])
                )
            ]
            cross += [
                j
                for j, v in self.ink.items()
                if j not in self.lines
                and any(
                    axis(p, q) != i
                    and lo + eps < p[i] < hi - eps
                    and abs(p[i] - q[i]) < eps
                    and min(p[1 - i], q[1 - i]) < a[1 - i] < max(p[1 - i], q[1 - i])
                    for p, q in zip(v, v[1:])
                )
            ]
            if cross:
                return "break", sorted(set(cross))
            if all(
                any(
                    hits(pt, self.ink[j], eps)
                    for j in self.ink
                    if j not in self.lines
                    and len(self.ink[j]) == 2
                    and axis(*self.ink[j]) != i
                )
                for pt in (a, b)
            ):
                bars = [
                    j
                    for j, v in self.ink.items()
                    if j not in self.lines
                    and len(v) == 2
                    and axis(*v) != i
                    and any(hits(pt, v, eps) for pt in [a, b])
                ]
                if size < self.span * 0.003:
                    return "bars", bars

    def measure(self):
        for i, j in combinations(self.lines, 2):
            v, w = self.lines[i], self.lines[j]
            pts = contacts(v, w, self.eps)
            if len(pts) == 1:
                a, kind = next(iter(pts.items()))
                b = a
                pens = []
            elif not pts:
                gaps = list(facing(v, w, self.eps, self.span))
                if len(gaps) != 1:
                    continue
                a, b = gaps[0]
                found = self.gap(a, b)
                if not found:
                    continue
                kind, pens = found
            else:
                continue
            self.joins[i][j] = (a, b, kind, pens)
            self.joins[j][i] = (b, a, kind, pens)

    def endpoints(self):
        engine = Symbols(self.s)
        engine.horizontal()
        for i, v in self.lines.items():
            for pt in (v[0], v[-1]):
                if any(dist(pt, r[0]) <= self.eps for r in self.joins[i].values()):
                    continue
                near = [
                    k
                    for k, u in self.ink.items()
                    if k not in self.lines
                    and contains(self.s.paths[k]["bbox"], *pt, self.eps)
                    and hits(pt, u, self.eps)
                ]
                for o in engine.bodies:
                    keys = [number(x) for x in o["paths"]]
                    if set(keys).intersection(near):
                        self.block(i, pt, keys)
                for k in near:
                    u = self.ink[k]
                    box = self.s.paths[k]["bbox"]
                    w, h = dimensions(box)
                    if (
                        len(u) < 4
                        or min(w, h) < self.eps
                        or max(w, h) > 0.12 * self.span
                    ):
                        continue
                    if (
                        w > 1.4 * h
                        and abs(center(box)[1] - pt[1]) < self.eps * 2
                        and abs(box[0] - pt[0]) < self.eps
                    ):
                        self.outlet(i, pt, k)
                    if (
                        1 < w / h < 3
                        and len(u) <= 6
                        and abs(u[0][1] - u[-1][1]) < self.eps
                        and abs(u[0][1] - box[3]) < self.eps
                    ):
                        flange = [
                            j
                            for j, t in self.ink.items()
                            if len(t) == 5
                            and dist(t[0], t[-1]) <= self.eps
                            and abs(self.s.paths[j]["bbox"][1] - box[3]) < self.eps
                            and abs(center(self.s.paths[j]["bbox"])[0] - center(box)[0])
                            < self.eps
                            and dimensions(self.s.paths[j]["bbox"])[0] >= w
                        ]
                        if len(flange) == 1:
                            self.block(i, pt, [k, *flange])

    def block(self, i, pt, keys):
        box = union(self.s.paths[j]["bbox"] for j in keys)
        r = max(dimensions(box))
        tags = [
            w
            for w in self.words
            if TAG.fullmatch(w["text"])
            and dist(center(w["bbox"]), center(box)) <= r * 2.35
        ]
        if len(tags) == 1:
            self.blocks[i] = dict(at=pt, body=keys, label=tags[0], box=box)

    def outlet(self, i, pt, k):
        pens = [k]
        x, y, u, t = self.s.paths[k]["bbox"]
        for _ in range(5):
            candidates = [
                j
                for j in self.ink
                if j not in pens
                and len(self.ink[j]) >= 4
                and all(
                    abs(a - b) < self.eps
                    for a, b in zip(self.s.paths[j]["bbox"][:2], [u, y])
                )
                and abs(self.s.paths[j]["bbox"][3] - t) < self.eps
            ]
            if len(candidates) != 1:
                break
            pens += candidates
            u = self.s.paths[pens[-1]]["bbox"][2]
        box = [x, y, u, t]
        if not any(
            abs(a - u) < self.eps and abs(b - pt[1]) < self.eps
            for a, b in self.ink[pens[-1]]
        ):
            return
        words = [
            w for w in self.words if contains(box, *center(w["bbox"]), (t - y) * 0.8)
        ]
        if any(w["text"].upper() == "TO" for w in words):
            self.outlets[i] = dict(at=pt, body=pens, box=box, words=words)


def board(s):
    if not hasattr(s, "line_board"):
        s.line_board = Map(s)
    return s.line_board


def show(s, image, seen):
    m = board(s)
    ids = list(m.lines)
    if len(ids) > 80:
        seeds = set(m.blocks) | set(m.outlets) | {k for k in ids if m.markers[k]}
        for _ in range(10):
            more = seeds | {j for k in seeds for j in m.joins[k]}
            if len(more) > 80:
                break
            seeds = more
        ids = sorted(seeds)[:80]
    seen.update(ids)
    boxes = {}
    for k, row in list(m.blocks.items()) + list(m.outlets.items()):
        if k in seen:
            boxes[k] = dict(
                box=union(
                    [
                        row["box"],
                        row.get("label", row)["bbox"] if "label" in row else row["box"],
                    ]
                )
            )
    links = []
    for i in ids:
        for j, (a, b, kind, pens) in m.joins[i].items():
            if j <= i or j not in seen:
                continue
            links.append([i, j, kind])
            if kind != "touch":
                boxes[f"{i}-{j}"] = dict(
                    box=union(
                        [(*p, *p) for p in [a, b]]
                        + (
                            [s.paths[k]["bbox"] for k in pens]
                            if kind == "faces"
                            else []
                        )
                    )
                )
    info = dict(
        lines={
            i: [list(map(lambda x: round(x, 1), p)) for p in m.lines[i]] for i in ids
        },
        pairs=links,
        arrows={
            k: [[list(map(round, b)), list(map(round, t))] for _, b, t in m.markers[k]]
            for k in ids
            if m.markers[k]
        },
        blocks={
            i: [r["label"]["text"], r["body"]] for i, r in m.blocks.items() if i in seen
        },
        frames={
            i: [w["text"] for w in r["words"]]
            for i, r in m.outlets.items()
            if i in seen
        },
    )
    boxes = dict(list(boxes.items())[:24])
    return info, montage(image, s, boxes, symbols=boxes) if boxes else None
