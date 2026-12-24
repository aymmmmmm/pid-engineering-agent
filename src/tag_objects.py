"""从文字层的位号出发还原对象，不依赖某一种符号画法。

位号文字给出对象在哪里、是什么，周围相接的笔画给出主体，管线端点给出管口。
一笔可以含多段互不相连的子路径，同一笔里常画着几台设备，所以识别以子路径为单位。
所有距离以本页字高为单位，线宽以本页管线线宽为单位。没有位号或名称的图形不成为对象。
"""

import re
from collections import Counter, defaultdict
from math import dist
from statistics import median
from types import SimpleNamespace

from field_geometry import pt
from runtime import (
    NUMBER,
    axis,
    center,
    contains,
    dimensions,
    distance_to_segment,
    point_on,
    union,
)

LETTERS = re.compile(r"[A-Z]{1,6}[+±-]{0,2}")
LOOP = re.compile(r"\d{2,6}(?:\.\d{1,3})?[A-Z]?")
SINGLE = re.compile(r"([A-Z]{1,3})-?\d{2,6}(?:\.\d{1,3})?[A-Z]?")
THIN = 0.45
CAPTION = re.compile(r"[A-Za-z][A-Za-z -]{3,}")
# 位号前缀到类别的默认表。项目图例给出不同含义时应以图例为准。
PREFIX = {
    "P": "pump",
    "T": "tank",
    "TK": "tank",
    "V": "tank",
    "D": "tank",
    "R": "tank",
    "H": "exchanger",
    "E": "exchanger",
    "C": "compressor",
    "K": "compressor",
}


def gap(a, b):
    """两个外框之间的空隙，相交时为 0。"""
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return (dx * dx + dy * dy) ** 0.5


def atoms(p):
    """把一笔拆成子路径。曲线取端点作折线，控制点只用于外框。"""
    white = p["fill"].startswith("rgb(100%, 100%, 100%")
    for part, chunk in enumerate(p["commands"].split("M")[1:]):
        points, reach, curve = [], [], False
        for piece in re.findall(r"[A-Za-z]?[^A-Za-z]*", chunk):
            numbers = [float(x) for x in NUMBER.findall(piece)]
            if len(numbers) >= 2:
                curve = curve or len(numbers) > 2
                points.append(pt(numbers[-2:]))
                reach.extend(zip(numbers[::2], numbers[1::2]))
        if len(points) < 2:
            continue
        shut = "Z" in chunk or len(points) > 2 and dist(points[0], points[-1]) < 0.05
        if shut and points[0] != points[-1]:
            points.append(points[0])
        yield dict(
            id=p["id"],
            key=(p["id"], part),
            points=points,
            bbox=[
                min(x for x, _ in reach),
                min(y for _, y in reach),
                max(x for x, _ in reach),
                max(y for _, y in reach),
            ],
            closed=shut,
            curve=curve,
            width=p["strokeWidth"] or 0,
            style=(round(p["strokeWidth"] or 0, 2), p["stroke"]),
            dash=bool(p["dash"]),
            painted=p["fill"] != "none" and not white,
        )


def straight(a):
    """开口且各段都与坐标轴平行的子路径。画完又原路折回的按一条线段计。"""
    vs = a["points"]
    if len(vs) == 3 and vs[0] == vs[2]:
        vs = vs[:2]
    if a["closed"] and len(vs) > 2 or a["curve"] or a["painted"]:
        return []
    return vs if all(axis(c, d) is not None for c, d in zip(vs, vs[1:])) else []


def length(points):
    return sum(dist(c, d) for c, d in zip(points, points[1:]))


def touching(a, b, m):
    """两段是否实际相接：一段的某个顶点落在另一段上。"""
    for first, second in ((a, b), (b, a)):
        for v in first["points"]:
            for c, d in zip(second["points"], second["points"][1:]):
                if distance_to_segment(v, c, d) <= m:
                    return True
    return False


