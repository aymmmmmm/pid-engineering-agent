"""从原笔重建可能遗漏的短弯管、法兰和内嵌直管，保留原始坐标。"""

from math import dist
from compound import trunk_layer, equipment_layer
from runtime import dimensions, center, contains, union
from part_graph import hits
from pen_parts import segment
from sheet import number


def elbow(m, k):
    v = m.v.get(k, [])
    if len(v) != 3 or m.s.paths[k]["fill"] != "none":
        return False
    a, b, c = v
    eps = m.tol * 0.25
    return (
        min(dimensions(m.box[k])) > m.tol * 4
        and all(min(abs(x[i] - b[i]) for i in (0, 1)) < eps for x in (a, c))
        and (trunk_layer(m.s.paths[k]) or not m.s.paths[k].get("layer"))
    )


def split_housings(m):
    """仅剥离接在闭合轮廓上的弯管和共线外管，不改动原笔表。"""
    from sketch import shell, curved

    for k, ids in list(m.groups.items()):
        if not elbow(m, k) or len(ids) < 4 or k not in ids:
            continue
        tail = [
            j
            for j in ids
            if j in m.axes
            and j in m.v
            and any(
                dist(x, y) < m.tol * 0.5
                for x in m.v[j]
                for y in (m.v[k][0], m.v[k][-1])
            )
        ]
        group = [j for j in ids if j != k and j not in tail]
        if not group or not curved(m, group) or not shell(m, group):
            continue
        if not any(
            hits(x, m.v[j], m.tol * 0.5) for x in (m.v[k][0], m.v[k][-1]) for j in group
        ):
            continue
        for j in group:
            m.groups[j] = group
        for j in [k] + tail:
            m.groups[j] = [j]


def flange_pairs(m):
    """对齐一对等宽法兰横线，外管与设备短管须分别落在端面中心。"""
    bars = [
        k
        for k in m.axes
        if k in m.v and len(m.v[k]) == 2 and 3 * m.tol < dist(*m.v[k]) < m.span * 0.024
    ]
    for f in bars:
        if not equipment_layer(m.s.paths[f]):
            continue
        i, t, x, y = m.axes[f]
        a = center(m.box[f])
        for g in bars:
            if not trunk_layer(m.s.paths[g]):
                continue
            j, u, r, s = m.axes[g]
            if (
                i != j
                or max(abs(x - r), abs(y - s)) > m.tol * 0.35
                or not 0.4 * m.tol < abs(u - t) < min(m.tol * 2.5, (y - x) * 0.6)
            ):
                continue
            b = center(m.box[g])
            for k, point, sign, layer in [
                (f, a, t - u, equipment_layer),
                (g, b, u - t, trunk_layer),
            ]:
                if not any(
                    h != k
                    and layer(m.s.paths[h])
                    and m.axes[h][0] != i
                    and h in m.v
                    and any(
                        dist(p, point) < m.tol * 0.35
                        and (q[1 - i] - p[1 - i]) * sign > 0
                        for p, q in [m.v[h], m.v[h][::-1]]
                    )
                    for h in m.axes
                    if len(m.v.get(h, [])) == 2
                ):
                    break
            else:
                yield f, g


def stem(m, k):
    """识别单笔首尾的直段和闭合菱形，分配互不重叠的 PDF 子段。"""
    v = m.v.get(k, [])
    if (
        len(v) != 6
        or m.s.paths[k]["commands"].count("M") != 1
        or m.s.paths[k]["commands"].count("L") != 5
        or m.s.paths[k]["fill"] != "none"
    ):
        return
    for start, points in [(1, v), (5, v[::-1])]:
        a, b, c, d, e, z = points
        i = int(abs(a[1] - b[1]) > abs(a[0] - b[0]))
        if (
            max(abs(p[1 - i] - b[1 - i]) for p in (a, d)) > m.tol * 0.25
            or dist(b, z) > m.tol * 0.25
        ):
            continue
        if (b[i] - a[i]) * (d[i] - b[i]) <= 0 or min(
            dist(a, b), dist(b, d)
        ) < 4 * m.tol:
            continue
        if (
            dist(center(union([[*p, *p] for p in (b, c, d, e)])), center([*b, *d]))
            > m.tol * 0.3
        ):
            continue
        if (c[1 - i] - b[1 - i]) * (e[1 - i] - b[1 - i]) >= -(m.tol**2):
            continue
        if max(abs(p[i] - (b[i] + d[i]) / 2) for p in (c, e)) > m.tol * 0.4:
            continue
        p = m.s.paths[k]
        parts = [number(segment(p, t)["id"]) for t in range(1, 6)]
        return parts.pop(start - 1), a, b, d, parts


