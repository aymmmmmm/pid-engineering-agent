"""把已核实的主体与模型判读的中间符号、接点和出口一起复算。"""

from math import dist
import re
from commit_raw import require
from sketch import make, ink
from corridor import network, axis
from ink_view import diagonal
from field_survey import montage
from outline_objects import entity
from runtime import center, union
from sheet import number
from navigate import starts, follow


def body_ids(o):
    return [number(x) for x in o["paths"]]


def spans(path):
    return [r for r in path if r[0] in ("gap", "bridge")]


def observe(s, image, items, g, offered):
    m = ink(s)
    net = network(m)
    info = {}
    photos = {}
    for k in items:
        pump = next(
            (o for o in g["objects"] if o["id"] == s.paths[k]["id"]),
            None,
        )
        require(pump is not None, "先保留主体，类别未定也可用 symbol")
        options, longest, limit = net.walk(body_ids(pump), pump["bbox"])
        offered[k] = len(options)
        rows = []
        for choice, path in enumerate(options or [longest]):
            if not path:
                continue
            symbols = []
            for typ, z, a, b in spans(path):
                label = min(z) if typ == "gap" else z
                box = (
                    union(m.box[j] for j in z)
                    if typ == "gap"
                    else union([list(a) * 2, list(b) * 2])
                )
                if typ == "bridge":
                    x, y = center(box)
                    r = dist(a, b)
                    box = [x - r, y - r, x + r, y + r]
                photos[label] = dict(box=box)
                if typ == "gap":
                    x, y = center(box)
                    length = max(box[2] - box[0], box[3] - box[1])
                    photos[label]["box"] = [
                        x - length * 0.8,
                        y - length * 0.7,
                        x + length * 0.8,
                        y + length * 0.7,
                    ]
                symbols.append([label, "HV"[axis(a, b)], len(z) if typ == "gap" else 0])
            if options:
                j = path[-1][1]
                photos[j] = dict(box=m.box[j])
            rows.append(
                dict(
                    choice=choice if options else None,
                    exit=path[-1][1] if options else None,
                    lines=[r[1] for r in path if r[0] == "line"],
                    stops=symbols,
                    at=list(map(round, path[-1][-1])),
                )
            )
        info[k] = dict(
            paths=rows,
            limited=limit,
            ports=[r[0] for r in starts(net, body_ids(pump), pump["bbox"])],
        )
    keys = list(photos)[:28]
    return dict(
        walks=info,
        centers={
            k: [
                round(x * 100 / y, 2)
                for x, y in zip(center(photos[k]["box"]), s.box[2:])
            ]
            for k in keys
        },
        guide="stops 按次序为拼图号、方向、笔数。0 笔是跨线留白。exit 不计中间件。choice 为空时只走到断点。",
    ), montage(image, s, keys, symbols=photos) if keys else None


def piece(m, pens, t):
    obj = entity(m.s.paths[min(pens)], t)
    obj.update(
        paths=[m.s.paths[k]["id"] for k in pens],
        source="Agent",
        bbox=union(m.box[k] for k in pens),
    )
    return obj


def inline_label(m, obj):
    """只关联在局部范围内唯一、符合阀门或流量仪表类别的原生位号。"""
    box = obj["bbox"]
    span = max(box[2] - box[0], box[3] - box[1])
    x, y = center(box)
    labels = []
    for word in m.s.words.values():
        if not re.fullmatch(
            (
                r"(?:\d+-)?(?:[A-Z]{0,3}V|VLV)[- ]?\d+(?:[-.]\d+)*[A-Z]?"
                if obj["kind"] == "valve"
                else r"(?:\d+-)?F(?:E|I|T|IT|Q|QI)[- ]?\d+[A-Z]?"
            ),
            word["text"],
            re.I,
        ):
            continue
        a, b = center(word["bbox"])
        if (
            min(abs(x - a), abs(y - b)) < span * 0.35
            or (
                re.match(r"^\d+-", word["text"])
                and word["bbox"][0] <= x <= word["bbox"][2]
            )
        ) and dist((x, y), (a, b)) < span * (
            2 if re.match(r"^\d+-", word["text"]) else 1.65
        ):
            labels.append(word)
    if obj["kind"] == "meter":
        fields = [
            q
            for q in m.s.words.values()
            if box[0] <= center(q["bbox"])[0] <= box[2]
            and box[1] <= center(q["bbox"])[1] <= box[3]
        ]
        keys = [q for q in fields if re.fullmatch(r"F(?:E|T|IT|I)", q["text"], re.I)]
        digits = [q for q in fields if q["text"].isdigit()]
        if len(keys) == len(digits) == 1:
            obj.update(
                tag=keys[0]["text"] + "-" + digits[0]["text"],
                words=[keys[0]["id"], digits[0]["id"]],
            )
            return
    if len(labels) == 1:
        obj.update(tag=labels[0]["text"], words=[labels[0]["id"]])


