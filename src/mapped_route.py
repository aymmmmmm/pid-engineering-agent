"""按读图者选定的原笔顺序复算实接管口、折点和流向。"""

from math import dist
from commit_raw import require
from line_map import axis, board
from outline_objects import entity
from part_graph import hits
from runtime import union


def position(v, p, eps):
    d = 0
    for a, b in zip(v, v[1:]):
        if hits(p, [a, b], eps):
            return d + min(dist(a, b), dist(p, a))
        d += dist(a, b)
    raise ValueError("接点不在原笔上")


def run(m, i, a, b):
    v = m.lines[i]
    eps = m.eps
    if position(v, a, eps) > position(v, b, eps):
        v = v[::-1]
    lo, hi = position(v, a, eps), position(v, b, eps)
    require(hi - lo > eps, f"原笔 {i} 没有有效长度")
    points = (
        [a] + [p for p in v[1:-1] if lo + eps < position(v, p, eps) < hi - eps] + [b]
    )
    arrows = []
    for k, mid, tip in m.markers[i]:
        x, y = position(v, mid, eps), position(v, tip, eps)
        if min(x, y) >= lo - eps and max(x, y) <= hi + eps:
            require(y > x, f"原笔 {i} 逆箭头，检查支路方向")
            arrows.append(k)
    return points, arrows


def fitting(m, a, b, pens):
    i = axis(a, b)

    def width(pt):
        faces = [
            dist(*v)
            for j in pens
            if len(v := m.ink[j]) == 2
            and abs(v[0][i] - v[1][i]) < m.eps
            and hits(pt, v, m.eps)
        ]
        require(
            faces,
            f"{[round(x, 1) for x in pt]} 处没有与管线垂直的端面笔，核对中间件选笔",
        )
        return max(faces)

    left, right = width(a), width(b)
    return (
        "valve"
        if abs(left - right) <= max(m.eps, max(left, right) * 0.12)
        else "reducer"
    )


def materialize(s, op):
    m = board(s)
    ids = op["lines"]
    via = op.get("via")
    require(
        isinstance(via, list) and all(isinstance(t, str) for t in via),
        "via 按走向列出非 touch 判断",
    )
    require(len(ids) >= 2 and len(set(ids)) == len(ids), "需两根以上不重复的管笔")
    first, last = ids[0], ids[-1]
    require(
        first in m.blocks and last in m.outlets,
        "首笔应接已核位号的主体，末笔须接 TO 框",
    )
    start, end = m.blocks[first], m.outlets[last]
    label = start["label"]
    require(op["tag"] == label["text"], "位号与该端附近标注不符")

    def port(i, p, direction):
        return dict(source=s.paths[i]["id"], point=list(p), direction=direction)

    def make(keys, kind, ports, tag=""):
        obj = entity(s.paths[keys[0]], kind, tag)
        obj.update(
            paths=[s.paths[k]["id"] for k in keys],
            bbox=union(s.paths[k]["bbox"] for k in keys),
            source="Agent",
            ports=ports,
        )
        return obj

    pump = make(start["body"], "pump", [port(first, start["at"], "out")], op["tag"])
    if label.get("source") == "PDF text":
        pump["words"] = [label["id"]]
    else:
        pump["evidence"]["labels"] = [dict(label, field="run")]
    objects = [pump]
    assumptions = []
    flow = {}
    edges = []
    a = start["at"]
    n = 0

    def edge(i, x, y, marked=False):
        edges.append(
            dict(
                id=s.paths[i]["id"],
                a=list(x),
                b=list(y),
                flow=True,
                inferred=not marked,
            )
        )

    for index, i in enumerate(ids):
        if i != last:
            j = ids[index + 1]
            require(
                j in m.joins[i],
                f"{i} 和 {j} 无实接或可核对的间隔，请核对 pairs 中的邻笔",
            )
            b, c, kind, pens = m.joins[i][j]
        else:
            b = end["at"]
        points, arrows = run(m, i, a, b)
        if arrows:
            flow[str(i)] = arrows
        for x, y in zip(points, points[1:]):
            edge(i, x, y, bool(arrows))
        if i == last:
            break
        a = c
        if kind == "touch":
            continue
        require(n < len(via), f"{i}-{j} 的 {kind} 缺少判断")
        decision = via[n]
        n += 1
        if kind == "faces":
            require(
                decision == fitting(m, b, c, pens), f"{i}-{j} 核对两端面宽度及阀内斜线"
            )
            obj = make(pens, decision, [port(i, b, "in"), port(j, c, "out")])
            obj.update(form="inline")
            obj["evidence"]["faces"] = [list(b), list(c)]
            objects.append(obj)
            continue
        require(
            decision == {"break": "bridge", "bars": "joint", "X": "merge"}[kind],
            f"{i}-{j} 是 {kind}，请重新核对图形",
        )
        if kind == "X":
            # 交叉处无圆点。只记录两端均有来管且出口有箭头的汇管假设。
            require(
                j == last
                and m.markers[j]
                and all(
                    any(
                        t == "touch" and dist(pt, q) <= m.eps
                        for q, _, t, _ in m.joins[i].values()
                    )
                    for pt in (m.lines[i][0], m.lines[i][-1])
                ),
                "交叉缺少两支实接及出口箭头",
            )
        else:
            edge(i, b, c)
        assumptions.append(
            dict(kind=decision, lines=[i, j], evidence=pens, a=list(b), b=list(c))
        )
    require(n == len(via), "只给非 touch 接点按序填写 via")
    require(len(flow) >= 2, "缺少两处独立原笔箭头")
    require(
        len({tuple(q) for e in edges for q in (e["a"], e["b"])})
        == len(edges) + len(objects),
        "路线重复经过接点",
    )
    terminal = make(end["body"], "terminal", [port(last, end["at"], "in")])
    terminal.update(
        role="out",
        name=" ".join(w["text"] for w in end["words"]),
        captionIds=[w["id"] for w in end["words"] if w.get("source") == "PDF text"],
    )
    terminal["evidence"]["boundaryWords"] = end["words"]
    objects.append(terminal)
    pump.update(
        connection=dict(kind="connect", tag=op["tag"], lines=ids, via=via),
        approvedOrder=[o["id"] for o in objects],
        assumptions=assumptions,
        arrows=flow,
    )
    return objects, edges