def clusters(items, m):
    """按实际相接分组。"""
    items = sorted(items, key=lambda a: a["bbox"][0])
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(items):
        for j in range(i + 1, len(items)):
            b = items[j]
            if b["bbox"][0] > a["bbox"][2] + m:
                break
            if (
                find(i) != find(j)
                and gap(a["bbox"], b["bbox"]) <= m
                and touching(a, b, m)
            ):
                parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i, a in enumerate(items):
        groups[find(i)].append(a)
    return [
        dict(
            bbox=union(a["bbox"] for a in g),
            paths=sorted({a["id"] for a in g}),
            subpaths=sorted([a["key"][0], a["key"][1]] for a in g),
            keys={a["key"] for a in g},
            atoms=g,
        )
        for g in groups.values()
    ]


class Page:
    def __init__(self, raw):
        self.raw = raw
        self.words = [t for t in raw["texts"] if t["source"] == "PDF text"]
        heights = [dimensions(t["bbox"])[1] for t in self.words]
        self.h = median(heights) if heights else 0
        self.atoms = [
            a
            for p in raw["paths"]
            if p["kind"] == "path" and p["commands"] and not p.get("hidden")
            for a in atoms(p)
            # 占页面四成以上的闭合框或折线是图框。单条直线可以是总管，长到八成以上才算图框。
            if (a["width"] or a["painted"])
            and not self.big(a["bbox"], 0.4 if len(a["points"]) > 2 else 0.8)
        ]
        self.width, self.styles = self.pipe_styles()

    def big(self, box, share=0.4):
        w, h = dimensions(box)
        return w > share * self.raw["width"] or h > share * self.raw["height"]

    def pipe_styles(self):
        """管线线宽取占正交直笔总长一成以上的最粗线宽，主管加粗的图纸里支管可细到它的一半。

        管线画法是指线宽和颜色相同的一类笔画，其中七成以上的长度是开口正交直笔，
        且占全页正交直笔总长的百分之五以上。
        设备轮廓与管线颜色或线宽不同的图纸，由此可以把容器的直壁与管线分开。
        """
        run, other = Counter(), Counter()
        by_width = Counter()
        for a in self.atoms:
            if a["dash"] or not a["width"]:
                continue
            vs = straight(a)
            if vs:
                run[a["style"]] += length(vs)
                by_width[a["style"][0]] += length(vs)
            else:
                other[a["style"]] += length(a["points"])
        total = sum(by_width.values())
        heavy = [w for w in by_width if by_width[w] >= 0.1 * total]
        width = max(heavy, default=0)
        styles = {
            s
            for s in run
            if s[0] >= THIN * width
            and run[s] >= 0.7 * (run[s] + other[s])
            and run[s] >= 0.05 * total
        }
        return width, styles

    def rows(self):
        """同一行上相邻的词连成一行文字。"""
        done = []
        for t in sorted(self.words, key=lambda t: (center(t["bbox"])[1], t["bbox"][0])):
            for row in done:
                last = row[-1]
                if (
                    abs(center(last["bbox"])[1] - center(t["bbox"])[1]) < 0.4 * self.h
                    and -0.3 * self.h < t["bbox"][0] - last["bbox"][2] < 0.8 * self.h
                ):
                    row.append(t)
                    break
            else:
                done.append([t])
        # 竖排文字自下而上读：一个词的正上方紧接着一个高大于宽的词。
        for low in self.words:
            for top in self.words:
                w, d = dimensions(top["bbox"])
                if (
                    d > 1.5 * w
                    and abs(center(top["bbox"])[0] - center(low["bbox"])[0]) < 0.4 * w
                    and -0.3 * w < low["bbox"][1] - top["bbox"][3] < 0.8 * w
                ):
                    done.append([low, top])
        return [
            dict(
                text=" ".join(t["text"] for t in row),
                bbox=union(t["bbox"] for t in row),
                words=[t["id"] for t in row],
                items=row,
            )
            for row in done
        ]

    def table(self, box):
        """框内文字密集的是表格或说明栏，不是设备。"""
        inside = [t for t in self.words if contains(box, *center(t["bbox"]), 0)]
        ink = sum(w * d for w, d in (dimensions(t["bbox"]) for t in inside))
        w, d = dimensions(box)
        return len(inside) > 8 and ink > 0.15 * w * d


