"""沿人或模型指定的直线和转向核对原笔，不能搜索替代支路。"""

from math import dist
import re
from commit_raw import require
from ink_view import ink, diagonal
from outline_objects import entity
from runtime import center, dimensions, union, vertices, contains
from part_graph import hits
from port_contact import hairline, nozzle_contacts
from tags import compact_tag, normalize_tag


def compact(value):
    """比较用键。各类破折号与 ASCII 短横线等价，非字符串报 ValueError。"""
    return compact_tag(value)


def labels(m, box):
    """仅汇合相邻同向文字，拒绝跨列借号。"""
    size = max(dimensions(box))
    near = [q for q in m.texts if dist(center(q["bbox"]), center(box)) < 1.55 * size]
    yield from near
    for i, q in enumerate(near):
        if not re.fullmatch(r"[A-Z]{1,6}", q["text"]):
            continue
        a, b = center(q["bbox"])
        for word in near[i + 1 : i + 4]:
            x, y = center(word["bbox"])
            if abs(x - a) > size * 0.3 or not 0 < y - b < size * 0.9:
                continue
            if re.fullmatch(r"#?\d+[A-Z]?", word["text"]):
                yield dict(
                    text=q["text"] + " " + word["text"],
                    bbox=union([q["bbox"], word["bbox"]]),
                )
            if word["text"] == "PUMP":
                for num in near[i + 2 : i + 5]:
                    u, v = center(num["bbox"])
                    if (
                        abs(u - x) < size * 0.25
                        and 0 < v - y < size
                        and re.fullmatch(r"#\d+", num["text"])
                    ):
                        yield dict(
                            text=q["text"] + " PUMP " + num["text"],
                            bbox=union([q["bbox"], word["bbox"], num["bbox"]]),
                        )


def pump_labels(m, b):
    opts = {}
    for q in labels(m, b):
        code = compact(q["text"])
        if re.fullmatch(
            r"(?:[A-Z]{0,3}P|PMP|PU|PP[A-Z]?|[A-Z]*PUMP)\d{1,6}[A-Z]?", code
        ):
            opts.setdefault(code, q)
    return {
        k: v for k, v in opts.items() if not any(t != k and t.endswith(k) for t in opts)
    }


def body(m, k, kind, tag=""):
    require(k in m.groups, f"原笔 {k} 没有可核实的局部轮廓，确认是否误选管段或文字")
    ids = m.groups[k]
    box = union(m.box[j] for j in ids)
    w, h = dimensions(box)
    size = max(w, h)
    eps = m.tol
    require(
        min(w, h) > eps and size < m.span * 0.11,
        f"{k} 范围过大或没有面积，核对外框是否包围多台设备",
    )
    obj = entity(m.s.paths[ids[0]], kind)
    obj.update(paths=[m.s.paths[j]["id"] for j in ids], bbox=box, source="Agent")
    if kind == "pump":
        require(
            0.4 < w / h < 3.5
            and any(len(m.v[j]) >= 9 or "C" in m.s.paths[j]["commands"] for j in ids),
            f"{k} 缺泵壳弧线，核对是否选了井壁、支架或电机",
        )
        choices = pump_labels(m, box)
        key = compact(tag)
        require(
            key and key in choices,
            f"{k} 附近未核实该泵号，实见 {[q['text'] for q in choices.values()]}",
        )
        q = choices[key]
        obj.update(tag=normalize_tag(q["text"]), name=q["text"])
        if q.get("source") == "PDF text":
            obj["words"] = [q["id"]]
        else:
            obj["evidence"]["labels"] = [dict(q, field="run")]
    return obj


def outline(m, obj):
    from sheet import number

    return [number(k) for k in obj["paths"]]