def apply(s, g, op, seen):
    ids = op["lines"]
    require(
        isinstance(ids, list) and all(type(i) is int and i in seen for i in ids),
        "先用 line_map 查阅所选管笔，lines 填整数数组",
    )
    added, edges = materialize(s, op)
    return install(s, g, op, added, edges)


def install(s, g, op, added, edges):
    from drawing_tools import rebuild_all

    linked = {
        r[k]
        for name in ("links", "auxiliaryLinks", "instrumentLinks")
        for r in g.get(name, [])
        for k in ("src", "dst")
    }
    kept = []
    pump = added[0]
    claimed = {p for obj in added for p in obj["paths"]} | {e["id"] for e in edges}
    require(
        len({p for obj in added for p in obj["paths"]})
        == sum(len(o["paths"]) for o in added),
        "同一原笔重复归属",
    )
    for obj in g["objects"]:
        if (
            obj["kind"] == "mark"
            and not obj.get("ports")
            and not obj.get("tag")
            and obj["id"] not in linked
            and op["kind"] == "journey"
            and any(
                o["kind"] == "meter" and o["paths"] == obj["paths"] for o in added[1:]
            )
        ):
            continue
        if (
            op["kind"] == "journey"
            and obj["kind"] == "terminal"
            and obj["id"] not in linked
            and not obj.get("tag")
            and obj["paths"] == added[-1]["paths"]
            and not obj.get("connection")
            and len(obj["ports"]) == 1
            and not obj["ports"][0].get("direction")
            and dist(obj["ports"][0]["point"], added[-1]["ports"][0]["point"])
            < max(s.box) / 1700
            and obj["ports"][0]["source"] == added[-1]["ports"][0]["source"]
        ):
            continue
        if obj in added[1:]:
            continue
        if obj["id"] == pump["id"]:
            require(
                obj["kind"] == pump["kind"]
                and obj["kind"] in ("pump", "tank")
                and obj["id"] not in linked
                and set(obj["paths"]) <= set(pump["paths"])
                and obj["tag"] in ("", op["tag"])
                and obj["ports"] in ([], pump["ports"]),
                "泵已有连接、位号或管口冲突",
            )
            continue
        require(not claimed.intersection(obj["paths"]), "管线或主体已归属其他对象")
        require(
            (not op["tag"] or obj["tag"] != op["tag"])
            and not set(obj["words"]).intersection(pump["words"]),
            "位号已占用",
        )
        kept.append(obj)
    if op["kind"] == "journey":
        claimed_words = set()
        for o in kept + added:
            if o["kind"] != "valve":
                continue
            require(
                not claimed_words.intersection(o.get("words", [])),
                "多个阀体竞争同一个位号",
            )
            claimed_words.update(o.get("words", []))
    result = rebuild_all(s, kept + added)
    require(
        any(r["order"] == pump["approvedOrder"] for r in result["delivery"]),
        "所选路线未完整贯通",
    )
    return result


