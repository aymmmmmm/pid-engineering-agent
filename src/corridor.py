"""从指定主体沿原笔端点探索。间隔与跨越只返回证据，类别由调用者判读。"""

from compound import trunk_layer
from collections import defaultdict, deque
from math import dist
from runtime import center, contains, dimensions, union
from ink_view import diagonal
from port_geometry import paired_tip, notch, split_frames, shared_faces, through_segment
from ink_route import pt
from part_graph import hits


def axis(a, b):
    return int(abs(a[0] - b[0]) < abs(a[1] - b[1]))


def tip(m, k):
    """只取边界上两条斜边的共同尖端和反侧的接入点。"""
    b = m.box[k]
    w, h = dimensions(b)
    i = int(w < h)
    if (
        min(w, h) < m.tol * 2
        or max(w, h) < min(w, h) * 1.15
        and len(m.v.get(k, [])) < 7
        or max(w, h) > m.span * 0.09
    ):
        return
    filled = m.s.paths[k]["fill"] != "none"
    from field_geometry import segment

    vs = segment(m.s.paths[k]) if filled else m.v.get(k, [])
    if filled and not vs:
        return paired_tip(m.s.paths[k], i, m.tol * 0.45)
    if len(vs) < 3 or len(vs) > 16:
        return
    if dist(vs[0], vs[-1]) < m.tol:
        vs = vs[:-1]
    if not filled and len(vs) == 6:
        mark = notch(vs, i, m.tol * 0.5)
        if mark:
            return mark
    if not filled and (
        len(vs) < 5
        or not hits(pt(i, b[i], center(b)[1 - i]), m.v[k], m.tol)
        and not hits(pt(i, b[i + 2], center(b)[1 - i]), m.v[k], m.tol)
    ):
        return
    for i in [i, 1 - i] if max(w, h) < 1.15 * min(w, h) else [i]:
        for j, p in enumerate(vs):
            for sign in (1, -1):
                t = center(b)[1 - i]
                a, z = vs[j - 1], vs[(j + 1) % len(vs)]
                if dist(p, pt(i, b[i + 2 if sign > 0 else i], t)) > m.tol * 0.55:
                    continue
                if min((p[i] - q[i]) * sign for q in (a, z)) < m.tol:
                    continue
                if (
                    min(abs(a[1 - i] - t), abs(z[1 - i] - t)) < m.tol * 0.5
                    or (a[1 - i] - t) * (z[1 - i] - t) >= 0
                ):
                    continue
                if not filled and not hits(
                    pt(i, b[i if sign > 0 else i + 2], t), m.v[k], m.tol
                ):
                    continue
                return i, sign, pt(i, b[i if sign > 0 else i + 2], t)


def band_axes(m, e):
    """主管叠画时在实接的垂直管端切换原笔，防止同一路段重复经过。"""
    axes = {k: m.axes[k] for k in m.bands if k in m.axes}
    result = {}
    for k, (i, t, a, b) in axes.items():
        for j, (axis_j, u, x, y) in axes.items():
            if k == j or i != axis_j or abs(t - u) > e:
                continue
            for pos, edge in [(0, y), (1, x)]:
                if not a + e < edge < b - e or (x >= a if not pos else y <= b):
                    continue
                if not any(
                    h != i
                    and abs(c - edge) <= e
                    and min(abs(t - start), abs(t - r)) <= e
                    for h, c, start, r in axes.values()
                ):
                    continue
                if pos:
                    b = edge
                else:
                    a = edge
        result[k] = (i, t, a, b)
    return result


