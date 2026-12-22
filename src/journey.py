"""把已核实的主体与模型判读的中间符号、接点和出口一起复算。"""

from math import dist
from commit_raw import require
from sketch import make, ink
from corridor import network, axis
from ink_view import diagonal
from field_survey import montage
from outline_objects import entity
from runtime import center, union
from sheet import number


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
            (
                o
                for o in g["objects"]
                if o["id"] == s.paths[k]["id"]
                and o.get("sketch")
                and o["kind"] == "pump"
            ),
            None,
        )
        require(pump is not None, "先用 symbol 建立泵并保留")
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
        info[k] = dict(paths=rows, limited=limit)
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


def check(m, row, t):
    typ, ids, a, b = row
    if typ == "bridge":
        require(t == "bridge", f"{ids} 中间没有实体笔，确认是否跨线留白")
        return
    require(t in {"valve", "reducer", "meter", "filter", "seal"}, "中间件类别无效")
    ds = any(diagonal(m.v[k], m.tol * 0.65) for k in ids)
    if t in ("valve", "reducer"):
        require(ds, f"{min(ids)} 无明显斜笔，复查仪表、密封和过滤器")
    if t in ("seal", "meter"):
        require(
            not ds or any(len(m.v[k]) > 10 for k in ids),
            f"{min(ids)} 存在明显斜边，复查管件",
        )
    if t == "seal":
        require(
            any(len(m.v[k]) > 10 for k in ids),
            f"{min(ids)} 未见密封内部的弧线或波纹，复查邻近仪表及介质标注",
        )
    if t == "reducer":
        i = axis(a, b)
        faces = [
            dist(p, q)
            for k in ids
            for p, q in zip(m.v[k], m.v[k][1:])
            if abs(p[i] - q[i]) < m.tol * 0.25 and dist(p, q) > m.tol
        ]
        require(
            faces and max(faces) - min(faces) > m.tol,
            f"{min(ids)} 未见不同宽度的两端面",
        )


def assemble(s, spec):
    m = ink(s)
    pump = make(m, dict(spec, type="pump"))
    options, _, _ = network(m).walk(body_ids(pump), pump["bbox"])
    choice = spec["choice"]
    require(
        type(choice) == int and 0 <= choice < len(options), "未走到箭头或路线序号不正确"
    )
    path = options[choice]
    types = spec["types"]
    require(
        isinstance(types, list) and len(types) == len(spans(path)),
        f"只填 {len(spans(path))} 个中间判读，按 stops 顺序，排除起终点",
    )
    for row, t in zip(spans(path), types):
        check(m, row, t)
    labels = iter(types)
    objects = [pump]
    edges = []
    gaps = []
    previous = None
    first = None

    def port(k, p, side, **extra):
        return dict(source=s.paths[k]["id"], point=list(p), direction=side, **extra)

    for typ, z, a, b in path:
        if typ == "line":
            if first is None:
                objects[-1]["ports"].append(port(z, a, "out"))
                first = z
            edges.append(
                dict(
                    id=s.paths[z]["id"], a=list(a), b=list(b), flow=True, inferred=True
                )
            )
            previous = z
            continue
        if typ == "bridge":
            next(labels)
            gaps.append(dict(kind="bridge", a=list(a), b=list(b), evidence=[z]))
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
            obj = piece(m, z, next(labels))
            obj.update(form="inline")
            obj["evidence"]["faces"] = [list(a), list(b)]
        else:
            obj = piece(m, [z], "terminal")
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
    pump.update(
        connection=spec,
        arrows={str(previous): [path[-1][1]]},
        approvedOrder=[o["id"] for o in objects],
        assumptions=gaps,
        directionBasis="outlet",
    )
    return objects, edges


def apply(s, g, op, offered):
    from mapped_route import install

    k = op["item"]
    require(k in offered and offered[k], "先对已保存泵使用 explore，查明通至箭头的走法")
    pump = next(
        (o for o in g["objects"] if o["id"] == s.paths[k]["id"] and o.get("sketch")),
        None,
    )
    require(pump and not pump["ports"], "需要未接管泵体")
    spec = dict(
        kind="journey",
        item=k,
        pens=body_ids(pump),
        tag=pump["tag"],
        choice=op["choice"],
        types=op["types"],
    )
    added, edges = assemble(s, spec)
    return install(s, g, spec, added, edges)
