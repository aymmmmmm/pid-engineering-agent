"""与模型共用原笔。枚举水平出口、直行、一次转向及经垂直主管的两次转向。"""

from itertools import product
from ink_route import body, pump_labels, inline, outlet, apply, pt, standalone
from ink_route import outline
from port_contact import nozzle_contacts
from ink_view import ink, section
from runtime import center, dimensions


def anchors(m, b, first, pens=()):
    for k, (i, t, x, y) in m.axes.items():
        if not first and i:
            continue
        if not b[1 - i] - m.tol <= t <= b[3 - i] + m.tol:
            continue
        if not first and abs(center(b)[1 - i] - t) > m.tol:
            continue
        if min(abs(x - b[i + 2]), abs(y - b[i])) <= m.tol:
            yield k
        elif (
            pens
            and k not in pens
            and nozzle_contacts([m.v[z] for z in pens], b, m.axes[k], m.tol)
        ):
            # 与模型工具共用的端点判定，覆盖切向和偏心出口。
            yield k


def paths(m, first, last):
    i, t, a, b = m.axes[first]
    _, u, c, d = m.axes[last]
    if i:
        yield [first, last]
    elif abs(t - u) < m.tol:
        yield [first, last] if first != last else [first]
    else:
        used = set()
        for k, (j, v, x, y) in sorted(m.axes.items(), key=lambda q: q[1][2] - q[1][3]):
            if not j or not min(a, c) < v < max(b, d) or y < min(t, u) or x > max(t, u):
                continue
            if round(v, 2) in used:
                continue
            used.add(round(v, 2))
            yield [first, k, last]


def route(m, axes, root, end, tag):
    legs = [m.axes[k][:2] for k in axes]
    if len(legs) == 2 and legs[0][0] == legs[1][0]:
        legs.pop()
    points = (
        [center(root["bbox"])]
        + [pt(i, u, t) for (i, t), (_, u) in zip(legs, legs[1:])]
        + [center(end["bbox"])]
    )
    ids = []
    types = []
    for j, (i, t) in enumerate(legs):
        a, b = points[j][i], points[j + 1][i]
        cuts, _ = section(m, axes[j])
        for k in sorted(cuts, key=lambda k: abs(cuts[k][0] - a)):
            if not min(a, b) + m.tol < cuts[k][0] < max(a, b) - m.tol:
                continue
            for kind in ("valve", "reducer"):
                try:
                    obj = body(m, k, kind)
                    if obj["id"] in (root["id"], end["id"]):
                        break
                    inline(m, obj, i)
                except ValueError:
                    continue
                ids.append(k)
                types.append(kind)
                break
    return ids, types


def run(s, g, log):
    m = ink(s)
    pumps = []
    ends = []
    shapes = list(m.shapes())
    for k, ids, b in shapes:
        w, h = dimensions(b)
        if w > h * 1.3:
            for sign in [1, -1]:
                try:
                    terminal = body(m, k, "terminal")
                    outlet(m, terminal, 0, sign)
                    ends.append((k, terminal))
                    break
                except ValueError:
                    continue
        for q in pump_labels(m, b).values():
            try:
                pumps.append((k, body(m, k, "pump", q["text"])))
            except ValueError:
                continue
    log.append(dict(inkPumps=len(pumps), inkEnds=len(ends)))
    for k, root in pumps:
        solutions = {}
        tries = 0
        for out, end in ends:
            for first, last in product(
                anchors(m, root["bbox"], True, outline(m, root)),
                anchors(m, end["bbox"], False),
            ):
                for axes in paths(m, first, last):
                    tries += 1
                    if tries > 2000:
                        break
                    ids, types = route(m, axes, root, end, root["tag"])
                    op = dict(
                        kind="ink",
                        tag=root["tag"],
                        bodies=[k, *ids, out],
                        types=types,
                        axes=axes,
                    )
                    try:
                        trial = apply(s, g, op, m.s.paths)
                    except ValueError as exc:
                        if tries <= 4:
                            log.append(dict(tried=op, reason=str(exc)))
                        continue
                    item = next(
                        r for r in trial["delivery"] if r["order"][0] == root["id"]
                    )
                    solutions[tuple(item["order"]), tuple(item["paths"])] = op, trial
        log.append(dict(root=k, attempts=tries, valid=len(solutions)))
        if len(solutions) == 1 and tries <= 2000:
            op, g = next(iter(solutions.values()))
            log.append(op)
        elif not solutions:
            options = []
            for j in anchors(m, root["bbox"], True):
                op = dict(kind="ink_body", item=k, out=j, tag=root["tag"])
                try:
                    options.append((op, standalone(s, g, op, m.s.paths)))
                except ValueError:
                    pass
            if len(options) == 1:
                op, g = options[0]
                log.append(op)
    return g