def meter_box(m, row):
    _, ids, a, b = row
    i = axis(a, b)
    # 三边框和独立封边组成表体。内部须有独立字形，不能用空矩形认定仪表。
    for k in ids:
        v = m.v[k]
        if len(v) != 4 or diagonal(v, m.tol * 0.35):
            continue
        x, y, u, w = m.box[k]
        if min(u - x, w - y) < 3 * m.tol:
            continue
        if not any(
            len(m.v[j]) == 2
            and min(dist(v[0], m.v[j][a]) + dist(v[-1], m.v[j][1 - a]) for a in (0, 1))
            < m.tol
            for j in ids
            if j != k
        ):
            continue
        if any(
            len(m.v[j]) >= 4 and all(x < z[0] < u and y < z[1] < w for z in m.v[j])
            for j in ids
            if j != k
        ):
            return True
    # M 字或标注线仅在两端面之间，不以字母的斜笔判断阀体。
    return (
        any(
            5 <= len(m.v[k]) <= 10
            and abs(m.box[k][i] - m.box[k][i + 2]) < dist(a, b) * 0.7
            for k in ids
        )
        and sum(k in m.axes for k in ids) >= 2
        or any(
            len(m.v[k]) == 5
            and m.v[k][0] == m.v[k][-1]
            and not diagonal(m.v[k], m.tol * 0.5)
            for k in ids
        )
    )


def unequal_faces(m, row):
    _, ids, a, b = row
    i = axis(a, b)
    # 弧线的短弦不代表两端的真实端面。只比较各端跨过管轴的最长直边。
    faces = []
    for end in (a, b):
        lengths = [
            dist(p, q)
            for k in ids
            for p, q in zip(m.v[k], m.v[k][1:])
            if abs(p[i] - q[i]) < m.tol * 0.25
            and max(abs(p[i] - end[i]), abs(q[i] - end[i])) < m.tol
            and (p[1 - i] - end[1 - i]) * (q[1 - i] - end[1 - i]) <= 0
            and dist(p, q) > m.tol
        ]
        if not lengths:
            return False
        faces.append(max(lengths))
    return abs(faces[0] - faces[1]) > m.tol


