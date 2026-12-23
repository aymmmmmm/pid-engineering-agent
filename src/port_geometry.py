"""从原图相接的边界、端面和填充轮廓确认部件与管口。"""

from collections import defaultdict
from math import dist
from part_graph import hits
from runtime import center, dimensions, union, vertices


def paired_tip(p, i, eps):
    """两块直角三角形共用中线时，检查完整底边及对侧尖点。"""
    rings = vertices(p)
    if len(rings) != 2 or any(len(set(r)) != 3 for r in rings):
        return
    left, right = map(set, rings)
    common = left & right
    if len(common) != 2:
        return
    at = center(p["bbox"])[1 - i]
    if any(abs(q[1 - i] - at) > eps for q in common):
        return
    u, v = left ^ right
    if abs(u[i] - v[i]) > eps or (u[1 - i] - at) * (v[1 - i] - at) >= 0:
        return
    base, tip = sorted(common, key=lambda q: abs(q[i] - u[i]))
    if abs(base[i] - u[i]) < eps and abs(tip[i] - base[i]) > 2 * eps:
        return i, 1 if tip[i] > base[i] else -1, base


def notch(v, i, e):
    """闭合六边形的反向凹口和尖端须同轴，两侧边平行。"""
    if len(v) != 6:
        return
    for k, p in enumerate(v):
        q = v[k - 3]
        a, b = v[k - 1], v[(k + 1) % 6]
        c, d = v[k - 2], v[(k + 2) % 6]
        h = 1 - i
        if abs(q[h] - p[h]) > e or abs(q[i] - p[i]) < abs(a[h] - b[h]):
            continue
        sign = 1 if q[i] > p[i] else -1
        if min((p[i] - a[i]) * sign, (q[i] - c[i]) * sign, abs(a[h] - b[h])) < e:
            continue
        if (
            max(
                abs(a[i] - b[i]),
                abs(c[i] - d[i]),
                abs(a[h] - c[h]),
                abs(b[h] - d[h]),
                abs(a[h] + b[h] - 2 * p[h]),
                abs((q[i] - c[i]) - (p[i] - a[i])),
            )
            < e
        ):
            return i, sign, p


def split_frames(m, e):
    """在分笔箭头的两肩之间查找唯一闭合的正交外框，忽略斜向剖面线。"""
    cells = defaultdict(list)

    def cell(p):
        return tuple(round(x / e) for x in p)

    from part_graph import boundary

    # 标注层只用于核实闭合接续框，不把标注线加入工艺管网。
    candidates = dict(m.v)
    for k, p in m.s.paths.items():
        if (
            k not in candidates
            and "SYMB" in (p.get("layer") or "").upper()
            and not p.get("dash")
        ):
            candidates[k] = boundary(p)
    for k, v in candidates.items():
        if not 2 <= len(v) <= 7 or max(dimensions(m.box[k])) > m.span * 0.09:
            continue
        if any(
            min(abs(p[j] - q[j]) for j in (0, 1)) > e * 0.4 for p, q in zip(v, v[1:])
        ):
            continue
        for line in (v, v[::-1]):
            cells[cell(line[0])].append((k, line))
    for k, vs in candidates.items():
        if len(vs) != 3:
            continue
        a, p, b = vs
        i = int(abs(b[0] - a[0]) > abs(b[1] - a[1]))
        h = 1 - i
        width = abs(b[h] - a[h])
        if (
            not 5 * e < width < m.span * 0.05
            or abs(a[i] - b[i]) > e
            or abs(a[h] + b[h] - 2 * p[h]) > e
        ):
            continue
        sign = 1 if p[i] > a[i] else -1
        if not 0.2 * width < abs(p[i] - a[i]) < width:
            continue
        # 只在箭肩内侧沿连通的原笔前进，不能跨空隙拼接。
        stack = [(a, [], [a])]
        options = []
        for _ in range(40):
            if not stack:
                break
            pos, ids, pts = stack.pop()
            if dist(pos, b) < e:
                box = union(m.box[j] for j in ids)
                tail = box[i if sign > 0 else i + 2]
                if width * 0.5 < abs(tail - a[i]) < 5 * width:
                    inlet = list(center(box))
                    inlet[i] = tail
                    back = [q[h] for q in pts if abs(q[i] - tail) < e]
                    if len(back) < 2:
                        continue
                    inlet[h] = (min(back) + max(back)) / 2
                    if abs(inlet[h] - p[h]) < e * 1.5 and hits(inlet, pts, e):
                        options.append(((k, i, sign, tuple(inlet)), [k] + ids))
                continue
            if len(ids) >= 6:
                continue
            x, y = cell(pos)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j, v in cells.get((x + dx, y + dy), ()):
                        if j in ids or dist(v[0], pos) > e:
                            continue
                        if all(
                            abs(q[h] - p[h]) <= width * 0.5 + e
                            and -e <= (a[i] - q[i]) * sign < 5 * width
                            for q in v
                        ):
                            stack.append((v[-1], ids + [j], pts + v[1:]))
        if not stack and len(options) == 1:
            yield options[0]


