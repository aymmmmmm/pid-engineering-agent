"""用已查阅的原笔组合主体。位号和管口各自独立取证。"""

from math import dist
import re
from commit_raw import require
from runtime import center, dimensions, union, contains
from ink_view import ink, within
from ink_route import compact, labels
from tags import normalize_tag
from part_graph import hits
from outline_objects import entity
from field_survey import montage
from sheet import number
from fragments import groups, supported
from port_repair import stepped

KINDS = {
    "pump",
    "motor",
    "tank",
    "instrument",
    "filter",
    "valve",
    "meter",
    "reducer",
    "seal",
    "symbol",
}


def contours(m, ids):
    require(ids and len(ids) <= 100 and len(ids) == len(set(ids)), "请提供不重复的原笔")
    require(
        all(k in m.box and not m.s.paths[k]["dash"] for k in ids), "原笔不存在或带虚线"
    )
    b = union(m.box[k] for k in ids)
    w, h = dimensions(b)
    require(
        min(w, h) > m.tol * 2 and max(w, h) < m.span * 0.21,
        "核对边界，不能把整根管线归入设备",
    )
    pending = set(ids[1:])
    joined = {ids[0]}
    from corridor import network

    mates = network(m).flange
    while pending:
        adjacent = {
            k
            for k in pending
            if any(
                within(m.box[j], m.box[k], m.tol)
                or mates.get(j) == k
                or mates.get(k) == j
                for j in joined
            )
        }
        require(adjacent, "存在脱离主体的笔，请复查部件归属")
        pending -= adjacent
        joined |= adjacent
    return b


def curved(m, ids):
    return any(
        "C" in m.s.paths[j]["commands"] or len(m.v.get(j, ())) >= 11 for j in ids
    )


def shell(m, ids):
    lines = [m.v[k] for k in ids if k in m.v]
    for v in lines:
        for p in (v[0], v[-1]):
            if dist(v[0], v[-1]) > m.tol and not any(
                u is not v and hits(p, u, m.tol) for u in lines
            ):
                return False
    return bool(lines)


def joined_shell(m, ids):
    """两笔泵壳的收口可略微越过交点，必须确有相交且另一端相接。"""
    if len(ids) != 2 or not all(k in m.v for k in ids):
        return False
    for arc, line in (ids, ids[::-1]):
        if "C" not in m.s.paths[arc]["commands"] or "C" in m.s.paths[line]["commands"]:
            continue
        u, v = m.v[arc], m.v[line]
        if len(v) < 3 or len(u) < 6:
            continue
        for vs in (v, v[::-1]):
            for us in (u, u[::-1]):
                if dist(vs[0], us[0]) > m.tol * 0.35:
                    continue
                if (
                    hits(us[-1], vs[-2:], m.tol * 0.25)
                    and dist(us[-1], vs[-1]) < 2 * m.tol
                ):
                    return True
    return False


def matches(m, b):
    # 允许多段设备编号。文字只能落在给定主体近邻。
    x, y = center(b)
    size = max(dimensions(b))
    nearby = [
        q
        for q in m.texts
        if abs(center(q["bbox"])[0] - x) < size * 0.65
        and abs(center(q["bbox"])[1] - y) < size * 2.6
    ]
    for label in nearby:
        if (
            re.fullmatch(
                r"(?i)(?:[A-Z]{0,2}P|PUMP|PMP)[- ]+[0-9]+[A-Z]?", label["text"]
            )
            and abs(center(label["bbox"])[0] - x) < size * 0.47
        ):
            yield label
    for name in nearby:
        if name["text"].upper() != "PUMP":
            continue
        a, c = center(name["bbox"])
        for suffix in nearby:
            if not re.fullmatch(r"NO[.]?[- ]?[0-9]+[A-Z]?", suffix["text"], re.I):
                continue
            u, v = center(suffix["bbox"])
            if abs(u - a) < size * 0.3 and 0 < v - c < max(
                size * 0.8, 1.6 * dimensions(name["bbox"])[1]
            ):
                yield dict(
                    text="PUMP " + suffix["text"].upper(),
                    bbox=union([name["bbox"], suffix["bbox"]]),
                    source="joined",
                    tokens=[name, suffix],
                )
    for q in labels(m, b):
        if re.fullmatch(r"[A-Za-z]{1,9}", q["text"]):
            x, y = center(q["bbox"])
            h = max(dimensions(q["bbox"])[1], m.tol * 2)
            for n in m.texts:
                if n.get("source") != q.get("source") or not re.fullmatch(
                    r"#?\d+[A-Z]?", n["text"]
                ):
                    continue
                a, c = center(n["bbox"])
                if (
                    abs(c - y) < h * 0.35
                    and -0.15 * h < n["bbox"][0] - q["bbox"][2] < h * 0.95
                    and dist((a, c), center(b)) < max(dimensions(b)) * 1.65
                ):
                    yield dict(
                        text=q["text"] + " " + n["text"],
                        bbox=union([q["bbox"], n["bbox"]]),
                        source="joined",
                        tokens=[q, n],
                    )
        if re.fullmatch(r"NO[.]?\d+", q["text"], re.I):
            continue
        if (
            re.fullmatch(r"[A-Z0-9]+(?:[\s#–—_./-]+[A-Z0-9]+)*", q["text"], re.I)
            and re.search("[a-zA-Z]", q["text"])
            and re.search(r"\d", q["text"])
        ):
            yield q