def split_stems(old, selected, e, verified=False):
    from corridor import axis

    directed = {}
    vertices = [v[side] for v in selected for side in ("a", "b")]

    def joint(p):
        exact = [q for q in vertices if dist(p, q) < e * 0.1]
        require(
            not exact or all(q == exact[0] for q in exact), "汇流点存在多个不同端点"
        )
        return exact[0] if exact else p

    for edge in selected:
        a, b = edge["a"], edge["b"]
        i = axis(a, b)
        sign = 1 if b[i] > a[i] else -1
        pieces = []
        for n, r in enumerate(old):
            p, q = sorted((r["a"], r["b"]), key=lambda v: sign * v[i])
            if axis(p, q) != i or not hits(q, [a, b], e):
                continue
            # 仅允许经过端面核验的变径覆盖管笔起始处。
            if not hits(p, [a, b], e) and not (
                edge.get("trim") and hits(a, [p, q], e * 0.1) and dist(p, a) < 4 * e
            ):
                continue
            pieces.append((p, q, n))
        pieces.sort(key=lambda z: sign * z[0][i])
        require(
            pieces
            and (len(pieces) == 1 or verified)
            and (
                dist(a, pieces[0][0]) < e
                or (verified and edge.get("trim") and dist(a, pieces[0][0]) < 4 * e)
            )
            and dist(b, pieces[-1][1]) < e
            and all(dist(x[1], y[0]) < e * 0.1 for x, y in zip(pieces, pieces[1:])),
            "分段原笔不连续或超出汇流点",
        )
        for j, (p, q, n) in enumerate(pieces):
            part = dict(
                edge,
                a=list(a if not j else joint(p)),
                b=list(b if j + 1 == len(pieces) else joint(q)),
            )
            if n in directed:
                require(
                    all(
                        dist(directed[n][side], part[side]) < e * 0.1
                        for side in ("a", "b")
                    ),
                    "主管分段反向或端点冲突",
                )
            else:
                directed[n] = part
    return [r for n, r in enumerate(old) if n not in directed], list(directed.values())


def merge_stems(s, existing, lines, changed, *, verified=False):
    """分支从主管中段接入时，按实接位置分割，保留未走过的余段。"""
    from corridor import axis, network
    from ink_view import ink
    from sheet import number

    net = network(ink(s))
    for key in sorted(changed):
        old = [r for r in existing if r["id"] == key]
        require(old and not any(e["flow"] for e in old), "不能覆写有向原管")
        if len(old) > 1:
            # 逐段保留实接汇流点。不同支路共用的主管只出现一次。
            selected = [r for r in lines if r["id"] == key and not r.get("bridge")]
            remaining, directed = split_stems(old, selected, net.e, verified)
            lines = [r for r in lines if r not in selected] + directed + remaining
            continue
        base = old[0]
        a, b = base["a"], base["b"]
        i = axis(a, b)
        ends = sorted([a, b], key=lambda p: p[i])
        marker = net.arrow_extensions.get(number(key))
        if marker:
            pos = int(marker[1] > 0)
            require(dist(ends[pos], marker[2]) <= max(s.box) * 0.03, "箭头超出原笔")
            ends[pos] = marker[2]
        selected = [e for e in lines if e["id"] == key and not e.get("bridge")]
        points = {v[i]: v for v in ends}
        for edge in selected:
            for t in ("a", "b"):
                v = edge[t]
                require(hits(v, ends, net.e), "管端超出原笔范围")
                if all(abs(v[i] - u) > net.e for u in points):
                    points[v[i]] = v
                else:
                    points[min(points, key=lambda u: abs(v[i] - u))] = v
        if len(points) == 2 and len(selected) == 1:
            continue
        lines = [e for e in lines if e not in selected]
        order = sorted(points)
        for left, right in zip(order, order[1:]):
            cover = [
                e
                for e in selected
                if min(e["a"][i], e["b"][i]) <= left + net.e
                and max(e["a"][i], e["b"][i]) >= right - net.e
            ]
            if not cover:
                lines.append(dict(base, a=points[left], b=points[right]))
                continue
            dirs = {e["a"][i] < e["b"][i] for e in cover}
            require(len(dirs) == 1, "同一段主管被反向使用")
            x, y = (left, right) if dirs.pop() else (right, left)
            lines.append(dict(cover[0], a=points[x], b=points[y]))
    return lines


