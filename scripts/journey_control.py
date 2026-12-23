"""同工具脚本。查遍主体轮廓和可达出口，沿管笔依据端面形状判读。"""

import re
from collections import deque
from itertools import groupby
from math import dist
from navigate import follow, starts
from sketch import ported_outline, matches, curved, save, candidates, stepped
from fragments import groups, supported
from runtime import union
from corridor import axis
from ink_view import ink, diagonal
from corridor import network
from journey import apply, spans, check, meter_box, unequal_faces
from runtime import dimensions


def classify(m, row):
    typ, ids, a, b = row
    if typ == "bridge":
        return "bridge"
    from port_repair import accessory

    if accessory(m, ids):
        return "fitting"
    if any("INST" in (m.s.paths[k].get("layer") or "") for k in ids) and any(
        len(m.v[k]) > 12 for k in ids
    ):
        return "meter"
    if meter_box(m, row):
        return "meter"
    if unequal_faces(m, row) and any(diagonal(m.v[k], m.tol * 0.65) for k in ids):
        return "reducer"
    if any(
        len(m.v[k]) == 4
        and all(
            abs(m.v[k][i][axis(a, b)] - m.v[k][i + 1][axis(a, b)]) < m.tol * 0.4
            for i in (0, 2)
        )
        and abs(m.v[k][1][axis(a, b)] - m.v[k][2][axis(a, b)]) > m.tol
        for k in ids
    ):
        return "valve"
    if len(ids) >= 4 and sum(len(m.v[k]) > 10 for k in ids) >= 2:
        return "expansion_joint"
    if (
        len(ids) >= 3
        and all(k in m.axes for k in ids)
        and not any(diagonal(m.v[k], m.tol * 0.65) for k in ids)
    ):
        return "coupling"
    # 多笔波纹与矩形壳体。斜笔、端面宽差和变径分开判读。
    if any(len(m.v[k]) > 10 for k in ids) and any(len(m.v[k]) == 5 for k in ids):
        return "seal"
    if any(diagonal(m.v[k], m.tol * 0.65) for k in ids):
        if len(ids) == 1:
            try:
                check(m, row, "reducer")
                return "reducer"
            except ValueError:
                pass
        return "valve"
    return "meter"


def alternatives(net, ids, box):
    """逐段枚举同一组管口和分支，另保留整条搜索可达的其他走法。"""
    paths, _, limited = net.walk(ids, box)
    options = [(p, dict(choice=i)) for i, p in enumerate(paths)]
    pending = deque([[k] for k, a, b in starts(net, ids, box)])
    for _ in range(128):
        if not pending:
            break
        trail = pending.popleft()
        try:
            path, moves = follow(net, trail)
        except ValueError:
            continue
        if path[-1][0] == "end":
            options.append((path, dict(trail=trail)))
        else:
            pending.extend(trail + [k] for k in sorted(moves))
    return options, len(paths), limited or bool(pending)