def parts(m, op):
    k = op["item"]
    ids = op.get(
        "pens",
        groups(m).get(k, m.groups.get(k, [k]))
        if op.get("expand")
        else m.groups.get(k, [k]),
    )
    require(
        isinstance(ids, list)
        and k in ids
        and all(type(j) == int for j in ids)
        and len(ids) == len(set(ids)),
        "pens 需要包含 item 的原笔整数数组",
    )
    return [k] + sorted(j for j in ids if j != k)


def ported_outline(m, ids, b):
    """非常规画法须有实接的两个工艺管口、闭合外形和附近设备号。"""
    from navigate import starts
    from corridor import network
    from compound import trunk_layer

    if not 2 <= len(ids) <= 48 or not any(
        len(m.v.get(j, [])) >= 4 and dist(m.v[j][0], m.v[j][-1]) < m.tol * 0.3
        for j in ids
    ):
        return False
    if not any(
        re.fullmatch(
            r"(?i)(?:[A-Z]{0,2}P|P[A-Z]{0,3})[-— ]?\d{2,}[A-Z]?",
            normalize_tag(q["text"]),
        )
        for q in matches(m, b)
    ):
        return False
    contacts = [
        (k, a)
        for k, a, _ in starts(network(m), ids, b)
        if trunk_layer(m.s.paths[abs(k)])
    ]
    return any(
        abs(k) != abs(j) and dist(a, c) > m.tol * 3
        for k, a in contacts
        for j, c in contacts
    )


def make(m, op):
    ids = parts(m, op)
    kind = op["type"]
    if kind == "symbol":
        require(
            0 < len(ids) <= 100 and all(k in m.box for k in ids), "临时分组最多100笔"
        )
        b = union(m.box[k] for k in ids)
        require(max(dimensions(b)) > 0, "空轮廓")
    else:
        b = contours(m, ids)
    require(kind in KINDS, "类型待核可用 symbol")
    if kind == "pump":
        from field_survey import SIGNAL

        require(
            not any(SIGNAL.search(m.s.paths[j].get("layer") or "") for j in ids),
            "信号或注释层不能直接归为泵体",
        )
        require(
            (curved(m, ids) and (shell(m, ids) or joined_shell(m, ids)))
            or stepped(m, ids, b)
            or supported(m, ids, b)
            or ported_outline(m, ids, b),
            "请检查外壳弧线与闭合边界，暂不能确认泵可先用 symbol",
        )
        from navigate import starts
        from corridor import network

        edges = starts(network(m), ids, b)
        if not edges and not any(
            re.match(r"(?i)^P(?:UMP|MP)?[- #.0-9]", normalize_tag(q["text"]))
            for q in matches(m, b)
        ):
            raise ValueError(
                "未找到接触外壳的管口或泵号，先用 type=symbol 暂存并检查原笔"
            )

    obj = entity(m.s.paths[ids[0]], kind)
    obj.update(
        source="Agent", paths=[m.s.paths[k]["id"] for k in ids], bbox=b, sketch=True
    )
    if kind == "symbol":
        meaning = op.get("meaning", "")
        require(
            isinstance(meaning, str) and len(meaning) <= 100 and not op.get("tag"),
            "类别待核时用 meaning 记录含义，定类后再补位号",
        )
        obj.update(name=meaning or "待核符号", provisional=True)
    tag = op.get("tag") or ""
    if tag:
        words = [q for q in matches(m, b) if compact(q["text"]) == compact(tag)]
        require(words, "此文字未在附近核实。先保留无号主体，另查原文")
        q = words[0]
        require(
            all(dist(center(q["bbox"]), center(z["bbox"])) < m.tol * 4 for z in words),
            "有重号文字，暂不关联",
        )
        # 同一排的文字不能借给相邻的相似轮廓。
        for j, group, box in m.shapes():
            if j in ids or not curved(m, group):
                continue
            # 仪表圆圈和开口曲线配管嘴的壳体不构成同形竞争。
            if joined_shell(m, ids) != joined_shell(m, group):
                continue
            if all(0.7 < a / c < 1.45 for a, c in zip(dimensions(b), dimensions(box))):
                require(
                    dist(center(q["bbox"]), center(b)) + m.tol
                    < dist(center(q["bbox"]), center(box)),
                    "相邻同形轮廓更接近或等距，先核实文字归属",
                )
        # 位号统一写法后保存，图面原文留在 name 和证据里。
        obj.update(tag=normalize_tag(q["text"]), name=q["text"])
        if q.get("source") == "PDF text":
            obj["words"] = [q["id"]]
        else:
            obj["evidence"]["labels"] = [dict(q, field="run")]
    return obj