def labels(rows):
    """每行文字里的位号或名称。位号可以是一个词，也可以是字母词后跟数字词。"""
    for r in rows:
        items, found = r["items"], False
        for i, t in enumerate(items):
            pair = items[i : i + 2]
            joined = len(pair) == 2 and LETTERS.fullmatch(t["text"]) and LOOP.fullmatch(
                pair[1]["text"]
            )
            if not joined and not SINGLE.fullmatch(t["text"]):
                continue
            chosen = pair if joined else [t]
            text = "".join(x["text"] for x in chosen)
            found = True
            yield dict(
                text=text,
                bbox=union(x["bbox"] for x in chosen),
                words=[x["id"] for x in chosen],
                tag=SINGLE.fullmatch(text),
            )
        if not found and CAPTION.fullmatch(r["text"]):
            yield dict(text=r["text"], bbox=r["bbox"], words=r["words"], tag=None)


def stacks(page):
    """上下两行的仪表位号。上行是功能字母，下行是回路号。"""
    for top in page.words:
        if not LETTERS.fullmatch(top["text"]):
            continue
        x, y = center(top["bbox"])
        below = [
            t
            for t in page.words
            if LOOP.fullmatch(t["text"])
            and abs(center(t["bbox"])[0] - x) < 0.8 * page.h
            and 0.6 * page.h < center(t["bbox"])[1] - y < 2.2 * page.h
        ]
        if len(below) == 1:
            yield top, below[0]


def frame(page, top, low):
    """包住上下两行字的最小圈框。圈框可以是一条闭合轮廓，也可以是几段相接的弧线和直线。"""
    h = page.h
    text = union([top["bbox"], low["bbox"]])
    zone = [text[0] - 4 * h, text[1] - 2 * h, text[2] + 4 * h, text[3] + 2 * h]
    near = [
        a
        for a in page.atoms
        if a["width"] >= THIN * page.width
        and not (a["style"] in page.styles and straight(a))
        and contains(zone, *a["bbox"][:2], 0)
        and contains(zone, *a["bbox"][2:], 0)
    ]
    holds = lambda g: all(  # noqa: E731
        contains(g["bbox"], *center(t["bbox"]), 0) for t in (top, low)
    )
    # 先找单独一条闭合轮廓。上下叠放的几个仪表框彼此相接，按相接成组会并成一个。
    found = [
        dict(bbox=a["bbox"], paths=[a["id"]], subpaths=[list(a["key"])], keys={a["key"]})
        for a in near
        if a["closed"] and holds(a)
    ] or [g for g in clusters(near, 0.12 * h) if holds(g)]
    if not found:
        return None
    area = lambda g: dimensions(g["bbox"])[0] * dimensions(g["bbox"])[1]  # noqa: E731
    least = min(map(area, found))
    chosen = [g for g in found if area(g) <= 1.6 * least]
    return dict(
        bbox=union(g["bbox"] for g in chosen),
        paths=sorted({k for g in chosen for k in g["paths"]}),
        subpaths=sorted(k for g in chosen for k in g["subpaths"]),
        keys={k for g in chosen for k in g["keys"]},
    )


def polygon(group):
    """一组笔画恰好围成一个 5 到 8 个顶点、带斜边的多边形时，返回它的顶点。"""
    degree, slanted = Counter(), False
    for a in group:
        if a["curve"] or a["painted"]:
            return None
        for c, d in zip(a["points"], a["points"][1:]):
            if c != d:
                degree[c] += 1
                degree[d] += 1
                slanted = slanted or axis(c, d) is None
    if not slanted or not 5 <= len(degree) <= 8 or set(degree.values()) != {2}:
        return None
    return list(degree)


def tip(points, box):
    """箭头形外框的尖端：独占外框一条边、且最接近该边中点的顶点。"""
    best = None
    for side in range(4):
        k = side % 2
        on = [v for v in points if abs(v[k] - box[side]) < 0.05]
        if len(on) != 1:
            continue
        span = box[3 - k] - box[1 - k]
        off = abs(on[0][1 - k] - (box[1 - k] + box[3 - k]) / 2) / span if span else 1
        if best is None or off < best[0]:
            best = (off, on[0])
    return list(best[1]) if best and best[0] < 0.2 else None