def verified_lines(s, objects, existing):
    current = {o["id"]: o for o in objects}
    occupied = {e["id"] for e in existing}
    changed = set()
    lines = []
    for obj in objects:
        if not obj.get("connection"):
            continue
        spec = obj["connection"]
        if spec["kind"] == "journey":
            from journey import assemble

            expected, edges = assemble(s, spec)
        elif spec["kind"] == "ink":
            from ink_route import assemble

            expected, edges = assemble(s, spec)
        else:
            expected, edges = materialize(s, spec)
        require(
            obj == expected[0] and all(current.get(o["id"]) == o for o in expected),
            "路线证据与对象或管口不一致",
        )
        for e in edges:
            if (
                e["id"] in occupied
                and not e.get("bridge")
                and spec["kind"] == "journey"
            ):
                changed.add(e["id"])
            elif e["id"] in occupied and not e.get("bridge"):
                prior = [r for r in existing if r["id"] == e["id"]]
                # 仅允许整根无向管笔补方向，不能覆盖支管、已有流向或切开的笔。
                require(
                    spec["kind"] in ("ink", "journey")
                    and len(prior) == 1
                    and not prior[0]["flow"]
                    and any(
                        max(dist(e["a"], prior[0][a]), dist(e["b"], prior[0][b]))
                        <= max(s.box) / 1700
                        for a, b in (("a", "b"), ("b", "a"))
                    ),
                    "管段已占用或与已有管段端点不符",
                )
            require(
                not any(r["a"] == e["b"] and r["b"] == e["a"] for r in lines),
                "主管反向重用",
            )
            if e not in lines:
                lines.append(e)
    return merge_stems(s, existing, lines, changed, verified=True) if changed else lines


def feedback(s, op, seen):
    """只解释调用者已选的相邻笔，不补入遗漏的管笔。"""
    ids = op.get("lines")
    if not isinstance(ids, list) or not all(type(i) is int and i in seen for i in ids):
        return {}
    m = board(s)
    checks = []
    for i, j in zip(ids, ids[1:]):
        pair = m.joins[i].get(j)
        if not pair:
            return dict(disconnected=[i, j])
        if pair[2] != "touch":
            checks.append([i, j, pair[2]])
    return dict(
        review=checks,
        count=len(checks),
        format="via 长度必须等于 count，只判 review 的各项。faces 看原图填 valve 或 reducer，break 跨线留白填 bridge，bars 对合填 joint，X 默认断开，有明确汇流证据才可假设 merge。不要给 touch 填值。",
    )


def inspect_route(s, image, ids, seen):
    """按指定方向看局部原图，不枚举可达管笔。"""
    from field_survey import montage
    from runtime import union

    require(
        isinstance(ids, list)
        and 2 <= len(ids) <= 80
        and all(type(i) is int and i in seen for i in ids),
        "先查阅 line_map，提供已读的连续管笔整数",
    )
    require(len(set(ids)) == len(ids), "所选管笔重复")
    m = board(s)
    require(ids[0] in m.blocks and ids[-1] in m.outlets, "核对已选首笔的主体与末笔出口")
    info = feedback(s, dict(lines=ids), seen)
    if "disconnected" in info:
        return info, None
    a = m.blocks[ids[0]]["at"]
    boxes = {}
    for index, i in enumerate(ids):
        if index + 1 == len(ids):
            run(m, i, a, m.outlets[i]["at"])
            break
        j = ids[index + 1]
        b, c, kind, pens = m.joins[i][j]
        run(m, i, a, b)
        a = c
        if kind != "touch":
            box = union(
                [(*p, *p) for p in (b, c)]
                + ([s.paths[k]["bbox"] for k in pens] if kind == "faces" else [])
            )
            margin = max(m.span * 0.003, m.span * 0.025 if kind == "X" else 0)
            x, y, u, v = box
            boxes[f"{i}-{j} {kind}"] = dict(
                box=[x - margin, y - margin, u + margin, v + margin]
            )
    info.update(lines=ids, tag=m.blocks[ids[0]]["label"]["text"])
    return info, montage(image, s, boxes, symbols=boxes) if boxes else None
