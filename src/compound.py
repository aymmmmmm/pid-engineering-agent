"""以端面相接、轮廓、原文和方向检验复合符号。"""

from math import dist
import re

from runtime import center, dimensions, contains, union
from part_graph import hits


def equipment_layer(path):
    return bool(
        re.search(
            r"(?:^|[-_ ])(?:EQPM?|EQUIP(?:MENT)?|设备)(?:$|[-_ ])",
            path.get("layer") or "",
            re.I,
        )
    )


def trunk_layer(path):
    return bool(
        re.search(
            r"(?:^|[-_ ])(?:PRIM(?:ARY)?|1LIN|MAIN|PIPE|PIPING|主管)(?:$|[-_ ])",
            path.get("layer") or "",
            re.I,
        )
    )


def discharge_marks(m, e):
    """同轴箭头与圆框，或内部有编号、外侧写明去向的接续框。"""
    from ink_route import pt

    words = [(w["text"].upper(), center(w["bbox"])) for w in m.s.words.values()]
    destinations = [p for text, p in words if text in ("TO", "至")]
    for k, b in m.box.items():
        w, h = dimensions(b)
        if not 6 * e < min(w, h) <= max(w, h) < min(1.12 * min(w, h), m.span * 0.052):
            continue
        c = center(b)
        path = m.s.paths[k]
        if path.get("dash"):
            continue
        v = m.v.get(k, [])
        ring = (
            len(v) >= 12
            and dist(v[0], v[-1]) < e
            and all(abs(dist(p, c) - w / 2) < e for p in v)
        )
        if ring:
            for j, line in m.v.items():
                if not 5 <= len(line) <= 12 or j == k:
                    continue
                if not all(dist(p, c) <= w / 2 + e for p in line):
                    continue
                for a, t, z in zip(line, line[1:], line[2:]):
                    for i in (0, 1):
                        if (
                            abs(t[1 - i] - c[1 - i]) > e
                            or abs(abs(t[i] - c[i]) - w / 2) > e
                        ):
                            continue
                        if max(abs(p[i] - c[i]) for p in (a, z)) > e:
                            continue
                        if abs(a[1 - i] - z[1 - i]) < w * 0.85:
                            continue
                        sign = 1 if t[i] > c[i] else -1
                        yield (
                            (k, i, sign, pt(i, b[i if sign > 0 else i + 2], c[1 - i])),
                            [k, j],
                        )
        elif path["fill"] != "none" and path["commands"].count("M") >= 4:
            codes = [text for text, p in words if contains(b, *p)]
            if len(codes) != 1 or not re.fullmatch(r"[A-Z0-9]{1,5}", codes[0]):
                continue
            for i in (0, 1):
                for sign in (1, -1):
                    if any(
                        0.5 * w < sign * (p[i] - c[i]) < 2 * w
                        and abs(p[1 - i] - c[1 - i]) < 0.6 * w
                        for p in destinations
                    ):
                        yield (
                            (k, i, sign, pt(i, b[i if sign > 0 else i + 2], c[1 - i])),
                            [k],
                        )


def combine(m, groups, i, e):
    """窄接管、含内部符号的宽表体和窄接管必须对称并且共轴。"""
    if len(groups) != 3:
        return groups
    boxes = []
    for pens, a, b in groups:
        rect = [
            k
            for k in pens
            if len(m.v[k]) == 5
            and dist(m.v[k][0], m.v[k][-1]) < e * 0.2
            and all(
                min(abs(p[j] - q[j]) for j in (0, 1)) < e * 0.2
                for p, q in zip(m.v[k], m.v[k][1:])
            )
        ]
        if len(rect) != 1:
            return groups
        box = m.box[rect[0]]
        if abs(center(box)[1 - i] - a[1 - i]) > e * 0.5:
            return groups
        boxes.append(box)
    left, body, right = map(dimensions, boxes)
    if (
        max(abs(a - b) for a, b in zip(left, right)) > e
        or body[1 - i] < left[1 - i] + e
        or body[i] < 2 * left[i]
    ):
        return groups
    inside = any(
        contains(boxes[1], *m.box[k][:2], -e) and contains(boxes[1], *m.box[k][2:], -e)
        for k in groups[1][0]
    )
    if not inside:
        return groups
    return [
        (
            list(dict.fromkeys(k for pens, _, _ in groups for k in pens)),
            groups[0][1],
            groups[-1][2],
        )
    ]


def line_label(m, a, b, i, e):
    """只接受同轴、两端确有圆弧、内部写有管号的封闭长圆标注。"""
    lo, hi = sorted([a[i], b[i]])
    t = a[1 - i]
    if not 10 * e < hi - lo < m.span * 0.065:
        return
    pens = [
        k
        for k, v in m.v.items()
        if lo - e <= m.box[k][i]
        and m.box[k][i + 2] <= hi + e
        and abs(center(m.box[k])[1 - i] - t) < e
        and len(v) > 8
        and (hits(a, v, e) or hits(b, v, e))
    ]
    if len(pens) != 2 or not all(any(hits(p, m.v[k], e) for k in pens) for p in (a, b)):
        return
    box = union(m.box[k] for k in pens)
    if dimensions(box)[1 - i] > (hi - lo) * 0.36:
        return
    bars = [
        k
        for k, (j, x, u, v) in m.axes.items()
        if i == j
        and abs(u - min(m.box[q][i + 2] for q in pens)) < e
        and abs(v - hi) < (hi - lo) * 0.22
        and min(abs(x - box[1 - i]), abs(x - box[3 - i])) < e
    ]
    if len(bars) != 2 or abs(m.axes[bars[0]][1] - m.axes[bars[1]][1]) < 2 * e:
        return
    if all(any(hits(p, m.v[k], e) for k in pens) for j in bars for p in m.v[j]) and any(
        contains(box, *center(w["bbox"])) and re.search(r"\d.*[-\"″]", w["text"])
        for w in m.s.words.values()
    ):
        return min(pens)


def buried_face(m, a, b, y, e):
    """外管末端压入变径符号时，找唯一同轴的实际外端面。"""
    from ink_route import pt

    i = int(abs(a[0] - b[0]) < abs(a[1] - b[1]))
    d = 1 if b[i] > a[i] else -1
    if dist(a, b) > m.span * 0.018:
        return
    found = []
    for k, v in m.v.items():
        if len(v) != 5 or v[0] != v[-1]:
            continue
        box = m.box[k]
        x = box[i + 2 if d > 0 else i]
        if (
            abs(box[i if d > 0 else i + 2] - a[i]) > e
            or not 0 < d * (x - b[i]) < 0.45 * dimensions(box)[i]
        ):
            continue
        if abs(center(box)[1 - i] - a[1 - i]) > e * 0.5 or d * (y[i] - x) < e:
            continue
        faces = [
            dist(p, q)
            for p, q in zip(v, v[1:])
            if abs(p[i] - q[i]) < 0.2 * e
            and abs((p[1 - i] + q[1 - i]) * 0.5 - a[1 - i]) < e * 0.5
        ]
        if len(faces) == 2 and abs(faces[0] - faces[1]) > e and hits(a, v, e):
            found.append((k, pt(i, x, a[1 - i])))
    if len(found) == 1:
        return found[0]