def shared_faces(m, marks, i, t, e):
    """只有相邻两件分别画出横贯管轴的端面时，才按共享位置拆开。"""
    faces = []
    for k in marks:
        for a, b in zip(m.v[k], m.v[k][1:]):
            if abs(a[i] - b[i]) > e * 0.3 or (a[1 - i] - t) * (b[1 - i] - t) >= 0:
                continue
            if abs(a[1 - i] + b[1 - i] - 2 * t) > e:
                continue
            box = m.box[k]
            for side in (0, 2):
                if abs(box[i + side] - a[i]) < e:
                    faces.append((k, side, a[i]))
    for k, side, x in faces:
        if side == 0 and any(j != k and r == 2 and abs(x - y) < e for j, r, y in faces):
            if not any(m.box[j][i] + e < x < m.box[j][i + 2] - e for j in marks):
                yield x


def through_segment(v, e):
    """在双端短横线之间确认同一原笔实际画出的连续直管。"""
    if len(v) != 6:
        return
    a, b, c, d, f, g = v
    i = int(abs(c[0] - d[0]) < abs(c[1] - d[1]))
    if abs(c[1 - i] - d[1 - i]) > e * 0.3 or dist(c, d) < e * 4:
        return
    for p, q, x in [(a, b, c), (f, g, d)]:
        if abs(p[i] - q[i]) > e * 0.3 or not hits(x, [p, q], e * 0.3):
            return
        if min(dist(p, x), dist(q, x)) < e or dist(p, q) > dist(c, d):
            return
    return c, d


def nozzle_groups(m, ids):
    """以曲线壳为中心，只吸收两侧接壳且带封口的短管嘴。"""
    if len(ids) < 4:
        return
    cores = {tuple(m.groups.get(j, ())) for j in ids if "C" in m.s.paths[j]["commands"]}
    for core in sorted(cores, key=len, reverse=True):
        if not core or not set(core) <= set(ids):
            continue
        box = union(m.box[j] for j in core)
        if min(dimensions(box)) < 3 * m.tol:
            continue
        added = set()
        for k in set(ids) - set(core):
            group = set(m.groups.get(k, [k]))
            if not group <= set(ids) - set(core) or len(group) > 4:
                continue
            lines = [m.v[j] for j in group]
            if any(len(v) > 4 for v in lines):
                continue
            tips = [
                q
                for v in lines
                for q in (v[0], v[-1])
                if any(hits(q, m.v[h], m.tol * 0.5) for h in core)
            ]
            if not any(dist(a, b) > m.tol for a in tips for b in tips):
                continue
            if not all(
                any(hits(q, m.v[j], m.tol * 0.5) for j in core)
                or any(u is not v and hits(q, u, m.tol * 0.5) for u in lines)
                for v in lines
                for q in (v[0], v[-1])
            ):
                continue
            added.update(group)
        if added and any(
            j not in added
            and j not in core
            and len(m.v[j]) >= 5
            and dist(m.v[j][0], m.v[j][-1]) < m.tol
            for j in ids
        ):
            return sorted(set(core) | added)