def check(m, row, t):
    typ, ids, a, b = row
    if typ == "bridge":
        require(t == "bridge", f"{ids} 中间没有实体笔，确认是否跨线留白")
        return
    if t == "fitting":
        from port_repair import accessory

        require(accessory(m, ids), "附件须有成对管端或管件层的套管、接头")
        return
    if t == "bridge":
        raise ValueError(f"{min(ids)} 有 {len(ids)} 笔实际部件，不是留白。请复查原图")
    require(
        t
        in {
            "valve",
            "reducer",
            "meter",
            "filter",
            "seal",
            "coupling",
            "expansion_joint",
        },
        "中间件类别无效",
    )
    ds = any(diagonal(m.v[k], m.tol * 0.65) for k in ids)
    rails = sum(k in m.axes for k in ids)
    if not ds and rails >= 3 and len(ids) == rails:
        require(
            t == "coupling",
            f"{min(ids)} 由 {rails} 条平行及垂直直笔构成，核对接头 coupling",
        )
    if t == "valve":
        require(not unequal_faces(m, row), f"{min(ids)} 两端宽度不同，核实是否变径")
        require(
            not meter_box(m, row), f"{min(ids)} 斜笔位于矩形表体内部，请复核仪表标识"
        )
    if t in ("valve", "reducer"):
        require(ds, f"{min(ids)} 无明显斜笔，复查仪表、密封、接头和过滤器")
    if t in ("seal", "meter"):
        require(
            not ds
            or any(len(m.v[k]) > 10 for k in ids)
            or t == "meter"
            and meter_box(m, row),
            f"{min(ids)} 存在明显斜边，复查管件",
        )
    if t == "coupling":
        require(
            len(ids) >= 3 and not ds and sum(k in m.axes for k in ids) >= 3,
            f"{min(ids)} 缺少接头的平行端面和连接直笔",
        )
    if t in ("seal", "expansion_joint"):
        require(
            any(len(m.v[k]) > 10 for k in ids),
            f"{min(ids)} 未见密封内部的弧线或波纹，复查邻近仪表及介质标注",
        )
    if t == "reducer":
        require(unequal_faces(m, row), f"{min(ids)} 未见不同宽度的两端面")


def assemble(s, spec):
    m = ink(s)
    kind = spec.get("type", "pump")
    require(kind in ("pump", "tank"), "未确认输送起点")
    pump = make(m, dict(spec, type=kind))
    net = network(m)
    if "trail" in spec:
        path, _ = follow(net, spec["trail"])
        require(path[-1][0] == "end", "路线尚未到达出口")
        if spec.get("target"):
            from countertrace import confirm

            confirm(net, path, spec["target"])
        require(
            (spec["trail"][0], path[0][2])
            in [(k, p) for k, p, q in starts(net, body_ids(pump), pump["bbox"])],
            "首段必须接触所选主体的管口",
        )
    else:
        options, _, _ = net.walk(body_ids(pump), pump["bbox"])
        choice = spec["choice"]
        require(
            type(choice) == int and 0 <= choice < len(options),
            "未走到箭头或路线序号不正确",
        )
        path = options[choice]
    types = spec["types"]
    require(
        isinstance(types, list) and len(types) == len(spans(path)),
        f"只填 {len(spans(path))} 个中间判读，按 stops 顺序，排除起终点",
    )
    problems = []
    for index, (row, t) in enumerate(zip(spans(path), types), 1):
        try:
            check(m, row, t)
        except ValueError as ex:
            problems.append(f"第{index}处 {ex}")
    require(not problems, "。".join(problems))
    labels = iter(types)
    objects = [pump]
    edges = []
    gaps = []
    previous = None
    first = None

    def port(k, p, side, **extra):
        return dict(source=s.paths[k]["id"], point=list(p), direction=side, **extra)

    for pos, (typ, z, a, b) in enumerate(path):
        if typ == "line":
            if first is None:
                objects[-1]["ports"].append(port(z, a, "out"))
                first = z
            edges.append(
                dict(
                    id=s.paths[z]["id"], a=list(a), b=list(b), flow=True, inferred=True
                )
            )
            if (
                pos
                and path[pos - 1][0] == "gap"
                and not any(
                    j == z and min(dist(a, x), dist(a, y)) < net.e
                    for j, x, y in net.runs
                )
            ):
                edges[-1]["trim"] = True
            previous = z
            continue
        role = next(labels) if typ in ("bridge", "gap") else None
        if role in ("bridge", "fitting"):
            gaps.append(
                dict(
                    kind=role,
                    a=list(a),
                    b=list(b),
                    evidence=[z] if typ == "bridge" else z,
                )
            )
            edges.append(
                dict(
                    id=s.paths[previous]["id"],
                    a=list(a),
                    b=list(b),
                    flow=True,
                    inferred=True,
                    bridge=True,
                )
            )
            continue
        if typ == "gap":
            obj = piece(m, z, role)
            if obj["kind"] in ("valve", "meter"):
                inline_label(m, obj)
            obj.update(form="inline")
            obj["evidence"]["faces"] = [list(a), list(b)]
        else:
            obj = piece(m, net.frames.get(z, [z]), "terminal")
            obj.update(role="out", name="出口")
        if first is None:
            old = objects[-1]
            require(old["evidence"]["faces"][1] == list(a), "相邻部件端面错位")
            old["ports"].append(port(body_ids(old)[0], a, "out", mate=obj["id"]))
            obj["ports"].append(port(body_ids(obj)[0], a, "in", mate=old["id"]))
        else:
            obj["ports"].append(port(previous, a, "in"))
        first = None
        objects.append(obj)
    require(len(set(o["id"] for o in objects)) == len(objects), "主体重复经过")
    require(
        not {x for o in objects for x in o["paths"]}.intersection(
            e["id"] for e in edges
        ),
        "主体与管线重复使用原笔",
    )
    arrows = {
        str(z): [net.arrow_extensions[z][0]]
        for typ, z, a, b in path
        if typ == "line"
        and z in net.arrow_extensions
        and dist(b, net.arrow_extensions[z][2]) < net.e
    }
    if path[-1][1] not in arrows.setdefault(str(previous), []):
        arrows[str(previous)].append(path[-1][1])
    patches = {
        str(e["id"]): s.paths[m.bands[number(e["id"])]]["id"]
        for e in edges
        if number(e["id"]) in m.bands
    }
    if patches:
        pump["bandPairs"] = patches
    pump.update(
        connection=spec,
        arrows=arrows,
        approvedOrder=[o["id"] for o in objects],
        assumptions=gaps,
        directionBasis="outlet",
    )
    recovered = [
        dict(net.recovered[j], a=list(a), b=list(b))
        for t, j, a, b in path
        if t == "line" and j in net.recovered
    ]
    if recovered:
        pump["restoredSegments"] = recovered
    return objects, edges


