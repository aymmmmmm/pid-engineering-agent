"""从原笔端点、轮廓和同页重复画法取证。类别和路径顺序由调用方指定。"""

import re
from collections import Counter, defaultdict
from math import dist
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont

from commit_raw import require
from outline_objects import entity
from part_graph import boundary, hits, NON_PROCESS
from runtime import center, dimensions, contains, union
from sheet import number
from sheet_regions import excluded

SIGNAL = re.compile(
    NON_PROCESS + r"|DATA|ELECT|ELEC|TEXT|CTRL|CONTROL|SCADA|CABLE|POWER|TITLE|BORDER",
    re.I,
)
PIPE = re.compile(r"PIPE|PIPING|PROCESS|(?:^|[-_ ])P[-_ ]LINE|WATER|SEWER|SLUDGE", re.I)


def check_media(s, keys, ports):
    for k in list(keys) + [number(p["source"]) for p in ports]:
        layer = s.paths[k].get("layer") or ""
        require(
            not SIGNAL.search(layer), f"原笔 {k} 图层 {layer} 不可用作介质设备或管口"
        )


def strokes(s):
    span = max(s.box)
    eps = span / 6500
    for i, p in s.paths.items():
        if p["dash"] or not p["strokeWidth"] or excluded(p["bbox"], s.excluded_regions):
            continue
        layer = p.get("layer") or ""
        if re.search(r"TEXT|TITLE|ANNO|DIMENSION|BORDER", layer, re.I):
            continue
        w, h = dimensions(p["bbox"])
        if max(w, h) < span * 0.002:
            continue
        vs = boundary(p)
        if len(vs) < 2:
            continue
        straight = len(vs) <= 8 and all(
            min(abs(x - u), abs(y - v)) < eps for (x, y), (u, v) in zip(vs, vs[1:])
        )
        pipe = (
            straight
            and not SIGNAL.search(layer)
            and (not layer or PIPE.search(layer))
            and dist(vs[0], vs[-1]) > span * (0.003 if layer else 0.006)
        )
        if (
            pipe
            or max(w, h) < 0.095 * span
            or (
                closed(vs, eps)
                and max(w, h) < 0.2 * span
                and max(w, h) > 1.6 * min(w, h)
            )
        ):
            yield i, vs, pipe


def contained(s, i, j, eps):
    a, b, c, d = s.paths[i]["bbox"]
    return all(contains(s.paths[j]["bbox"], *q, eps) for q in ((a, b), (c, d)))


def closed(v, eps):
    return len(v) > 3 and dist(v[0], v[-1]) <= eps