def inline(m, obj, i):
    """检查端面，包含分开绘制的端面和斜挡板。"""
    ids = outline(m, obj)
    b = obj["bbox"]
    eps = m.tol
    width = dimensions(b)[1 - i]
    along = dimensions(b)[i]
    require(
        0.32 < along / width < 3.7 and any(diagonal(m.v[k], eps * 0.6) for k in ids),
        f"{ids[0]} 没有沿线斜边，请排除三通、箭头和表体",
    )
    mid = center(b)[1 - i]
    faces = {}
    for k in ids:
        v = m.v[k]
        for a, z in zip(v, v[1:]):
            if abs(a[i] - z[i]) < eps * 0.35 and min(a[1 - i], z[1 - i]) <= mid <= max(
                a[1 - i], z[1 - i]
            ):
                faces[a[i]] = dist(a, z)
    if len(faces) == 1:
        sign = 1 if abs(next(iter(faces)) - b[i]) < eps else -1
        layer = m.s.paths[ids[0]].get("layer")
        opts = []
        for k, (ax, x, lo, hi) in m.axes.items():
            if ax != 1 - i or k in ids or m.s.paths[k].get("layer") != layer:
                continue
            gap = (x - b[i + 2 if sign > 0 else i]) * sign
            if (
                0 < gap <= width
                and abs((lo + hi) / 2 - mid) < eps
                and abs(hi - lo - width) < eps
            ):
                opts.append(k)
        if len(opts) == 1:
            k = opts[0]
            faces[m.axes[k][1]] = m.axes[k][3] - m.axes[k][2]
            ids.append(k)
            b = union(m.box[j] for j in ids)
            for j, p in m.s.paths.items():
                if (
                    p["fill"] != "none"
                    and p.get("layer") == layer
                    and all(
                        contains(b, *q, eps * 0.2) for q in (m.box[j][:2], m.box[j][2:])
                    )
                ):
                    ids.append(j)
    require(
        len(faces) >= 2
        and abs(min(faces) - b[i]) < eps
        and abs(max(faces) - b[i + 2]) < eps,
        f"{ids[0]} 端面与管线方向不符或不完整",
    )
    left, right = faces[min(faces)], faces[max(faces)]
    equal = abs(left - right) <= max(eps, max(left, right) * 0.18)
    require(
        (obj["kind"] == "valve") == equal,
        f"{ids[0]} 两端宽度 {left:.1f} 和 {right:.1f}，核对异径件和阀门",
    )
    obj.update(bbox=b, paths=[m.s.paths[j]["id"] for j in ids], form="inline")
    tags = [
        q for q in labels(m, b) if re.fullmatch(r"[A-Z]{0,2}V-?\d+[A-Z]?", q["text"])
    ]
    if (
        obj["kind"] == "valve"
        and len({q["text"] for q in tags}) == 1
        and not tags[0].get("id")
    ):
        obj.update(tag=tags[0]["text"], name=tags[0]["text"])
        obj["evidence"]["labels"] = [dict(tags[0], field="run")]


def pt(i, x, t):
    return (x, t) if not i else (t, x)


def outlet(m, o, i, sign):
    b = o["bbox"]
    c = center(b)
    w, h = dimensions(b)
    require(i == 0 and w > h * 1.3, "出口框应为带方向和文字的水平接续符")
    captions = [
        q
        for q in m.texts
        if b[0] < center(q["bbox"])[0] < b[2]
        and b[1] - h * 0.5 < center(q["bbox"])[1] < b[3]
        and re.search("[A-Za-z]{2}", q["text"])
    ]
    require(captions, "出口旁未核实接续文字，不能用普通矩形代替")
    point = (b[0] if sign > 0 else b[2], c[1])
    tip = (b[2] if sign > 0 else b[0], c[1])
    marks = []
    for j in outline(m, o):
        v = m.v[j]
        for a, q, z in zip(v, v[1:], v[2:]):
            if (
                dist(q, tip) < m.tol
                and all((q[0] - p[0]) * sign > m.tol for p in [a, z])
                and (a[1] - q[1]) * (z[1] - q[1]) < 0
            ):
                marks.append(j)
    for k, p in m.s.paths.items():
        if k in m.axes or p["fill"] == "none" or not contains(m.box[k], *point, m.tol):
            continue
        if not m.tol < dimensions(m.box[k])[1] < h:
            continue
        if (
            abs(m.box[k][2 if sign > 0 else 0] - point[0]) <= m.tol
            and all(
                abs(q[1] - point[1]) < m.tol
                for v in vertices(p)
                for q in v
                if abs(q[0] - point[0]) < m.tol
            )
            and any(dist(q, point) < m.tol for v in vertices(p) for q in v)
            and dimensions(m.box[k])[0] > dimensions(m.box[k])[1]
        ):
            marks.append(k)
    require(marks, "出口没有顺向箭头，拒绝倒流或跨框")
    o.update(
        role="out",
        name=" ".join(dict.fromkeys(q["text"] for q in captions)),
        captionIds=[q["id"] for q in captions if q.get("source") == "PDF text"],
    )
    o["evidence"]["boundaryWords"] = captions
    return marks


def sections(m, i, t):
    """只投影已选直线上的笔，转向由调用者指定。"""
    for k, (ax, y, a, b) in m.axes.items():
        if ax == i and abs(y - t) < m.tol:
            yield k, a, b
    for k, v in m.v.items():
        if k in m.axes or len(v) != 3 or max(dimensions(m.box[k])) > m.span * 0.02:
            continue
        for a, b in zip(v, v[1:]):
            if (
                abs(a[1 - i] - b[1 - i]) < m.tol * 0.2
                and abs(a[1 - i] - t) < m.tol
                and abs(a[i] - b[i]) > m.tol
            ):
                yield k, min(a[i], b[i]), max(a[i], b[i])