def outlet_frames(m, e):
    """双侧平行线及两端同向折角组成的接续框，返回接入凹角和全部笔号。"""
    from compound import discharge_marks

    yield from discharge_marks(m, e)
    yield from split_frames(m, e)
    sides = defaultdict(list)
    for k, (i, t, x, y) in m.axes.items():
        if y - x < m.span * 0.12:
            sides[i, round(x / e), round(y / e)].append((k, t, x, y))
    elbows = defaultdict(list)
    for k, v in m.v.items():
        if len(v) != 3:
            continue
        a, b, c = v
        i = axis(a, c)
        if abs(a[1 - i] - c[1 - i]) > e or abs(b[i] - (a[i] + c[i]) / 2) > e:
            continue
        if min(abs(a[i] - c[i]), abs(b[1 - i] - a[1 - i])) < e:
            continue
        elbows[1 - i, round(a[1 - i] / e)].append((k, a, b, c))
    for (i, lo, hi), rows in sides.items():
        for j, t, x, y in rows:
            for h, u, _, _ in rows:
                if not 2 * e < u - t < y - x:
                    continue

                def ends(cell):
                    for cellid in range(cell - 1, cell + 2):
                        for k, a, b, c in elbows[i, cellid]:
                            if (
                                max(
                                    abs(min(a[1 - i], c[1 - i]) - t),
                                    abs(max(a[1 - i], c[1 - i]) - u),
                                )
                                < e
                            ):
                                yield k, b

                for a, p in ends(lo):
                    for b, q in ends(hi):
                        if (p[i] - x) * (q[i] - y) <= 0 or abs(p[i] - x - q[i] + y) > e:
                            continue
                        forward = p[i] > x
                        yield (
                            (
                                b if forward else a,
                                i,
                                1 if forward else -1,
                                p if forward else q,
                            ),
                            sorted([a, b, j, h]),
                        )