def islands(s, shapes, eps):
    # 只有实际接触的笔才合并。网格仅用于减少相交测试。
    parent = {k: k for k in shapes}

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    grid = defaultdict(list)
    unit = max(s.box) / 80
    for k, v in shapes.items():
        a, b, c, d = s.paths[k]["bbox"]
        cells = [
            (x, y)
            for x in range(int((a - eps) // unit), int((c + eps) // unit) + 1)
            for y in range(int((b - eps) // unit), int((d + eps) // unit) + 1)
        ]
        for j in sorted({j for cell in cells for j in grid[cell]}):
            x, y, u, t = s.paths[j]["bbox"]
            if u < a - eps or c < x - eps or t < b - eps or d < y - eps:
                continue
            w = shapes[j]
            if any(
                closed(shape, eps)
                and (
                    "C" in s.paths[idx]["commands"]
                    or abs(
                        dimensions(s.paths[idx]["bbox"])[0]
                        - dimensions(s.paths[idx]["bbox"])[1]
                    )
                    < eps
                )
                for idx, shape in [(j, w), (k, v)]
            ):
                continue
            if any(hits(q, w, eps) for q in v) or any(hits(q, v, eps) for q in w):
                if (closed(v, eps) and not contained(s, j, k, eps)) or (
                    closed(w, eps) and not contained(s, k, j, eps)
                ):
                    if not (
                        closed(v, eps)
                        and closed(w, eps)
                        and any(dist(p, q) < eps for p in v for q in w)
                    ):
                        continue
                parent[root(k)] = root(j)
        for cell in cells:
            grid[cell].append(k)
    grouped = defaultdict(list)
    for k in shapes:
        grouped[root(k)].append(k)
    yield from grouped.values()


def stacked(s, box):
    """只配对同一表体内上下排列的 SHX 字母与编号。"""
    inside = [
        q
        for q in s.raw.get("texts", [])
        if q.get("source") == "AutoCAD SHX" and contains(box, *center(q["bbox"]))
    ]
    if len(inside) == 1 and inside[0]["text"] == "M":
        yield dict(
            text="M", words=[], bbox=inside[0]["bbox"], annotations=[inside[0]["id"]]
        )
    if len(inside) != 2:
        return
    a, b = sorted(inside, key=lambda q: center(q["bbox"])[1])
    x, y = center(a["bbox"])
    u, v = center(b["bbox"])
    w, h = dimensions(box)
    if abs(x - u) > 0.18 * w or v - y < 0.18 * h:
        return
    if re.fullmatch("[A-Z]{1,6}", a["text"]) and re.fullmatch(
        r"[0-9]{2,6}[A-Z]?", b["text"]
    ):
        yield dict(
            text=a["text"] + "-" + b["text"],
            words=[],
            bbox=union([a["bbox"], b["bbox"]]),
            annotations=[a["id"], b["id"]],
            rows=[a["bbox"], b["bbox"]],
        )


def phrases(s, box):
    yield from stacked(s, box)
    words = list(s.words.values()) or s.raw["adaptive"].get("words", [])
    w, h = dimensions(box)
    nearby = [
        q
        for q in words
        if contains(box, *center(q["bbox"]), min(max(s.box) * 0.025, max(w, h) * 1.2))
    ]
    rows = []
    for q in sorted(nearby, key=lambda q: center(q["bbox"])[1]):
        a, b = center(q["bbox"])
        if not rows or abs(rows[-1][0] - b) > dimensions(q["bbox"])[1] * 0.48:
            rows.append((b, []))
        rows[-1][1].append(q)
    for b, row in rows:
        groups = []
        for q in sorted(row, key=lambda q: q["bbox"][0]):
            if (
                not groups
                or q["bbox"][0] - groups[-1][-1]["bbox"][2]
                > dimensions(q["bbox"])[1] * 1.3
            ):
                groups.append([])
            groups[-1].append(q)
        for group in groups:
            rect = union(q["bbox"] for q in group)
            yield dict(
                text=" ".join(q["text"] for q in group),
                bbox=rect,
                words=[q["id"] for q in group if "id" in q],
            )


def atlas(s):
    if hasattr(s, "atlas"):
        return s.atlas
    span = max(s.box)
    eps = span / 6500
    shapes = {}
    lines = {}
    tips = defaultdict(list)
    for k, vs, pipe in strokes(s):
        if pipe:
            lines[k] = vs
        elif not re.search("A-LINE|ELEC|DATA", s.paths[k].get("layer", ""), re.I):
            shapes[k] = vs
    # 两端均接到短构件的平行直线可能构成壳体，留在同一个几何组。
    ends = defaultdict(set)
    for k, v in shapes.items():
        for pt in (v[0], v[-1]):
            ends[tuple(round(t / eps) for t in pt)].add(k)
    pairs = defaultdict(list)
    for k, v in lines.items():
        a, b = (
            ends.get(tuple(round(t / eps) for t in pt), set()) for pt in (v[0], v[-1])
        )
        if a and b and dist(v[0], v[-1]) < 0.07 * span:
            for i in a:
                for j in b:
                    if i != j:
                        pairs[tuple(sorted([i, j]))].append(k)
                    elif len(v) > 2:
                        shapes[k] = v
    for keys in pairs.values():
        if len(set(keys)) == 2:
            for k in keys:
                shapes[k] = lines[k]
    for k in shapes:
        lines.pop(k, None)

    for k, vs in lines.items():
        for q in (vs[0], vs[-1]):
            tips[int(q[0] // (span / 80))].append((k, q))
    symbols = {}
    for keys in islands(s, shapes, eps):
        box = union(s.paths[k]["bbox"] for k in keys)
        w, h = dimensions(box)
        if len(keys) > 32 or min(w, h) < 0.003 * span or max(w, h) > 0.20 * span:
            continue
        if min(box[:2]) < 0.012 * span:
            continue
        contacts = []
        for j in range(
            int((box[0] - eps) // (span / 80)), int((box[2] + eps) // (span / 80)) + 1
        ):
            for k, q in tips[j]:
                if contains(box, *q, eps) and any(
                    hits(q, shapes[i], eps) for i in keys
                ):
                    contacts.append((k, q))
        rounded = any("C" in s.paths[k]["commands"] for k in keys)
        loops = any(dist(shapes[k][0], shapes[k][-1]) <= eps for k in keys)
        if not contacts and not (rounded or loops):
            continue
        labels = list(phrases(s, box))
        sig = (round(w / span * 700), round(h / span * 700), rounded, loops, len(keys))
        symbols[min(keys)] = dict(
            pens=keys,
            box=box,
            ends=contacts,
            curves=rounded,
            closed=loops,
            labels=labels,
            shape=sig,
        )
    s.atlas = symbols, lines
    return s.atlas


def catalogue(s, box, used, offset):
    symbols, lines = atlas(s)
    freq = Counter(o["shape"] for o in symbols.values())
    rows = []
    for k, o in symbols.items():
        if not contains(box, *center(o["box"])):
            continue
        weight = sum(
            sum(dist(a, b) for a, b in zip(lines[i], lines[i][1:]))
            for i, _ in o["ends"]
        )
        area = min(dimensions(o["box"]))
        rows.append((weight > 0, weight, o["curves"], freq[o["shape"]] > 1, area, -k))
    page = [-r[-1] for r in sorted(rows, reverse=True)[offset : offset + 24]]
    shown = {}
    for k in page:
        o = symbols[k]
        shown[k] = dict(
            pens=o["pens"],
            xy=center(o["box"]),
            same=freq[o["shape"]],
            ends=[i for i, q in o["ends"]],
            text=[v["text"] for v in o["labels"]][:8],
            used=bool(set(o["pens"]) & used),
            layer=s.paths[k].get("layer", ""),
        )
    return dict(total=len(rows), items=shown)


def montage(image, s, keys, symbols=None):
    if symbols is None:
        symbols, _ = atlas(s)
    canvas = Image.new("RGB", (1280, ((len(keys) + 3) // 4) * 198), "#f1f4f8")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype(
        "DejaVuSans.ttf", 17, layout_engine=ImageFont.Layout.BASIC
    )
    for j, k in enumerate(keys):
        x, y = (j % 4) * 320, (j // 4) * 198
        box = symbols[k]["box"]
        cx, cy = center(box)
        w, h = dimensions(box)
        scale = max(w / 172, h / 100, max(s.box) / 14500)
        x0, y0 = cx - 158 * scale, cy - 84 * scale
        bounds = (x0, y0, x0 + 316 * scale, y0 + 168 * scale)
        pic = image.crop(
            tuple(
                round(v * image.size[i % 2] / s.box[2 + i % 2])
                for i, v in enumerate(bounds)
            )
        )
        canvas.paste(pic.resize((316, 168), Image.Resampling.LANCZOS), (x, y + 24))
        draw.text((x + 3, y + 1), str(k), font=font, fill="#142b42")
        draw.rectangle(
            (
                x + 158 - w / scale / 2 - 3,
                y + 108 - h / scale / 2 - 3,
                x + 158 + w / scale / 2 + 3,
                y + 108 + h / scale / 2 + 3,
            ),
            outline="#098aa7",
        )
    out = BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


def identify(s, g, op, observed):
    """选图中实际看到的一组笔，只接受与图面证据相符的类型和文字。"""
    symbols, lines = atlas(s)
    key = op["item"]
    require(
        type(key) == int and key in observed and key in symbols,
        "先在 field_scan 中查看该编号",
    )
    row = symbols[key]
    pens = row["pens"]
    box = row["box"]
    kind = op["type"]
    ends = row["ends"]
    require(
        kind
        in ("pump", "instrument", "valve", "meter", "reducer", "terminal", "motor"),
        "类别不支持",
    )
    labels = row["labels"]
    tag = op.get("tag", "")
    require(isinstance(tag, str), "位号应为图面文字")
    selected = [q for q in labels if q["text"] == tag]
    if tag:
        require(
            len(selected) == 1
            and any(c.isdigit() for c in tag)
            and not any(o.get("tag") == tag for o in g["objects"]),
            "位号需逐字匹配唯一未占用的标注",
        )
    from pen_review import occupied

    require(not set(pens) & occupied(g), "主体已占用，先检查正式图")
    ports = []
    role = None
    if kind in ("instrument", "motor"):
        w, h = dimensions(box)
        require(row["closed"] and 0.72 < w / h < 1.38, "需独立闭合的近方形或圆形主体")
        require(kind != "instrument" or row["curves"], "仪表缺少圆弧证据")
        require(
            kind != "motor"
            or any(
                q["text"] == "M" and contains(box, *center(q["bbox"])) for q in labels
            ),
            "电机缺少 M 标记",
        )
        if tag:
            require(contains(box, *center(selected[0]["bbox"])), "标注不在表体内")
    else:
        if kind == "pump":
            require(
                row["curves"]
                and re.fullmatch(r"PUMP\s+(?:NO[.]?|#)\s*\d+[A-Z]?", tag, re.I),
                "泵需要曲线壳体和图中唯一 PUMP NO. 编号，其他泵请查部件",
            )
            q = selected[0]
            w, h = dimensions(box)
            require(
                abs(center(q["bbox"])[0] - center(box)[0]) < w * 0.52
                and q["bbox"][1] >= box[3] - h * 0.1,
                "泵号与主体错列",
            )
            # 壳体两侧平行支柱与弧形上盖形成的组合，不能将支柱当管口。
            paired = []
            for other in symbols.values():
                if other is row or not other["curves"]:
                    continue
                shared = sorted(
                    set(i for i, _ in other["ends"]) & set(i for i, _ in ends)
                )
                if len(shared) != 2:
                    continue
                a, b = [lines[i] for i in shared]
                if (
                    all(
                        len(v) == 2 and abs(v[-1][0] - v[0][0]) < max(s.box) / 6500
                        for v in (a, b)
                    )
                    and abs(dist(*a) - dist(*b)) < max(s.box) / 6500
                    and other["box"][3] <= box[1]
                ):
                    paired.append((shared, other))
            require(len(paired) == 1, "壳体延伸段不唯一，重新核实部件")
            columns, cap = paired[0]
            arches = [
                i
                for i in cap["pens"]
                if "C" in s.paths[i]["commands"]
                and all(
                    any(
                        hits(pt, boundary(s.paths[i]), max(s.box) / 6500)
                        for pt in lines[k]
                    )
                    for k in columns
                )
            ]
            require(len(arches) == 1, "两侧支柱没有接到同一条弧")
            pens = pens + columns + arches
            require(not set(pens) & occupied(g), "泵上部已占用")
            ends = [(k, q) for k, q in ends if k not in columns]
            require(len(ends) == 1, "外接管不唯一")
        elif kind == "terminal":
            w, h = dimensions(box)
            labels = [
                q
                for q in labels
                if abs(center(q["bbox"])[1] - center(box)[1]) <= 1.7 * h
                and box[0] - 0.2 * w <= center(q["bbox"])[0] <= box[2] + 0.2 * w
            ]
            roles = {
                m.group(1)
                for label in labels
                if (m := re.match(r"^(FROM|TO)\b", label["text"], re.I))
            }
            require(
                len(ends) == 1 and len(roles) == 1,
                "接续处需一条外管及唯一 FROM 或 TO 标注",
            )
            role = "in" if roles.pop().upper() == "FROM" else "out"
        else:
            require(
                len(ends) == 2
                and ends[0][0] != ends[1][0]
                and dist(ends[0][1], ends[1][1]) > 0.45 * max(dimensions(box)),
                f"需要两个不同端面，实接原笔 {[i for i, q in ends]}",
            )
            require(max(dimensions(box)) < max(s.box) * 0.05, "轮廓过大，请拆分附属件")
            require(row["closed"] or len(pens) > 1, "不完整的在线主体")
            from process_walk import form

            a, b = [q for _, q in ends]
            axis = int(abs(a[1] - b[1]) > abs(a[0] - b[0]))
            for k in pens:
                v = boundary(s.paths[k])
                if len(pens) == 1:
                    require(len(set(v)) != 3, "孤立三角形不能作为在线主体，先查箭头")
                known = form(v, axis, max(s.box) / 6000) if v and len(v) <= 6 else None
                require(not known or known == kind, "端面宽度与斜边不符合所选类别")
            require(
                not any(
                    o["kind"] in ("meter", "valve", "reducer")
                    and (
                        set(tuple(p["point"]) for p in o["ports"]) == {a, b}
                        or all(
                            abs(x - y) < max(s.box) / 6500
                            for x, y in zip(box, o["bbox"])
                        )
                    )
                    for o in g["objects"]
                ),
                "同一端面已有对象，不能将重描笔另建实体",
            )
        for i, q in ends:
            ports.append(dict(source=s.paths[i]["id"], point=list(q)))
        check_media(s, pens, ports)
        if kind == "pump":
            ports[0]["direction"] = "out"
    if tag:
        require(
            not set(selected[0]["words"]).intersection(
                w for o in g["objects"] for w in o["words"]
            ),
            "文字已归属其他实体",
        )
    proof = dict(
        labels=[dict(q, field="run") for q in selected if not q["words"]],
        observed=key,
        faces=[p["point"] for p in ports],
    )
    if role:
        proof["boundaryWords"] = labels
    if tag and "rows" in selected[0]:
        q = selected[0]
        proof["labels"] = [
            dict(q, bbox=b, field=f) for b, f in zip(q["rows"], ("letters", "digits"))
        ]
    o = entity(s.paths[key], kind, tag, **proof)
    o.update(
        paths=[s.paths[i]["id"] for i in pens],
        ports=ports,
        bbox=union(s.paths[i]["bbox"] for i in pens),
        form="inline",
        source="Agent",
        words=selected[0]["words"] if tag else [],
    )
    if role:
        o["role"] = role
        text = next(q for q in labels if re.match(r"^(FROM|TO)\b", q["text"], re.I))
        o["name"] = text["text"]
        o["captionIds"] = text["words"]
    return o


def graph(s):
    from pipe_network import split, index_edges

    if not hasattr(s, "field_graph"):
        _, lines = atlas(s)
        edges = split(
            [dict(id=k, a=a, b=b) for k, v in lines.items() for a, b in zip(v, v[1:])],
            max(s.box) / 12000,
        )
        s.field_graph = edges, index_edges(edges)
    return s.field_graph


def walk(s, pen):
    """展示同一无向分量的全部原笔及接触的图形。不越过符号或断口。"""
    symbols, lines = atlas(s)
    require(pen in lines, "需要 field_scan 中 ends 的一根外管笔号")
    edges, adj = graph(s)
    todo = [e["a"] for e in edges if e["id"] == pen]
    nodes = set()
    used = set()
    while todo:
        p = todo.pop()
        if p in nodes:
            continue
        nodes.add(p)
        for i, d in adj[p]:
            used.add(i)
            todo.append(edges[i]["b" if d == 1 else "a"])
    pens = sorted({edges[i]["id"] for i in used})
    touched = {
        k: [i for i, q in o["ends"] if i in pens]
        for k, o in symbols.items()
        if any(i in pens for i, q in o["ends"])
    }
    require(len(pens) <= 100, "分量过大，请按图层核实")
    return dict(
        directed=False,
        pens=pens,
        points={k: lines[k] for k in pens},
        items=touched,
        branches=sorted(p for p in nodes if len(adj[p]) > 2),
        tips=sorted(p for p in nodes if len(adj[p]) == 1),
    )


def route(s, objects, order, read, partial=False):
    """按指定次序逐段验证。方向由首尾接续标注共同约束。"""
    from pipe_runs import follow
    from plant import short

    require(
        isinstance(order, list)
        and 2 <= len(order) <= 32
        and len(set(order)) == len(order),
        "请列出不同对象的有序编号",
    )
    lookup = {short(o["id"]): o for o in objects}
    require(all(k in lookup for k in order), "需要正式或本批已建的 E 编号")
    seq = [lookup[k] for k in order]
    if partial:
        require(
            seq[0]["kind"] == "pump"
            and any(p.get("direction") == "out" for p in seq[0]["ports"])
            and seq[-1]["kind"] in ("valve", "meter", "reducer"),
            "局部有向路径必须从已确认的泵出口到在线设备",
        )
    else:
        require(
            seq[0].get("role") == "in" and seq[-1].get("role") == "out",
            "起点必须 FROM，终点必须 TO",
        )
    require(
        all(o.get("evidence", {}).get("observed") for o in seq), "只接本次核实的实体"
    )
    require(
        all(
            o["kind"] in ("meter", "valve", "reducer", "pump") and len(o["ports"]) == 2
            for o in seq[1:-1]
        ),
        "中间设备需两个独立介质管口",
    )
    result = []
    previous = None
    for left, right in zip(seq, seq[1:]):
        matches = []
        for a in left["ports"]:
            if a == previous or a.get("direction") == "in":
                continue
            info = walk(s, number(a["source"]))

            for b in right["ports"]:
                if (
                    number(b["source"]) not in info["pens"]
                    or b.get("direction") == "out"
                ):
                    continue
                require(not info["branches"], "存在分支，不能自动给整段定向")
                require(
                    len(info["tips"]) == 2
                    and all(
                        any(dist(pt, p["point"]) < 0.001 for pt in info["tips"])
                        for p in [a, b]
                    ),
                    "端点与原笔不一致",
                )
                edges, _ = graph(s)
                seg = [
                    dict(pen=e["id"], a=e["a"], b=e["b"])
                    for e in edges
                    if e["id"] in info["pens"]
                ]
                path = follow(
                    [dict(segments=seg)], a["point"], b["point"], max(s.box) / 12000
                )
                if set(path["pens"]) != set(info["pens"]):
                    continue
                require(
                    set(info["pens"]) <= read,
                    "需先用 walk_line 核对原管段 " + str(info["pens"]),
                )
                require(
                    not set(info["items"])
                    - {o["evidence"].get("observed") for o in (left, right)},
                    "中间有未解释的接点",
                )
                matches.append((b, path))
        require(
            len(matches) == 1,
            f"{short(left['id'])} 至 {short(right['id'])} 无唯一通路，查断口或漏件",
        )
        previous, path = matches[0]
        result.extend(
            dict(id=s.paths[k]["id"], a=a, b=b, flow=True, inferred=True)
            for k, a, b in zip(path["pens"], path["points"], path["points"][1:])
        )
    return result


def attach_route(s, objects, order, read, partial=False):
    from plant import short

    seq = route(s, objects, order, read, partial)
    require(not {v["id"] for v in seq} & {v["id"] for v in s.lines}, "与现有管网重复")
    return [
        dict(
            o,
            fieldRoute=dict(
                order=order,
                partial=partial,
                pens=sorted({number(e["id"]) for e in seq}),
            ),
        )
        if short(o["id"]) == order[0] and not o.get("fieldRoute")
        else o
        for o in objects
    ]


def frontier(s, g, walked):
    """仅提示模型自己建成但尚未追查的管口，不指定下一个对象。"""
    used = {k for link in g["links"] for k in link["paths"]}
    return {
        f"E{number(o['id'])}": [
            number(p["source"])
            for p in o["ports"]
            if p["source"] not in used and number(p["source"]) not in walked
        ]
        for o in g["objects"]
        if o.get("evidence", {}).get("observed")
        and any(
            p["source"] not in used and number(p["source"]) not in walked
            for p in o["ports"]
        )
    }


def revise(s, g, op, observed):
    """仅纠正本次图面判读，不隐式改动已经关联的其他设备。"""
    key = op["item"]
    old = next(
        (o for o in g["objects"] if o.get("evidence", {}).get("observed") == key), None
    )
    require(
        old is not None and old["source"] == "Agent", "只能复核已由 identify 建成的对象"
    )
    require(
        not old.get("fieldRoute")
        and not any(old["id"] in (e["src"], e["dst"]) for e in g["links"])
        and not any(o.get("peer") == old["id"] for o in g["objects"]),
        "先撤销关联路线或附属关系",
    )
    others = [o for o in g["objects"] if o is not old]
    new = identify(s, dict(g, objects=others), op, observed)
    require(new != old, "类别与标注均未改变")
    return [new if o is old else o for o in g["objects"]]