def save(s, g, op, seen):
    from drawing_tools import rebuild_all

    m = ink(s)
    prior = next(
        (o for o in g["objects"] if o.get("sketch") and number(o["id"]) == op["item"]),
        None,
    )
    if prior:
        if prior["ports"]:
            require(
                prior.get("connection", {}).get("kind") == "journey"
                and set(op) <= {"kind", "tag", "item", "type"}
                and op.get("type", prior["kind"]) == prior["kind"]
                and "tag" in op,
                "已接管对象只能补位号",
            )
            from journey import assemble

            spec = dict(prior["connection"], tag=op["tag"])
            updated = assemble(s, spec)[0][0]
            require(updated != prior, "位号未改变")
            require(
                not updated["tag"]
                or all(
                    q is prior or compact(q["tag"]) != compact(updated["tag"])
                    for q in g["objects"]
                ),
                "位号已使用",
            )
            return rebuild_all(s, [updated if q is prior else q for q in g["objects"]])
        op = dict(
            dict(
                type=prior["kind"],
                tag=prior["tag"],
                pens=[number(x) for x in prior["paths"]],
            ),
            **op,
        )
        if op.get("expand"):
            op["pens"] = groups(m).get(op["item"], op["pens"])
    ids = parts(m, op)
    require(set(ids).issubset(seen), "先查阅全部原笔")
    obj = make(m, op)
    rest = [o for o in g["objects"] if o is not prior]
    require(obj != prior, "已保存相同主体")
    # 程序已确认的孤立泵壳可按原笔补全，已有连接、位号及部件不得覆盖。
    if obj["kind"] == "pump" and not prior:
        linked = {
            link[q]
            for key in ("links", "auxiliaryLinks", "instrumentLinks")
            for link in g.get(key, [])
            for q in ("src", "dst")
        }
        covered = [
            old
            for old in rest
            if old["kind"] == "pump"
            and not old.get("sketch")
            and not old.get("connection")
            and not old.get("words")
            and not old.get("discharge")
            and not old["ports"]
            and not old.get("tag")
            and old["id"] not in linked
            and set(old["paths"]) <= set(obj["paths"])
        ]
        if len(covered) == 1 and not any(
            o.get("peer") == covered[0]["id"] or o.get("owner") == covered[0]["id"]
            for o in rest
        ):
            rest.remove(covered[0])
    for old in rest:
        require(not set(old["paths"]).intersection(obj["paths"]), "与已有对象重叠")
        require(
            not obj["tag"] or compact(old["tag"]) != compact(obj["tag"]), "位号已使用"
        )
    require(
        not set(obj["paths"]).intersection(p for e in g["links"] for p in e["paths"]),
        "原笔已用于连接",
    )
    return rebuild_all(s, rest + [obj])


def layout(m, b, ids):
    w, h = dimensions(b)
    return (round(w / m.span * 500), round(h / m.span * 500), curved(m, ids), len(ids))


def candidates(m):
    yield from m.shapes()
    for j, body in groups(m).items():
        if j == body[0] and j not in m.groups and len(body) <= 16:
            bounds = union(m.box[x] for x in body)
            if stepped(m, body, bounds):
                yield j, body, bounds


