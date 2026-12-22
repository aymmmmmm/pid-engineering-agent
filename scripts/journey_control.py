"""同工具脚本。查遍主体轮廓和可达出口，沿管笔依据端面形状判读。"""

import re
from sketch import matches, curved, save
from ink_view import ink, diagonal
from corridor import network
from journey import apply, spans, check
from runtime import dimensions


def classify(m, row):
    typ, ids, a, b = row
    if typ == "bridge":
        return "bridge"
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


def run(s, g, log):
    m = ink(s)
    net = network(m)
    for k, ids, b in m.shapes():
        w, h = dimensions(b)
        if not curved(m, ids) or not 0.28 < w / h < 3.6:
            continue
        tags = {
            q["text"]
            for q in matches(m, b)
            if re.search(r"(?i)P(?:UMP)?(?:[-— ]*[A-Z]{0,3})?[-— #]*\d", q["text"])
        }
        if not tags and len(ids) < 2:
            continue
        if not net.neighbors(ids, b):
            continue
        op = dict(kind="symbol", item=k, type="pump")
        try:
            stage = save(s, g, op, s.paths)
        except ValueError:
            continue
        if len(tags) == 1:
            try:
                op["tag"] = next(iter(tags))
                stage = save(s, g, op, s.paths)
            except ValueError:
                op.pop("tag")
        paths, _, limited = net.walk(ids, b)
        valid = {}
        for i, path in enumerate(paths):
            kinds = [classify(m, row) for row in spans(path)]
            step = dict(kind="journey", item=k, choice=i, types=kinds)
            try:
                result = apply(s, stage, step, {k: len(paths)})
                route = next(
                    r for r in result["delivery"] if r["order"][0] == s.paths[k]["id"]
                )
                valid[tuple(route["order"]), tuple(route["paths"])] = (result, step)
            except ValueError as exc:
                log.append(dict(attempt=step, error=str(exc)))
        log.append(dict(item=k, routes=len(paths), valid=len(valid), limited=limited))
        if len(valid) == 1 and not limited:
            g, step = next(iter(valid.values()))
            log.extend([op, step])
        elif op.get("tag") or (
            len(ids) >= 2
            and len(net.neighbors(ids, b)) == 1
            and any(j in m.axes or len(m.v[j]) < 7 for j in ids)
            and not any(len(m.v[j]) > 8 and m.v[j][0] == m.v[j][-1] for j in ids)
        ):
            g = stage
            log.append(op)
    return g