def capsule(m, a, b, i, e):
    """由两端圆弧、两条边线和内部字形识别同轴长圆标注。"""
    t = a[1 - i]
    lo, hi = sorted((a[i], b[i]))
    if not 10 * e < hi - lo < m.span * 0.065 or abs(b[1 - i] - t) > e:
        return
    arcs = []
    lines = label_paths(m)
    for k, v in lines.items():
        if len(v) < 9 or "C" not in m.s.paths[k]["commands"]:
            continue
        box = m.box[k]
        if not (
            lo - e <= box[i]
            and box[i + 2] <= hi + e
            and abs(center(box)[1 - i] - t) < e
        ):
            continue
        if abs(v[0][i] - v[-1][i]) < e and (hits(a, v, e) or hits(b, v, e)):
            arcs.append(k)
    if len(arcs) != 2 or not all(
        any(hits(p, lines[k], e) for k in arcs) for p in (a, b)
    ):
        return
    box = union(m.box[k] for k in arcs)
    h = dimensions(box)[1 - i]
    if not 3 * e < h < (hi - lo) * 0.36:
        return
    rails = [
        k
        for k, v in lines.items()
        if len(v) == 2
        and dist(*v) > (hi - lo) * 0.55
        and abs(abs(v[0][1 - i] - t) - h / 2) < e
        and all(
            any(dist(p, q) < e for k2 in arcs for q in (lines[k2][0], lines[k2][-1]))
            for p in v
        )
    ]
    if (
        len(rails) != 2
        or abs(lines[rails[0]][0][1 - i] - lines[rails[1]][0][1 - i]) < h - e
    ):
        return
    glyphs = [
        k
        for k, bx in m.box.items()
        if contains(box, *bx[:2], -e * 0.5)
        and contains(box, *bx[2:], -e * 0.5)
        and max(dimensions(bx)) <= h * 0.88
        and abs(center(bx)[1 - i] - t) < h * 0.35
    ]
    if (
        len(glyphs) >= 4
        and max(center(m.box[k])[i] for k in glyphs)
        - min(center(m.box[k])[i] for k in glyphs)
        > (hi - lo) * 0.25
    ):
        return min(arcs)


def is_frame(m, k):
    """带文字的封闭箭框。框内部的字形不参与外部选路。"""
    v = m.v.get(k, [])
    if len(v) != 6 or dist(v[0], v[-1]) > m.tol * 0.25:
        return False
    b = m.box[k]
    return max(dimensions(b)) > min(dimensions(b)) * 2 and (
        any(contains(b, *center(w["bbox"])) for w in m.texts)
        or sum(
            contains(b, *z[:2], -m.tol * 0.3) and contains(b, *z[2:], -m.tol * 0.3)
            for z in m.box.values()
        )
        >= 2
    )


def label_paths(m):
    """即使标注层未参加几何聚类，也允许从中查圆弧和边框。"""
    from part_graph import boundary

    if not hasattr(m, "label_lines"):
        lines = dict(m.v)
        for j, p in m.s.paths.items():
            if (
                j not in lines
                and "ANNO" in (p.get("layer") or "")
                and not p.get("dash")
            ):
                lines[j] = boundary(p)
        m.label_lines = lines
    return m.label_lines