def cover(m, i, t, x, y, blocked):
    sign = 1 if y > x else -1
    rows = [
        (j, a, b) if sign > 0 else (j, -b, -a)
        for j, a, b in sections(m, i, t)
        if j not in blocked
    ]
    cur = x * sign
    stop = y * sign
    eps = m.tol
    pieces = []
    while stop - cur > eps * 0.1:
        choices = [
            (b, j, a) for j, a, b in rows if a <= cur + eps and b > cur + eps * 0.1
        ]
        require(
            choices,
            f"在 {list(map(round, pt(i, cur * sign, t)))} 断开，核对缺失阀件或转弯原笔，下一点 {list(map(round, pt(i, y, t)))}",
        )
        b, j, a = max(choices)
        end = stop if b >= stop - eps else b
        pieces.append((j, pt(i, cur * sign, t), pt(i, end * sign, t)))
        cur = end
    require(pieces, "管段长度为零或阀件相互覆盖")
    return pieces


def assemble(s, spec):
    m = ink(s)
    ids = spec["bodies"]
    axes = spec["axes"]
    kinds = spec["types"]
    require(
        len(ids) >= 2 and len(set(ids)) == len(ids),
        "bodies 依次选择泵、中间件、出口，不能重复",
    )
    for k in ids[1:-1]:
        if k in m.groups:
            require(
                any(diagonal(m.v[j], m.tol * 0.6) for j in m.groups[k]),
                f"{k} 只有横竖笔，无阀门或异径件斜边。若是三通请从 bodies 移除并同步 types，转向在 axes 指定",
            )
    require(
        len(kinds) == len(ids) - 2 and all(k in ("valve", "reducer") for k in kinds),
        "types 只填每个中间件的 valve 或 reducer",
    )
    objects = [
        body(m, k, t, spec["tag"]) for k, t in zip(ids, ["pump", *kinds, "terminal"])
    ]
    require(axes and all(k in m.axes for k in axes), "axes 每次选择实际直管的原笔编号")
    require(
        dimensions(objects[-1]["bbox"])[0] > dimensions(objects[-1]["bbox"])[1] * 1.3,
        f"末尾 {ids[-1]} 不是横向出口框。必须追到有文字和箭头的接续框，三通只作转向，不放入 bodies",
    )
    legs = []
    for k in axes:
        i, t, lo, hi = m.axes[k]
        if legs and i == legs[-1][0]:
            require(abs(t - legs[-1][1]) < m.tol, f"{k} 与前一管平行错列，缺少转向")
            legs[-1][2].append(k)
        else:
            legs.append((i, t, [k]))
    turns = [pt(i, u, t) for (i, t, _), (_, u, _) in zip(legs, legs[1:])]
    for turn, left, right in zip(turns, legs, legs[1:]):
        require(
            any(
                min(abs(a - turn[i]), abs(b - turn[i])) <= m.tol
                for i, t, _ in (left, right)
                for _, a, b in sections(m, i, t)
            ),
            f"{list(map(round, turn))} 只有交叉，缺少端点，禁止转向",
        )
    start = objects[0]
    end = objects[-1]
    points = [center(start["bbox"]), *turns, center(end["bbox"])]
    # 按显式顺序将中间件定位到所选直线上。没有路由搜索。
    targets = objects[1:-1].copy()
    links = []
    free = []
    for index, (i, t, refs) in enumerate(legs):
        a, b = points[index][i], points[index + 1][i]
        sign = 1 if b > a else -1
        x = a
        if not index:
            box = start["bbox"]
            x = box[i + 2 if sign > 0 else i]
            pens = outline(m, start)
            if not any(hits(pt(i, x, t), m.v[j], m.tol) for j in pens):
                # 切向或偏心出口不在外框中线上，按首笔真实端点核对。
                found = nozzle_contacts(
                    [m.v[j] for j in pens], box, m.axes[refs[0]], m.tol
                )
                require(
                    len(found) == 1
                    and refs[0] not in pens
                    and (b - found[0][i]) * sign > m.tol,
                    f"泵 {ids[0]} 与首条管笔 {refs[0]} 不实接",
                )
                x = found[0][i]
                a = x
        if index == len(legs) - 1:
            b = end["bbox"][i if sign > 0 else i + 2]
            require(abs(center(end["bbox"])[1 - i] - t) < m.tol, "末段与出口中心错列")
            marks = outlet(m, end, i, sign)
        stops = []
        while targets:
            obj = targets[0]
            xy = center(obj["bbox"])
            if (
                abs(xy[1 - i] - t) > m.tol
                or not 0 < (xy[i] - a) * sign < (b - a) * sign
            ):
                break
            inline(m, obj, i)
            stops.append(targets.pop(0))
        spans = []
        for obj in [*stops, None]:
            y = obj["bbox"][i if sign > 0 else i + 2] if obj else b
            require((y - x) * sign > 0, "阀件次序错误或与所选折点重叠")
            spans.append((x, y, obj))
            if obj:
                x = obj["bbox"][i + 2 if sign > 0 else i]
        for k in refs:
            _, _, lo, hi = m.axes[k]
            require(
                any(
                    min(max(x, y), hi) - max(min(x, y), lo) > m.tol * 0.1
                    for x, y, _ in spans
                ),
                f"原笔 {k} 不在本段行程内",
            )
        blocked = {j for obj in objects for j in outline(m, obj)}
        for x, y, obj in spans:
            free.extend(cover(m, i, t, x, y, blocked))
            if obj or index == len(legs) - 1:
                links.append(free)
                free = []
    require(not targets, "中间件未落在所选管段，核对经过顺序和主管转向")
    arrows = {str(links[-1][-1][0]): marks}
    edges = []
    for u, v, run in zip(objects, objects[1:], links):
        for k, a, b in run:
            edges.append(
                dict(
                    id=s.paths[k]["id"], a=list(a), b=list(b), flow=True, inferred=True
                )
            )
        u["ports"].append(
            dict(
                source=s.paths[run[0][0]]["id"], point=list(run[0][1]), direction="out"
            )
        )
        v["ports"].append(
            dict(
                source=s.paths[run[-1][0]]["id"], point=list(run[-1][2]), direction="in"
            )
        )
    for o in objects[1:-1]:
        o["evidence"]["faces"] = [p["point"] for p in o["ports"]]
    start.update(
        approvedOrder=[o["id"] for o in objects],
        connection=spec,
        arrows=arrows,
        assumptions=[],
        directionBasis="outlet",
    )
    return objects, edges


