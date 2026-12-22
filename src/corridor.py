"""从指定主体沿原笔端点探索。间隔与跨越只返回证据，类别由调用者判读。"""

from collections import defaultdict, deque
from math import dist
from runtime import center, contains, dimensions, union
from ink_view import diagonal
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
        or max(w, h) > m.span * 0.09
    ):
        return
    filled = m.s.paths[k]["fill"] != "none"
    from field_geometry import segment

    vs = segment(m.s.paths[k]) if filled else m.v.get(k, [])
    if len(vs) < 3 or len(vs) > 16:
        return
    if dist(vs[0], vs[-1]) < m.tol:
        vs = vs[:-1]
    if not filled and (
        len(vs) < 5
        or not hits(pt(i, b[i], center(b)[1 - i]), m.v[k], m.tol)
        and not hits(pt(i, b[i + 2], center(b)[1 - i]), m.v[k], m.tol)
    ):
        return
    for j, p in enumerate(vs):
        for sign in (1, -1):
            t = center(b)[1 - i]
            a, z = vs[j - 1], vs[(j + 1) % len(vs)]
            if dist(p, pt(i, b[i + 2 if sign > 0 else i], t)) > m.tol * 0.55:
                continue
            if min((p[i] - q[i]) * sign for q in (a, z)) < m.tol:
                continue
            if (a[1 - i] - t) * (z[1 - i] - t) >= 0:
                continue
            if not filled and not hits(
                pt(i, b[i if sign > 0 else i + 2], t), m.v[k], m.tol
            ):
                continue
            return i, sign, pt(i, b[i if sign > 0 else i + 2], t)


class Network:
    def __init__(self, m):
        self.m = m
        self.e = m.tol * 0.8
        self.runs = []
        self.ends = defaultdict(list)
        self.exits = []
        self.cache = {}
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
            if k in m.axes:
                i, t, x, y = m.axes[k]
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
                    continue
                pairs = list(zip(v, v[1:]))
            for a, b in pairs:
                if dist(a, b) < m.span * 0.006:
                    continue
                self.runs.append((k, a, b))
                for x, y in [(a, b), (b, a)]:
                    self.ends[self.grid(x)].append((k, x, y))

    def grid(self, p):
        return tuple(round(x / self.e) for x in p)

    def contact(self, p):
        x, y = self.grid(p)
        for i in range(x - 1, x + 2):
            for j in range(y - 1, y + 2):
                for k, a, b in self.ends[i, j]:
                    if dist(a, p) <= self.e:
                        yield k, b

    def neighbors(self, ids, b):
        m = self.m
        return {
            k
            for k, a, c in self.runs
            if k not in ids
            for p in (a, c)
            if contains(b, *p, self.e)
            and any(hits(p, m.v.get(j, []), self.e) for j in ids)
        }

    def gap(self, a, b):
        m = self.m
        i = axis(a, b)
        t = a[1 - i]
        lo, hi = sorted([a[i], b[i]])
        e = self.e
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
        if a[i] > b[i]:
            groups = [(p, y, x) for p, x, y in reversed(groups)]
        return groups

    def step(self, k, a, b):
        i = axis(a, b)
        t = b[1 - i]
        sign = 1 if b[i] > a[i] else -1
        for j, ax, d, q in self.exits:
            if ax == i and d == sign and dist(b, q) < self.e:
                yield ("end", j, (), b, [])
        for j, y in self.contact(b):
            if dist(y, a) > self.e:
                yield ("line", j, y, b, [])
        for j, x, y in self.runs:
            if j == k or axis(x, y) == i:
                continue
            if hits(b, [x, y], self.e) and min(dist(b, q) for q in (x, y)) > self.e:
                for q in (x, y):
                    yield ("line", j, q, b, [])
        if any((y[i] - b[i]) * sign > self.e for j, y in self.contact(b)):
            return
        nexts = []
        for j, x, y in self.runs:
            if axis(x, y) != i or abs(x[1 - i] - t) > self.e:
                continue
            if (y[i] - x[i]) * sign < 0:
                x, y = y, x
            gap = (x[i] - b[i]) * sign
            if self.e < gap < self.m.span * 0.033:
                nexts.append((gap, j, x, y))
        for gap, j, x, y in sorted(nexts)[:2]:
            if gap > min(nexts)[0] + self.e:
                break
            cut = self.gap(b, x)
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
            # 主线中段仅在实接支管端点允许转弯。
            for j, x, y in self.runs:
                if j == k or axis(x, y) == i:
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