class Network:
    def __init__(self, m):
        from port_repair import elbow, flange_pairs, stem, selectable

        self.m = m
        self.recovered = {}
        self.detached = {}
        self.bends = set()
        self.flange = dict(flange_pairs(m))
        self.stems = []
        self.e = m.tol * 0.8
        self.runs = []
        self.ends = defaultdict(list)
        self.exits = []
        self.cache = {}
        self.arrow_extensions = {}
        for k, p in m.s.paths.items():
            if p.get("dash"):
                continue
            if (
                k not in m.axes
                and (k in m.v or p["fill"] != "none")
                and min(dimensions(m.box[k])) > self.e
            ):
                mark = tip(m, k)
                if mark:
                    self.exits.append((k, *mark))
        self.frames = {}
        from port_repair import joined_labels

        for mark, ids in joined_labels(m, self.exits):
            self.frames[mark[0]] = ids
            if mark not in self.exits:
                self.exits.append(mark)
        for mark, ids in outlet_frames(m, self.e):
            self.exits.append(mark)
            self.frames[mark[0]] = ids
        from port_repair import is_frame

        for k, i, d, q in self.exits:
            if k not in self.frames and is_frame(m, k):
                self.frames[k] = [k]
        markers = [
            (j, i, sign, q)
            for j, i, sign, q in self.exits
            if j not in self.frames and m.s.paths[j]["fill"] != "none"
        ]
        self.band_axes = band_axes(m, self.e)
        paired = set()
        rails = {k for ids in self.frames.values() for k in ids}
        for k, p in m.s.paths.items():
            if p.get("dash") or k in rails:
                continue
            v = m.v.get(k, [])
            if (
                len(v) == 2
                and trunk_layer(p)
                and (p.get("layer") or "").upper().endswith("PIPE")
                and min(dimensions(m.box[k])) > self.e * 6
                and abs(dimensions(m.box[k])[0] - dimensions(m.box[k])[1]) < self.e
            ):
                self.runs.append((k, *v))
                self.recovered[k] = dict(parent=k, kind="斜接管")
                for a, b in [v, v[::-1]]:
                    self.ends[self.grid(a)].append((k, a, b))
                continue
            joined = stem(m, k)
            if joined:
                j, a, b, d, ids = joined
                self.stems.append((b, d, ids))
                self.runs.append((j, a, b))
                self.recovered[j] = dict(parent=k, kind="同笔直管")
                for x, y in [(a, b), (b, a)]:
                    self.ends[self.grid(x)].append((j, x, y))
                continue
            through = through_segment(m.v.get(k, []), self.e)
            if through:
                pairs = [through]
            elif k in m.axes:
                i, t, x, y = self.band_axes.get(k, m.axes[k])
                if k in m.bands:
                    if (i, t, x, y) in paired:
                        continue
                    paired.add((i, t, x, y))
                pairs = [(pt(i, x, t), pt(i, y, t))]
            else:
                v = m.v.get(k, [])
                if (
                    not 3 <= len(v) <= 8
                    or diagonal(v, self.e * 0.45)
                    or dist(v[0], v[-1]) < self.e
                ):
                    continue
                if max(dimensions(m.box[k])) < m.span * 0.026:
                    if not selectable(m, k):
                        continue
                    self.recovered[k] = dict(
                        parent=k, kind="短弯管" if elbow(m, k) else "局部折管"
                    )
                    self.detached[k] = list(zip(v, v[1:]))
                    continue
                pairs = list(zip(v, v[1:]))
                if selectable(m, k):
                    self.bends.add(k)
            for a, b in pairs:
                trunk = (
                    trunk_layer(p)
                    and (p.get("strokeWidth") or 0) >= m.tol
                    and dist(a, b) > self.e * 2.2
                )
                if (
                    dist(a, b) < m.span * 0.006
                    and not trunk
                    and k not in self.recovered
                ):
                    if k not in m.axes or dist(a, b) < m.tol * 3.2:
                        continue
                    if (
                        p.get("layer")
                        and (p.get("strokeWidth") or 0) < m.tol
                        and "PRIM" not in p["layer"]
                    ):
                        continue
                # 部分制图把直笔画到实心箭头内部，箭尖才是转弯或汇流点。
                i = axis(a, b)
                for j, ax, d, q in markers:
                    if i != ax or abs(q[1 - i] - a[1 - i]) > self.e:
                        continue
                    u, v = (a, b) if d * (b[i] - a[i]) > 0 else (b, a)
                    tip_at = m.box[j][i + 2 if d > 0 else i]
                    if (
                        d * (q[i] - u[i]) > self.e
                        and d * (v[i] - q[i]) >= -self.e
                        and d * (tip_at - v[i]) > self.e
                    ):
                        end = pt(i, tip_at, a[1 - i])
                        self.arrow_extensions[k] = (j, d, end)
                        a, b = (u, end) if u == a else (end, u)
                        break
                self.runs.append((k, a, b))
                for x, y in [(a, b), (b, a)]:
                    self.ends[self.grid(x)].append((k, x, y))

        from port_repair import separate_runs

        for j, k, index, a, b in separate_runs(m):
            self.runs.append((j, a, b))
            self.recovered[j] = dict(parent=k, command=index, kind="独立子路径")
            for x, y in [(a, b), (b, a)]:
                self.ends[self.grid(x)].append((j, x, y))

        from port_repair import taper_junctions

        self.tapers = taper_junctions(self)

    def grid(self, p):
        return tuple(round(x / self.e) for x in p)

    def contact(self, p):
        x, y = self.grid(p)
        for i in range(x - 1, x + 2):
            for j in range(y - 1, y + 2):
                for k, a, b in self.ends[i, j]:
                    if dist(a, p) <= self.e:
                        yield k, b

    def port_segments(self):
        yield from self.runs
        for k, pairs in self.detached.items():
            for a, b in (pairs[0], pairs[-1]):
                yield k, a, b

    def neighbors(self, ids, b):
        m = self.m
        return {
            k
            for k, a, c in self.port_segments()
            if k not in ids
            for p in (a, c)
            if contains(b, *p, self.e)
            and any(hits(p, m.v.get(j, []), self.e) for j in ids)
        }

    def enclosed(self, a, b):
        """检查包围管轴的两端面，包括分笔绘制的接头和阀。"""
        i = axis(a, b)
        t = a[1 - i]
        lo, hi = sorted([a[i], b[i]])
        e = self.e
        m = self.m
        bars = [
            k
            for k, (j, c, x, y) in m.axes.items()
            if j != i
            and x < t - e
            and y > t + e
            and abs((x + y) * 0.5 - t) < e
            and min(abs(c - lo), abs(c - hi)) < e
        ]
        pair = []
        for x in (lo, hi):
            ends = [k for k in bars if abs(m.axes[k][1] - x) < e]
            if not ends:
                return []
            pair.append(min(ends))
        if pair[0] == pair[1]:
            return []
        h = max(dimensions(m.box[k])[1 - i] for k in pair)
        if h > min(m.span * 0.032, dist(a, b) * 2.6):
            return []
        pens = [
            k
            for k, v in m.v.items()
            if m.box[k][i] >= lo - e * 2.2
            and m.box[k][i + 2] <= hi + e * 2.2
            and max(abs(t - m.box[k][q]) for q in (1 - i, 3 - i)) < h * 0.85
        ]
        if len(pens) > 40 or not set(pair) <= set(pens):
            return []
        rails = [k for k in pens if m.box[k][i + 2] - m.box[k][i] > (hi - lo) * 0.45]
        if not rails and not any(len(m.v[k]) > 10 for k in pens):
            return []
        return [(sorted(pens), a, b)]

    def gap(self, a, b):
        m = self.m
        i = axis(a, b)
        t = a[1 - i]
        lo, hi = sorted([a[i], b[i]])
        e = self.e
        for p, q, ids in self.stems:
            if min(max(dist(a, p), dist(b, q)), max(dist(a, q), dist(b, p))) < e:
                faces = [
                    j
                    for j in m.axes
                    if j in m.v
                    and axis(*m.v[j]) != i
                    and any(dist(center(m.box[j]), x) < e for x in (p, q))
                    and abs(
                        dist(*m.v[j]) - dimensions(union(m.box[h] for h in ids))[1 - i]
                    )
                    < e
                ]
                return [(ids + faces, a, b)]
        marks = []
        bars = []
        for k, v in m.v.items():
            box = m.box[k]
            if (
                box[i] < lo - e
                or box[i + 2] > hi + e
                or box[1 - i] > t + e
                or box[3 - i] < t - e
            ):
                continue
            if max(abs(box[j] - t) for j in (1 - i, 3 - i)) > min(
                m.span * 0.019, dist(a, b) * 1.7
            ):
                continue
            if dimensions(box)[1 - i] < e:
                continue
            if k in m.axes and m.axes[k][0] != i:
                if abs(center(box)[1 - i] - t) < e:
                    bars.append(k)
            elif k not in m.axes:
                marks.append(k)
        cuts = [lo, hi]
        for x in shared_faces(m, marks, i, t, e):
            if all(abs(x - c) > e for c in cuts):
                cuts.append(x)
        for k in bars:
            x = center(m.box[k])[i]
            if min(abs(x - c) for c in cuts) > e and any(
                abs(center(m.box[j])[i] - x) < e for j in bars if j != k
            ):
                cuts.append(x)
        cuts.sort()
        groups = []
        for left, right in zip(cuts, cuts[1:]):
            pens = [
                k
                for k in marks
                if left - e <= m.box[k][i] and m.box[k][i + 2] <= right + e
            ]
            if not pens:
                return []
            sides = []
            for x in (left, right):
                choices = sorted(k for k in bars if abs(center(m.box[k])[i] - x) < e)
                if choices:
                    sides.append(choices[-1] if x == left else choices[0])
            box = union(m.box[k] for k in pens + sides)
            if abs(box[i] - left) > e or abs(box[i + 2] - right) > e:
                return []
            if not box[1 - i] < t < box[3 - i]:
                return []
            if not all(
                any(hits(pt(i, x, t), m.v[k], e) for k in pens + sides)
                for x in (left, right)
            ):
                return []
            # 保留间隔内部的短部件，排除穿越的长线。
            inside = [
                k
                for k, q in m.box.items()
                if k in m.v
                and k not in bars
                and contains(box, *q[:2], e * 0.2)
                and contains(box, *q[2:], e * 0.2)
            ]
            ids = list(dict.fromkeys(pens + sides + inside))
            if len(ids) > 40:
                return []
            groups.append((ids, pt(i, left, t), pt(i, right, t)))
        from compound import combine

        groups = combine(m, groups, i, e)
        if a[i] > b[i]:
            groups = [(p, y, x) for p, x, y in reversed(groups)]
        return groups

    def step(self, k, a, b):
        i = axis(a, b)
        t = b[1 - i]
        sign = 1 if b[i] > a[i] else -1
        for j, ax, d, q in self.exits:
            if (
                ax == i
                and d == sign
                and (
                    dist(b, q) < self.e
                    or (
                        j in self.frames
                        and abs(b[i] - q[i]) < self.e
                        and abs(b[1 - i] - q[1 - i])
                        < dimensions(self.m.box[j])[1 - i] * 0.1
                        and any(
                            hits(b, self.m.v.get(h, []), self.e * 0.2)
                            for h in self.frames[j]
                        )
                    )
                )
                and k not in self.arrow_extensions
            ):
                yield ("end", j, (), b, [])
                if j in self.frames:
                    return
        # 管线若只延伸至实心箭尖且没有后续实接管，可在此结束。
        if k in self.arrow_extensions:
            j, d, end = self.arrow_extensions[k]
            if (
                d == sign
                and dist(b, end) < self.e
                and not any(h != k for h, _ in self.contact(b))
                and not any(
                    h != k and axis(x, y) != i and hits(b, [x, y], self.e)
                    for h, x, y in self.runs
                )
            ):
                yield ("end", j, (), b, [])
        for j, y in self.contact(b):
            if dist(y, a) > self.e:
                yield ("line", j, y, b, [])
        for j, x, y in self.runs:
            if j == k or (axis(x, y) == i and k not in self.recovered):
                continue
            if hits(b, [x, y], self.e) and min(dist(b, q) for q in (x, y)) > self.e:
                for q in (x, y):
                    yield ("line", j, q, b, [])
        if any((y[i] - b[i]) * sign > self.e for j, y in self.contact(b)):
            return
        for start, pen, end, run, q in self.tapers.get(self.grid(b), []):
            if (
                dist(start, b) < self.e
                and axis(b, end) == i
                and (end[i] - b[i]) * sign > self.e
                and run != k
            ):
                yield ("line", run, q, end, [([pen], b, end)])
        from port_repair import capsule

        # 标注中的文字也可能由直笔组成，先核实外框再查最近的直笔。
        for j, x, y in self.runs:
            if axis(x, y) != i or abs(x[1 - i] - t) > self.e:
                continue
            if (y[i] - x[i]) * sign < 0:
                x, y = y, x
            if not 10 * self.e < (x[i] - b[i]) * sign < self.m.span * 0.065:
                continue
            label = capsule(self.m, b, x, i, self.e)
            if label:
                yield ("line", j, y, x, [([], b, x, label)])
                return
        nexts = []
        for j, x, y in self.runs:
            if axis(x, y) != i or abs(x[1 - i] - t) > self.e:
                continue
            if (y[i] - x[i]) * sign < 0:
                x, y = y, x
            gap = (x[i] - b[i]) * sign
            if self.e < gap < self.m.span * 0.065:
                nexts.append((gap, j, x, y))
        if k in self.band_axes and any(j in self.band_axes for _, j, _, _ in nexts):
            nexts = [row for row in nexts if row[1] in self.band_axes]
        for gap, j, x, y in sorted(nexts)[:2]:
            if gap > min(nexts)[0] + self.e:
                break
            from compound import line_label

            label = line_label(self.m, b, x, i, self.e)
            if label:
                yield ("line", j, y, x, [([], b, x, label)])
                continue
            if gap >= self.m.span * 0.033:
                continue
            from port_repair import instrument, pipe_gap

            meter = instrument(self.m, b, x, i, self.e)
            cut = [(meter, b, x)] if meter else (self.gap(b, x) or self.enclosed(b, x))
            if not cut:
                extra = pipe_gap(self.m, b, x, i, self.e)
                if extra:
                    cut = [(extra, b, x)]
            if not cut and j not in self.band_axes:
                from compound import buried_face

                overlap = buried_face(self.m, b, x, y, self.e)
                if overlap:
                    pen, x = overlap
                    cut = [([pen], b, x)]
            if cut:
                yield ("line", j, y, x, cut)
            elif gap < self.m.span * 0.012:
                bridges = [
                    h
                    for h, u, v in self.runs
                    if axis(u, v) != i
                    and min(b[i], x[i]) + self.e < u[i] < max(b[i], x[i]) - self.e
                    and min(u[1 - i], v[1 - i]) + self.e
                    < t
                    < max(u[1 - i], v[1 - i]) - self.e
                ]
                if len(bridges) == 1:
                    yield ("line", j, y, x, [([], b, x, bridges[0])])

    def walk(self, ids, b):
        key = tuple(ids)
        if key in self.cache:
            return self.cache[key]
        m = self.m
        near = self.neighbors(ids, b)
        queue = deque()
        for k, a, c in self.runs:
            if k not in near:
                continue
            for p, q in [(a, c), (c, a)]:
                if (
                    contains(b, *p, self.e)
                    and not contains(b, *q, self.e)
                    and any(hits(p, m.v.get(j, []), self.e) for j in ids)
                ):
                    queue.append((k, p, q, []))
        longest = []
        outcomes = []
        tries = 0
        while queue and tries < 1200 and len(outcomes) < 12:
            k, a, end, history = queue.popleft()
            tries += 1
            if len(history) > 68:
                continue
            if any(
                r[0] == "line"
                and (r[1] == k and r[2] == end or dist(end, r[2]) <= self.e)
                for r in history
            ):
                continue
            i = axis(a, end)
            if (
                k in self.arrow_extensions
                and self.arrow_extensions[k][1] * (end[i] - a[i]) < 0
            ):
                continue
            # 主线中段仅在实接支管端点允许转弯。
            for j, x, y in self.runs:
                if (
                    j == k
                    or axis(x, y) == i
                    or k in self.band_axes
                    and j not in self.band_axes
                ):
                    continue
                for p, q in [(x, y), (y, x)]:
                    if min(dist(a, p), dist(end, p)) > self.e and hits(
                        p, [a, end], self.e
                    ):
                        queue.append((j, p, q, history + [("line", k, a, p)]))
            path = history + [("line", k, a, end)]
            if len(path) > len(longest):
                longest = path
            for typ, j, y, x, gaps in self.step(k, a, end):
                if j in ids or j == k and axis(a, end) == axis(x, y):
                    continue
                if typ == "end":
                    if not any(o[-1][1] == j and o[:-1] == path for o in outcomes):
                        outcomes.append(path + [("end", j, end, end)])
                    continue
                extra = [
                    ("gap", z[0], z[1], z[2]) if z[0] else ("bridge", z[3], z[1], z[2])
                    for z in gaps
                ]
                queue.append((j, x, y, path + extra))
        self.cache[key] = outcomes, longest, bool(queue)
        return self.cache[key]


def network(m):
    if not hasattr(m, "network"):
        m.network = Network(m)
    return m.network