def instrument(m, a, b, i, e):
    """仪表标注层的表体只有两侧均有接管和法兰原笔才可接入。"""
    from part_graph import boundary
    import re

    lo, hi = sorted((a[i], b[i]))
    t = a[1 - i]
    if not 6 * e < hi - lo < m.span * 0.04:
        return
    if not hasattr(m, "meter_pens"):
        m.meter_pens = {
            k: boundary(p)
            for k, p in m.s.paths.items()
            if "INST" in (p.get("layer") or "") and not p.get("dash")
        }
    rows = {
        k: v
        for k, v in m.meter_pens.items()
        if v
        and lo - e <= m.box[k][i]
        and m.box[k][i + 2] <= hi + e
        and abs(center(m.box[k])[1 - i] - t) < e
    }
    for j, v in rows.items():
        x, y = center(m.box[j])
        if len(v) < 12 or dist(v[0], v[-1]) > e or abs((x, y)[i] - (lo + hi) / 2) > e:
            continue
        radius = dimensions(m.box[j])[i] / 2
        if radius < e * 2 or not all(abs(dist(p, (x, y)) - radius) < e for p in v):
            continue
        if not any(
            contains(m.box[j], *center(w["bbox"]))
            and re.fullmatch("F(E|T|IT|I)", w["text"], re.I)
            for w in m.s.words.values()
        ):
            continue
        bars = [
            k
            for k, u in rows.items()
            if len(u) == 2 and abs(u[0][i] - u[1][i]) < e and dist(*u) > 2 * e
        ]
        pipes = [
            k
            for k, u in rows.items()
            if len(u) == 2 and abs(u[0][1 - i] - u[1][1 - i]) < e and dist(*u) > 2 * e
        ]
        if not all(any(hits(p, rows[k], e) for k in bars) for p in (a, b)):
            continue
        if not all(
            any(
                min(abs(q[i] - x0) for q in rows[k]) < e
                and any(abs(q[i] - end) < 4 * e for q in rows[k])
                for k in pipes
            )
            for x0, end in [(m.box[j][i], lo), (m.box[j][i + 2], hi)]
        ):
            continue
        ids = [j] + bars + pipes
        m.v.supplement.update({k: rows[k] for k in ids})
        return ids


def accessory(m, ids):
    """成对管端、套管和波纹接头可作管段附属件，须有明确的管件图层。"""
    layers = [(m.s.paths[k].get("layer") or "").upper() for k in ids]
    if len(ids) == 2 and all(trunk_layer(m.s.paths[k]) for k in ids):
        return all(k in m.axes for k in ids)
    return (
        any("FITG" in layer or "FITTING" in layer for layer in layers)
        and all(not layer or trunk_layer(m.s.paths[k]) for k, layer in zip(ids, layers))
        and (
            sum(len(m.v[k]) >= 11 for k in ids) >= 2
            or any(
                len(m.v[k]) == 5 and dist(m.v[k][0], m.v[k][-1]) < m.tol for k in ids
            )
        )
    )


def pipe_gap(m, a, b, i, e):
    """仅处理有实接端面或连续接头原笔的管间隔。"""
    t = a[1 - i]
    lo, hi = sorted([a[i], b[i]])
    if hi - lo < 3 * e:
        bars = [
            k
            for k, (j, at, x, y) in m.axes.items()
            if j != i
            and len(m.v.get(k, [])) == 2
            and abs((x + y) / 2 - t) < e
            and y - x > 4 * e
            and min(abs(at - lo), abs(at - hi)) < e * 0.35
            and trunk_layer(m.s.paths[k])
        ]
        if (
            len(bars) == 2
            and abs(m.axes[bars[0]][1] - m.axes[bars[1]][1]) > e
            and abs(dist(*m.v[bars[0]]) - dist(*m.v[bars[1]])) < e
        ):
            return bars
    if hi - lo > 5 * e:
        pens = [
            k
            for k in m.v
            if lo - e <= m.box[k][i]
            and m.box[k][i + 2] <= hi + e
            and max(abs(m.box[k][z] - t) for z in (1 - i, 3 - i)) < 4 * e
        ]
        if not pens or not accessory(m, pens):
            return
        reach = [a]
        for _ in range(len(pens)):
            for k in pens:
                q = m.v[k]
                if any(dist(p, x) < e * 0.4 for p in reach for x in (q[0], q[-1])):
                    reach.extend(x for x in (q[0], q[-1]) if x not in reach)
        if any(dist(p, b) < e * 0.4 for p in reach):
            return pens