def apply(s, g, op, seen):
    from mapped_route import install

    keys = ("bodies", "axes", "types")
    require(
        all(isinstance(op.get(k), list) for k in keys)
        and isinstance(op.get("tag"), str),
        "需 bodies、axes、types 数组和 tag 字符串",
    )
    require(
        all(type(k) is int and k in seen for k in op["bodies"] + op["axes"]),
        "必须先用 ink_view 查阅选取的全部原笔",
    )
    spec = {k: op[k] for k in (*keys, "tag", "kind")}
    objects, edges = assemble(s, spec)
    return install(s, g, dict(spec, tag=objects[0]["tag"]), objects, edges)


def standalone(s, g, op, seen):
    """在尚未追通时只确认与所选直笔实接的带号泵。"""
    from drawing_tools import rebuild_all

    k, j = op["item"], op["out"]
    m = ink(s)
    require(k in seen and j in seen and j in m.axes, "先查看泵壳和泵口外接直笔")
    obj = body(m, k, "pump", op["tag"])
    b = obj["bbox"]
    pens = outline(m, obj)
    require(j not in pens, "不能用泵内部件充当出口")
    options = nozzle_contacts([m.v[z] for z in pens], b, m.axes[j], m.tol)
    require(len(options) == 1, "所选直笔与泵壳未在单一管口实接")
    thin = hairline(s.paths, m.axes, j)
    require(
        not thin,
        f"直笔 {j} 线宽 {thin[0] if thin else 0:g} 明显细于本页主线宽 "
        f"{thin[1] if thin else 0:g}，核对是否电气或仪表引线",
    )
    # 只核实了几何接触。流向沿用泵口外接直笔为出口的既有约定，另行标注证据等级。
    obj.update(sketch=True, independentOutlet=True, directionBasis="contactOnly")
    used = [s.paths[j]["id"]]
    # 管口字典保持原有三个键，后续路线试装按整项相等接管这个泵口。
    obj["ports"].append(dict(source=used[0], point=options[0], direction="out"))
    for old in g["objects"]:
        require(
            not set(old["paths"]) & set(obj["paths"] + used)
            and not (old["tag"] and compact(old["tag"]) == compact(obj["tag"]))
            and not any(port.get("source") in used for port in old.get("ports", [])),
            "原笔或位号已占用",
        )
    linked = {
        ref
        for key in ("links", "auxiliaryLinks", "instrumentLinks")
        for link in g.get(key, [])
        for ref in link.get("paths", [])
    }
    require(
        not linked.intersection(obj["paths"]),
        "泵壳原笔已用于连接",
    )
    return rebuild_all(s, g["objects"] + [obj])