def gallery(s, image, seen, rect, offset, *, repeated=False):
    from corridor import network
    from navigate import starts

    m = ink(s)
    x, y, u, v = rect
    require(
        0 <= x < u <= 100 and 0 <= y < v <= 100 and offset >= 0, "rect 填页面百分比"
    )
    area = [z * s.box[2 + i % 2] / 100 for i, z in enumerate(rect)]
    rows = {}
    counts = {}
    net = network(m)
    used = set()
    for k, ids, b in candidates(m):
        if not contains(area, *center(b)):
            continue
        full = groups(m).get(k, ids)
        if len(full) > len(ids):
            expanded = union(m.box[j] for j in full)
            if network(m).neighbors(full, expanded) and (
                len(full) >= 16
                or max(dimensions(expanded)) > max(dimensions(b)) * 1.12
                or not net.neighbors(ids, b)
            ):
                ids, b = full, expanded
        if tuple(ids) in used:
            continue
        used.add(tuple(ids))
        if repeated:
            from fragments import fingerprint

            code = fingerprint(m, ids)
            if len(ids) >= 16:
                # 同一符号缩放后，极短圆角的取整会使坐标跨格。只在同层和形状接近时对照。
                code = (
                    s.paths[k].get("layer") or "",
                    len(ids),
                    round(sum(len(m.v.get(j, [])) > 10 for j in ids) / 6),
                    round(4 * dimensions(b)[0] / max(dimensions(b)[1], m.tol)),
                    tuple(
                        round(sum(v[i] for v in code) / len(code) / 4)
                        for i in range(1, 5)
                    ),
                )
        else:
            code = layout(m, b, ids)
        counts[code] = counts.get(code, 0) + 1
        rows[k] = (ids, b, code, net.neighbors(ids, b))

    def rank(k):
        ids, b, code, ends = rows[k]
        return (
            bool(repeated and ends and stepped(m, ids, b)),
            bool(repeated and ends and starts(net, ids, b)),
            bool(
                ends
                and any(
                    re.search(
                        r"(?i)\b(?:[A-Z]{0,2}P|PUMP|PU|PMP|P[A-Z]{1,2})[-— #]*(?:NO[.]?)?\d",
                        q["text"],
                    )
                    for q in matches(m, b)
                )
            ),
            any(j in m.bands for j in ends),
            bool(ends),
            bool(counts[code] > 1),
            curved(m, ids) if repeated else code[2],
            len(ids) > 1,
            min(dimensions(b)),
            -k,
        )

    items = {}
    boxes = {}
    ordered = sorted(rows, key=rank, reverse=True)
    families = {}
    if repeated:
        for k in ordered:
            code = rows[k][2]
            if counts[code] >= 2:
                families.setdefault(code, []).append(k)
        ordered = [
            k
            for j in range(0, max(counts.values(), default=0), 6)
            for family in families.values()
            for k in family[j : j + 6]
        ]
    for k in ordered[offset : offset + 16]:
        ids, b, code, ends = rows[k]
        items[k] = dict(
            pens=ids,
            expand=ids != m.groups.get(k, [k]),
            similar=counts[code],
            at=list(map(round, center(b))),
            touch=sorted(ends),
            ports=[k for k, a, c in starts(net, ids, b)],
            text=list(dict.fromkeys(q["text"] for q in matches(m, b)))[:5],
        )
        if repeated:
            items[k]["family"] = families[code][0]
            items[k]["closed"] = bool(
                curved(m, ids)
                and (shell(m, ids) or joined_shell(m, ids))
                or stepped(m, ids, b)
                or supported(m, ids, b)
                or ported_outline(m, ids, b)
            )
            items[k]["steppedWithOppositePorts"] = stepped(m, ids, b)
            items[k]["external"] = [
                dict(
                    start=start,
                    at=[round(q) for q in a],
                    to=[round(q) for q in z],
                    repair=net.recovered.get(abs(start)),
                )
                for start, a, z in starts(net, ids, b)
            ]
            items[k]["nearby"] = [
                z["text"]
                for z in sorted(
                    m.texts, key=lambda w: dist(center(b), center(w["bbox"]))
                )
                if dist(center(b), center(z["bbox"])) < m.span * 0.039
            ][:6]
            items[k]["layers"] = list(
                dict.fromkeys(s.paths[j].get("layer", "") for j in ids)
            )[:4]
        boxes[k] = dict(box=b)
        seen.update(ids)
        seen.update(ends)
    return dict(
        items=items,
        total=len(ordered),
        offset=offset,
        guide="上方数字为 item，绿色框内是原笔组，touch 为接触笔，不表示已连通。按原图与同形组自行分类。",
    ), montage(image, s, boxes, symbols=boxes) if boxes else None


def patterns(s, image, seen, offset):
    data, photo = gallery(s, image, seen, [0, 0, 100, 100], offset, repeated=True)
    from countertrace import options
    from corridor import network

    data["terminals"] = options(network(ink(s)))
    data["guide"] = (
        "family 相同只说明笔数和相对轮廓相近。对照外接管、内部文字和位号区分用途。按 item、pens 保存真正设备，勿将同形仪表或电机直接建成泵。"
    )
    return data, photo