def selectable(m, k):
    """未进主管网的开放折线只供选作首笔，不能自动跨过其他断点。"""
    v = m.v.get(k, [])
    if (
        not 3 <= len(v) <= 7
        or m.s.paths[k].get("dash")
        or m.s.paths[k]["fill"] != "none"
    ):
        return False
    if m.s.paths[k].get("layer") and not trunk_layer(m.s.paths[k]):
        return False
    if dist(v[0], v[-1]) < 4 * m.tol or any(
        dist(p, q) < 2 * m.tol or min(abs(p[i] - q[i]) for i in (0, 1)) > m.tol * 0.2
        for p, q in zip(v, v[1:])
    ):
        return False
    return all(
        (abs(a[0] - b[0]) < m.tol) != (abs(b[0] - c[0]) < m.tol)
        for a, b, c in zip(v, v[1:], v[2:])
    ) and len(set(v)) == len(v)


def activate(net, trail):
    """在本次选路的临时管网接入首笔，其他路线与撤销后的图不受影响。"""
    from copy import copy

    if (
        not isinstance(trail, list)
        or not trail
        or type(trail[0]) != int
        or abs(trail[0]) not in net.detached
    ):
        return net
    k = abs(trail[0])
    local = copy(net)
    local.ends = net.ends.copy()
    local.runs = net.runs + [(k, a, b) for a, b in net.detached[k]]
    for a, b in net.detached[k]:
        for x, y in [(a, b), (b, a)]:
            h = net.grid(x)
            local.ends[h] = local.ends.get(h, []) + [(k, x, y)]
    return local


def separate_runs(m):
    """提取由多个 M-L 独立直线组成的管笔。不连接相邻绘制命令之间的空白。"""
    from pen_parts import commands, STRIDE
    from sheet_regions import excluded

    for k, p in m.s.paths.items():
        if (
            p.get("dash")
            or p["fill"] != "none"
            or p.get("layer")
            and not trunk_layer(p)
            or (p.get("strokeWidth") or 0) < m.tol * 0.30
            or p["commands"].count("M") < 2
        ):
            continue
        parts = commands(p["commands"])
        if not 2 <= len(parts) < STRIDE or not all(
            len(u) == 2
            and kind == "L"
            and min(abs(a[i] - u[i]) for i in (0, 1)) < m.tol * 0.3
            for a, kind, u in parts
        ):
            continue
        import re

        if not all(
            len(commands(chunk)) == 1 for chunk in re.findall(r"M[^M]+", p["commands"])
        ):
            continue
        if not any(dist(a, u) > m.span * 0.02 for a, _, u in parts):
            continue
        for idx, (a, _, b) in enumerate(parts, 1):
            if dist(a, b) < m.tol * 3.2:
                continue
            piece = segment(p, idx)
            if excluded(piece["bbox"], m.s.excluded_regions):
                continue
            yield number(piece["id"]), k, idx, a, b


def stepped(m, ids, b):
    """检查有凹角的紧凑直角泵壳，两侧须有同轴外接管。"""
    from navigate import starts
    from corridor import network

    if not 1 <= len(ids) <= 16 or any(j not in m.v for j in ids):
        return False
    w, h = dimensions(b)
    if min(w, h) < 5 * m.tol or max(w, h) > min(w, h) * 3.2:
        return False
    edges = [(a, z) for k in ids for a, z in zip(m.v[k], m.v[k][1:])]
    eps = m.tol * 0.4
    if not 6 <= len(edges) <= 18 or any(
        min(abs(a[i] - z[i]) for i in (0, 1)) > eps for a, z in edges
    ):
        return False
    if not any(
        all(b[i] + eps < x[i] < b[i + 2] - eps for i in (0, 1))
        for a, z in edges
        for x in (a, z)
    ):
        return False
    for j in ids:
        for pt in (m.v[j][0], m.v[j][-1]):
            if (
                not any(hits(pt, [a, z], eps) for a, z in edges if pt not in (a, z))
                and sum(pt in (a, z) for a, z in edges) < 2
            ):
                return False
    ports = starts(network(m), ids, b)
    for i in (0, 1):
        for _, a, x in ports:
            if abs(a[i] - b[i]) > eps or x[i] >= b[i] - eps:
                continue
            if any(
                abs(c[i] - b[i + 2]) < eps
                and y[i] > b[i + 2] + eps
                and abs(c[1 - i] - a[1 - i]) < eps
                for _, c, y in ports
            ):
                return True
    return False