def correct(failed, op):
    """只修改已观察走法的类别，仍须通过原始路线的全部复算。"""
    old = failed.get(op["item"])
    require(
        old
        and set(op) <= {"kind", "item", "types", "changes"}
        and ("types" in op) != ("changes" in op),
        "请指定已拒的起点，填 types 或 changes",
    )
    if "types" in op:
        labels = op["types"]
    else:
        require(
            isinstance(old.get("types"), list) and isinstance(op["changes"], dict),
            "用 types 填完整类别数组",
        )
        labels = list(old["types"])
        for index, new in op["changes"].items():
            require(
                str(index).isdigit() and 1 <= int(index) <= len(labels),
                "更正序号从 1 开始",
            )
            labels[int(index) - 1] = new
    require(labels != old.get("types"), "类别没有变化")
    return dict(old, types=labels)


def apply(s, g, op, offered, read_paths=()):
    from mapped_route import install

    k = op["item"]
    if "trail" in op:
        require(
            isinstance(op["trail"], list) and tuple(op["trail"]) in read_paths,
            "先用 navigate 沿所选管笔和分支走到出口",
        )
    else:
        require(
            k in offered and offered[k],
            "先 explore 查看出口，或用 navigate 从 ports 继续调查",
        )
    pump = next(
        (o for o in g["objects"] if o["id"] == s.paths[k]["id"] and o.get("sketch")),
        None,
    )
    require(
        pump
        and (not pump["ports"] or pump.get("independentOutlet"))
        and pump["kind"] in ("pump", "tank"),
        "走法可先调查。保留输送路线前请核实起点类型为泵或罐",
    )
    spec = dict(
        kind="journey",
        item=k,
        pens=body_ids(pump),
        tag=pump["tag"],
        type=pump["kind"],
        **({"trail": op["trail"]} if "trail" in op else {"choice": op["choice"]}),
        types=op["types"],
    )
    if op.get("target"):
        spec["target"] = op["target"]
    added, edges = assemble(s, spec)
    return install(s, g, spec, added, edges)