def network(lines, eps):
    """合并相近端点，在落于他线中段的端点处分段。带流向的段优先于同位置的无向段。"""
    ends, grid, size = [], defaultdict(list), max(4.0, 8 * eps)

    def around(x0, y0, x1, y1):
        found = []
        for i in range(int((x0 - eps) // size), int((x1 + eps) // size) + 1):
            for j in range(int((y0 - eps) // size), int((y1 + eps) // size) + 1):
                found.extend(grid.get((i, j), ()))
        return sorted(found)

    def snap(t):
        for i in around(*t, *t):
            if dist(ends[i], t) < eps:
                return ends[i]
        grid[int(t[0] // size), int(t[1] // size)].append(len(ends))
        ends.append(t)
        return t

    for e in lines:
        e["a"], e["b"] = snap(e["a"]), snap(e["b"])
    edges = {}
    for e in lines:
        a, b = e["a"], e["b"]
        (x0, x1), (y0, y1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
        cut = sorted(
            {
                t
                for t in (ends[i] for i in around(x0, y0, x1, y1))
                if t in (a, b) or point_on(t, a, b, eps)
            },
            key=lambda t: dist(a, t),
        )
        for t, q in zip(cut, cut[1:]):
            key = frozenset((t, q))
            if key not in edges or e["flow"] and not edges[key]["flow"]:
                edges[key] = dict(e, a=t, b=q)
    return list(edges.values())


def cut(g, edges, tol):
    """管线不断开地穿过小图形时，在图形外框处把它切开，切点就是两个管口。"""
    box = g["bbox"]
    for e in edges:
        a, b = e["a"], e["b"]
        along = axis(a, b)
        if along is None or e["flow"]:
            continue
        k = 1 - along
        # k 是这段线保持不变的坐标轴，另一轴上它须贯穿外框。执行机构常把外框拉向一侧，
        # 所以只要求线不贴着外框的边。
        fixed, low, high = a[k], box[1 - k], box[3 - k]
        lo, hi = sorted((a[1 - k], b[1 - k]))
        third = tol
        if not (lo < low - tol and hi > high + tol):
            continue
        if not box[k] + third <= fixed <= box[k + 2] - third:
            continue
        first, second = [0, 0], [0, 0]
        first[k] = second[k] = fixed
        first[1 - k], second[1 - k] = low, high
        first, second = pt(first), pt(second)
        if a[1 - k] > b[1 - k]:
            first, second = second, first
        edges.remove(e)
        edges.extend([dict(e, a=a, b=first), dict(e, a=second, b=b)])
        return True
    return False


def attach(o, edges, tol):
    """管口是落在主体外框上、另一端在主体之外的管线端点。

    同一点上有两段都通向外面的，是管线贴着外框拐弯，不是管口。
    """
    box = o["bbox"]
    found, passing = {}, Counter()
    for e in edges:
        for t, q in ((e["a"], e["b"]), (e["b"], e["a"])):
            if contains(box, *t, tol) and not contains(box, *q, tol):
                found.setdefault(t, e["id"])
                passing[t] += 1
    found = {t: k for t, k in found.items() if passing[t] == 1}
    o["ports"] = [dict(point=list(t), source=k) for t, k in found.items()]


def recognise(raw):
    found = analyse(raw)
    return found.objects, found.edges, found.anonymous


def analyse(raw):
    """识别结果连同没有归属的图形和文字。后者交给会话里的模型判断。"""
    page = Page(raw)
    if not page.h or not page.width:
        return SimpleNamespace(
            objects=[], edges=[], anonymous=[], groups=[], labels=[], page=page
        )
    h = page.h
    objects, used = [], set()

    for top, low in stacks(page):
        ring = frame(page, top, low)
        if not ring or dimensions(ring["bbox"])[0] > 10 * h:
            continue
        if dimensions(ring["bbox"])[1] > 6 * h or ring["keys"] & used:
            continue
        objects.append(
            dict(
                id=ring["paths"][0],
                kind="instrument",
                form="instrument",
                tag=top["text"] + "-" + low["text"],
                name="",
                bbox=ring["bbox"],
                paths=ring["paths"],
                subpaths=ring["subpaths"],
                words=[top["id"], low["id"]],
                ports=[],
            )
        )
        used |= ring["keys"]
    taken = {w for o in objects for w in o["words"]}
    rows = [r for r in page.rows() if not taken & set(r["words"])]

    lines = []
    for a in page.atoms:
        points = list(dict.fromkeys(a["points"]))
        if a["key"] in used:
            continue
        if a["painted"] and a["closed"] and not a["curve"] and len(points) == 3:
            # 实心小三角。底边中点到尖端给出流向。
            if max(dimensions(a["bbox"])) > 3 * h:
                continue
            i = min(
                range(3),
                key=lambda i: abs(
                    dist(points[i], points[i - 1]) - dist(points[i], points[i - 2])
                ),
            )
            base = pt(center([*points[i - 1], *points[i - 2]]))
            if dist(base, points[i]) > 0.2 * h:
                lines.append(dict(id=a["id"], a=base, b=points[i], flow=True))
                used.add(a["key"])
        elif a["style"] in page.styles and not a["dash"]:
            vs = straight(a)
            for c, d in zip(vs, vs[1:]):
                if dist(c, d) >= h:
                    lines.append(dict(id=a["id"], a=c, b=d, flow=False))
                    used.add(a["key"])
    edges = network(lines, max(0.6 * page.width, 0.05 * h))

    # 其余够粗或闭合的笔画按相接成组，每组是一个可能的符号。
    rest = [
        a
        for a in page.atoms
        if a["key"] not in used
        and not a["dash"]
        and (a["painted"] or a["closed"] or a["width"] >= THIN * page.width)
    ]
    groups = [
        g
        for g in clusters(rest, 0.12 * h)
        if min(dimensions(g["bbox"])) >= 0.8 * h and not page.table(g["bbox"])
    ]
    # 接续符：带斜边的闭合多边形，框内有文字时取作名称。
    shapes = []
    for g in groups:
        points = polygon(g["atoms"])
        if not points or max(dimensions(g["bbox"])) > 14 * h:
            continue
        inside = [r for r in rows if contains(g["bbox"], *center(r["bbox"]), 0)]
        shapes.append(g)
        objects.append(
            dict(
                id=g["paths"][0],
                kind="terminal",
                form="terminal",
                tag="",
                name=" ".join(r["text"] for r in inside),
                bbox=g["bbox"],
                paths=g["paths"],
                subpaths=g["subpaths"],
                words=[w for r in inside for w in r["words"]],
                tip=tip(points, g["bbox"]),
                ports=[],
            )
        )
    taken = {w for o in objects for w in o["words"]}
    rows = [r for r in rows if not taken & set(r["words"])]
    groups = [g for g in groups if g not in shapes]
    for g in groups:
        # 两端都落在同一个小图形外框里的直笔是图形自己的边，例如阀两端的竖线，不是管线。
        if max(dimensions(g["bbox"])) > 6 * h:
            continue
        inner = [
            e
            for e in edges
            if not e["flow"]
            and all(contains(g["bbox"], *t, 0.05 * h) for t in (e["a"], e["b"]))
        ]
        for e in inner:
            edges.remove(e)
        g["paths"] = sorted(set(g["paths"]) | {e["id"] for e in inner})
    for g in groups:
        attach(g, edges, 0.3 * h)
        if not g["ports"] and max(dimensions(g["bbox"])) <= 6 * h:
            if cut(g, edges, 0.3 * h):
                attach(g, edges, 0.05 * h)

    # 设备和阀：位号归给包住它的最小图形，否则归给最近的图形。
    claims = []
    for r in labels(rows):
        m = r["tag"]
        named = not m
        valve = bool(m) and len(m[1]) > 1 and m[1].endswith("V")
        for i, g in enumerate(groups):
            d = gap(r["bbox"], g["bbox"])
            holds = contains(g["bbox"], *center(r["bbox"]), 0)
            size = max(dimensions(g["bbox"]))
            # 只有名称的文字只归给有两个以上管口的图形。
            if named and (size < 1.5 * h or len(g["ports"]) < 2):
                continue
            if g["ports"] and (holds or d <= 2.5 * h):
                # 阀的位号优先归给小图形，免得占去旁边设备的主体。
                odd = valve and size > 6 * h
                claims.append((named, odd, not holds, size if holds else d, i, r, m))
    found = list(labels(rows))
    owner, given = {}, set()
    for *_, i, r, m in sorted(claims, key=lambda c: c[:5]):
        if i in owner or r["text"] in given:
            continue
        owner[i] = (r, m)
        given.add(r["text"])
    for i, (r, m) in owner.items():
        g = groups[i]
        small = max(dimensions(g["bbox"])) <= 5 * h and len(g["ports"]) == 2
        if m:
            letters = m[1]
            if len(letters) > 1 and letters.endswith("V") or small and letters == "V":
                kind, basis = "valve", "位号字母与两个管口"
            else:
                kind, basis = PREFIX.get(letters, "equipment"), "位号前缀默认表"
        else:
            kind, basis = "equipment", "邻近名称"
        objects.append(
            dict(
                id=g["paths"][0],
                kind=kind,
                form="tagged",
                tag=r["text"] if m else "",
                name="" if m else r["text"],
                bbox=g["bbox"],
                paths=g["paths"],
                subpaths=g["subpaths"],
                words=r["words"],
                ports=g["ports"],
                kindBasis=basis,
            )
        )

    # 没有位号的小图形若恰好接两段管线，按沿线部件处理，让管线从中穿过。
    anonymous = []
    for i, g in enumerate(groups):
        if i in owner or len(g["ports"]) != 2 or max(dimensions(g["bbox"])) > 6 * h:
            continue
        a, b = (tuple(p["point"]) for p in g["ports"])
        edges.append(dict(id=g["paths"][0], a=a, b=b, flow=False, standIn=True))
        anonymous.append(dict(bbox=g["bbox"], paths=g["paths"], subpaths=g["subpaths"]))

    for o in objects:
        if o["kind"] != "terminal":
            continue
        attach(o, edges, 0.3 * h)
        point = o.pop("tip")
        if len(o["ports"]) == 1 and point:
            # 管线接在尖端的是来料，接在尾部的是去向。
            near_tip = dist(o["ports"][0]["point"], point) < 0.6 * h
            o["role"] = "in" if near_tip else "out"
    # 接续符须有尖端且只接一段管线。框内没有文字的还要够大，以免把阀和异径管当作接续符。
    kept = [
        o
        for o in objects
        if o["kind"] == "instrument"
        or o["kind"] == "terminal"
        and o.get("role")
        and (o["name"] or min(dimensions(o["bbox"])) >= 1.5 * h)
        or o["kind"] != "terminal"
        and o["ports"]
    ]
    seen = set()
    for n, o in enumerate(kept):
        # 一笔里画了几个对象时，改用该对象自己的另一条原笔作编号，没有时另起编号。
        if o["id"] in seen:
            o["id"] = next(
                (k for k in o["paths"] if k not in seen), f"geo-{900000 + n}"
            )
        seen.add(o["id"])
        o["source"] = "位号"
    spare = [
        dict(g, inline=g["bbox"] in [a["bbox"] for a in anonymous])
        for i, g in enumerate(groups)
        if i not in owner
    ]
    loose = [r for r in found if r["text"] not in given]
    return SimpleNamespace(
        objects=kept, edges=edges, anonymous=anonymous, groups=spare, labels=loose, page=page
    )


def build(raw):
    """返回与程序建图同结构的图。没有可依的位号时返回 None。"""
    from plant import rebuild

    objects, edges, anonymous = recognise(raw)
    if not objects:
        return None
    graph = rebuild(SimpleNamespace(lines=edges), objects)
    graph["instrumentLinks"] = []
    graph["anonymous"] = anonymous
    # 会话要用同一批管段重算连接，随图一并交出。
    graph["lines"] = [dict(e, a=list(e["a"]), b=list(e["b"])) for e in edges]
    return graph