def taper_junctions(net):
    """闭合异径件的两端须同轴且端面不等宽。只有远端中心实接横管才允许转入。"""
    from corridor import axis
    from collections import defaultdict

    m, e = net.m, net.e
    found = defaultdict(list)
    for k, v in m.v.items():
        if (
            len(v) != 5
            or dist(v[0], v[-1]) > e * 0.2
            or max(dimensions(m.box[k])) > m.span * 0.033
        ):
            continue
        for index in (0, 1):
            a, b, c, d = v[:-1][index:] + v[:index]
            i = 1 - axis(a, b)
            if max(abs(a[i] - b[i]), abs(c[i] - d[i])) > e * 0.25:
                continue
            if (a[1 - i] - b[1 - i]) * (c[1 - i] - d[1 - i]) >= 0:
                continue
            if (
                min(dist(a, b), dist(c, d)) <= e
                or abs(dist(a, b) - dist(c, d)) <= m.tol
            ):
                continue
            x, y = [
                tuple((p[j] + q[j]) / 2 for j in (0, 1)) for p, q in ((a, b), (c, d))
            ]
            if abs(x[1 - i] - y[1 - i]) > e * 0.3 or abs(x[i] - y[i]) <= e:
                continue
            for start, end in ((x, y), (y, x)):
                if not any(
                    axis(start, q) == i and (q[i] - start[i]) * (end[i] - start[i]) < 0
                    for j, q in net.contact(start)
                ):
                    continue
                for j, u, w in net.runs:
                    if axis(u, w) == i or not hits(end, [u, w], e * 0.35):
                        continue
                    for q in (u, w):
                        if dist(end, q) > e:
                            found[net.grid(start)].append((start, k, end, j, q))
    return found


def joined_labels(m, marks):
    """核对箭框内的分格，或紧靠箭框背面的空心编号格。"""
    from part_graph import boundary
    from runtime import vertices

    for k, p in m.s.paths.items():
        if k in m.v or p.get("dash") or p["fill"] != "none":
            continue
        a, b = sorted(dimensions(m.box[k]))
        if a < 3 * m.tol or not 2 * a < b < m.span * 0.09:
            continue
        v = boundary(p)
        if len(v) not in (6, 8, 9) or dist(v[0], v[-1]) > m.tol * 0.25:
            continue
        from corridor import tip

        m.v.supplement[k] = v
        mark = tip(m, k)
        if mark:
            marks.append((k, *mark))
        else:
            del m.v.supplement[k]
    for k, i, sign, q in list(marks):
        v = m.v.get(k, [])
        if len(v) not in (6, 8, 9) or dist(v[0], v[-1]) > m.tol * 0.25:
            continue
        box = m.box[k]
        h = dimensions(box)[1 - i]
        if dimensions(box)[i] < 2 * h:
            continue
        if len(v) > 6:
            if any(
                abs(a[i] - b[i]) < m.tol * 0.2
                and abs(a[1 - i] - b[1 - i]) > h * 0.9
                and box[i] + m.tol < a[i] < box[i + 2] - m.tol
                for a, b in zip(v, v[1:])
            ):
                yield (k, i, sign, q), [k]
            continue
        for j, b in m.box.items():
            if j == k or abs(b[i + 2 if sign > 0 else i] - q[i]) > m.tol:
                continue
            if (
                abs(center(b)[1 - i] - q[1 - i]) > m.tol
                or abs(dimensions(b)[1 - i] - h) > 2 * m.tol
                or not 0.65 * h < dimensions(b)[i] < 1.5 * h
            ):
                continue
            path = m.s.paths[j]
            if path["dash"]:
                continue
            pts = [z for vs in vertices(path) for z in vs]
            if len(pts) < 4 or not all(
                any(dist(p, z) < m.tol for z in pts)
                for p in ((b[0], b[1]), (b[0], b[3]), (b[2], b[1]), (b[2], b[3]))
            ):
                continue
            if any(
                min(abs(x - b[0]), abs(x - b[2])) > 2 * m.tol
                and min(abs(y - b[1]), abs(y - b[3])) > 2 * m.tol
                for x, y in pts
            ):
                continue
            if path["fill"] != "none" and len(pts) < 12:
                continue
            pos = list(q)
            pos[i] = b[i if sign > 0 else i + 2] + sign * (dimensions(b)[i] - h) / 2
            yield (k, i, sign, tuple(pos)), [k, j]