def run(s, g, log, support=None):
    m = ink(s)
    net = network(m)
    seen = set()
    for k, ids, b in candidates(m):
        full = groups(m).get(k, ids)
        expand = len(full) > len(ids)
        if expand:
            ids = full
            b = union(m.box[j] for j in full)
        if tuple(ids) in seen:
            continue
        seen.add(tuple(ids))
        w, h = dimensions(b)
        angular = stepped(m, ids, b) or ported_outline(m, ids, b)
        if (
            not (angular or curved(m, ids) or supported(m, ids, b))
            or not 0.2 < w / h < 5
        ):
            continue
        tags = {
            q["text"]
            for q in matches(m, b)
            if re.search(r"(?i)P(?:UMP)?(?:[-— ]*[A-Z]{0,3}[.]?)?[-— #]*\d", q["text"])
        }
        if not tags and not angular and (len(ids) < 2 or not curved(m, ids)):
            continue
        if not net.neighbors(ids, b):
            continue
        op = dict(kind="symbol", item=k, type="pump", expand=expand or angular)
        try:
            stage = save(s, g, op, s.paths)
        except ValueError:
            continue
        specific = {tag for tag in tags if not re.fullmatch(r"(?i)PUMP[ #]*\d+", tag)}
        if len(specific) == 1:
            tags = specific
        if support and len(tags) > 1:
            shared = {t for t in tags if t.upper() in support}
            if len(shared) == 1:
                tags = shared
                log.append(
                    dict(
                        item=k,
                        crossPageTag=next(iter(shared)),
                        pages=support[next(iter(shared)).upper()],
                    )
                )
        if len(tags) == 1:
            try:
                op["tag"] = next(iter(tags))
                stage = save(s, g, op, s.paths)
            except ValueError:
                op.pop("tag")
        options, count, limited = alternatives(net, ids, b)
        valid = {}
        for path, selection in options:
            kinds = [classify(m, row) for row in spans(path)]
            step = dict(kind="journey", item=k, types=kinds, **selection)
            try:
                result = apply(
                    s, stage, step, {k: count}, {tuple(selection.get("trail", ()))}
                )
                route = next(
                    r for r in result["delivery"] if r["order"][0] == s.paths[k]["id"]
                )
                key = (
                    tuple(route["order"]),
                    tuple(j for j, _ in groupby(route["paths"])),
                )
                valid[key] = (result, step, path)
            except ValueError as exc:
                log.append(dict(attempt=step, error=str(exc)))
        log.append(
            dict(
                item=k,
                routes=count,
                stepwise=len(options) - count,
                valid=len(valid),
                limited=limited,
                orders=[list(a) for a, b in valid],
            )
        )
        if len(valid) > 1:

            def turns(entry):
                directions = [axis(a, b) for t, z, a, b in entry[2] if t == "line"]
                changes = sum(i != j for i, j in zip(directions, directions[1:]))
                length = sum(dist(a, b) for _, _, a, b in entry[2])
                return changes, round(length, 3)

            least = min(map(turns, valid.values()))
            valid = {k: v for k, v in valid.items() if turns(v) == least}
        if len(valid) == 1 and not limited:
            g, step, _ = next(iter(valid.values()))
            log.extend([op, step])
        elif (
            angular
            or op.get("tag")
            or (
                len(ids) >= 2
                and len(net.neighbors(ids, b)) == 1
                and any(j in m.axes or len(m.v[j]) < 7 for j in ids)
                and not any(len(m.v[j]) > 8 and m.v[j][0] == m.v[j][-1] for j in ids)
            )
        ):
            g = stage
            log.append(op)
    return standalone_ports(s, g, log)


def standalone_ports(s, g, log):
    """对无路线的脚本主体穷举实接直管。仅在唯一可试装且原笔归属不变时保留。"""
    from ink_route import standalone, body, outline, pt, hits
    from sheet import number

    m = ink(s)
    for obj in list(g["objects"]):
        if (
            obj["kind"] != "pump"
            or obj.get("ports")
            or not obj["tag"]
            or not obj.get("sketch")
        ):
            continue
        item = number(obj["id"])
        try:
            shape = body(m, item, "pump", obj["tag"])
        except ValueError:
            continue
        if set(shape["paths"]) != set(obj["paths"]):
            continue
        pens = outline(m, shape)
        box = shape["bbox"]
        valid = {}
        for j, (i, t, x, y) in m.axes.items():
            if j in pens or not any(
                abs(u - a) < m.tol
                and any(hits(pt(i, a, t), m.v[z], m.tol) for z in pens)
                for a, u in [(box[i], y), (box[i + 2], x)]
            ):
                continue
            try:
                valid[j] = standalone(
                    s,
                    dict(objects=[o for o in g["objects"] if o["id"] != obj["id"]]),
                    dict(item=item, tag=obj["tag"], out=j),
                    s.paths,
                )
            except ValueError:
                continue
        log.append(dict(item=item, outletOptions=sorted(valid)))
        if len(valid) == 1:
            g = next(iter(valid.values()))
    return g
