"""通过电机轴、闭合边界、端面和独立文字交叉核对部件。"""

from math import dist
import re
from collections import defaultdict
from runtime import center, dimensions, contains, union
from part_graph import hits, NON_PROCESS, category
from outline_objects import entity
from commit_raw import require


def equipment_names(g):
    """在同位号的另一处读取设备名称，遇到相邻列或冲突时停止。"""
    kinds = {
        "AERATOR": "aerator",
        "BLOWER": "blower",
        "PUMP": "pump",
        "TANK": "tank",
        "CLEARWELL": "tank",
        "VESSEL": "tank",
        "METER": "meter",
    }
    result = defaultdict(list)
    words = list(g.s.words.values())
    for tag, box, ids in g.labels:
        if len(ids) != 1:
            continue
        x, y = box[:2]
        h = dimensions(box)[1]
        if not h:
            continue
        stop = min(
            [b[0] for t, b, l in g.labels if b[0] > box[2] and abs(b[1] - y) < h * 0.4]
            + [x + 15 * h]
        )
        line = sorted(
            (
                w
                for w in words
                if x - h < w["bbox"][0] < stop - 0.6 * h
                and 0.8 * h < w["bbox"][1] - y < 1.76 * h
            ),
            key=lambda w: w["bbox"][0],
        )
        if not line or abs(line[0]["bbox"][0] - x) > h:
            continue
        row = []
        for w in line:
            if row and w["bbox"][0] - row[-1]["bbox"][2] > h:
                break
            row.append(w)
        while row and re.fullmatch(r"#?[0-9]+", row[-1]["text"]):
            row.pop()
        if not row:
            continue
        name = row[-1]["text"].strip(":.,").upper()
        if name in kinds:
            result[tag].append((kinds[name], ids + [w["id"] for w in row]))
    return result


def loops(g, anchor, radius):
    """只在轴端局部搜索短环，分叉存在多个可行解时保留歧义。"""
    edges = {
        k: v
        for k, v in g.edges.items()
        if k not in g.closed
        and dist(center(g.s.paths[k]["bbox"]), anchor) < radius
        and not re.search(NON_PROCESS, g.s.paths[k].get("layer", ""), re.I)
    }
    if len(edges) > 120:
        return []
    found = set()
    work = [([k], v[0], v[-1]) for k, v in edges.items() if hits(anchor, v, g.eps)]
    for _ in range(400):
        if not work:
            return sorted(found)
        ids, start, end = work.pop()
        if dist(start, end) < g.eps:
            try:
                g.join(sorted(ids))
            except ValueError:
                continue
            found.add(tuple(sorted(ids)))
        elif len(ids) < 8:
            for k, v in edges.items():
                if k not in ids:
                    for a, b in ((v[0], v[-1]), (v[-1], v[0])):
                        if dist(end, a) <= g.eps:
                            work.append((ids + [k], start, b))
    return []


def face(g, i, j, pt):
    return dict(source=g.s.paths[i]["id"], point=list(pt), direction=j)


def vertical(g, shell, anchor, size):
    """带泵级和扩口的立式泵。轴端、两侧弧底和进水面分别实接。"""
    x, y = anchor
    box = union(g.s.paths[k]["bbox"] for k in shell)
    w, h = dimensions(box)
    if not (1.3 * size < h < 6 * size and w < h and abs(box[1] - y) < g.eps):
        return
    labels = [
        a
        for a in g.labels
        if category(a[0]) == "pump"
        and abs(center(a[1])[0] - x) < 0.55 * size
        and box[3] < center(a[1])[1] < box[3] + 3 * size
    ]
    if len(labels) != 1:
        return
    label = labels[0]
    base = box[3]
    nearby = {
        k: v
        for k, v in g.edges.items()
        if k not in shell
        and not re.search(NON_PROCESS, g.s.paths[k].get("layer", ""), re.I)
        and all(
            abs(a - x) < 1.15 * size and base - size < b < label[1][1] for a, b in v
        )
    }
    bars = [
        k
        for k, v in nearby.items()
        if len(v) == 2
        and abs(v[0][1] - v[1][1]) < g.eps
        and abs(center(g.s.paths[k]["bbox"])[0] - x) < g.eps
        and v[0][1] > base + size * 0.5
        and dist(*v) > size
    ]
    if len(bars) != 1:
        return
    bar = bars[0]
    bell = []
    for end in nearby[bar]:
        arcs = [k for k, v in nearby.items() if len(v) > 5 and hits(end, v, g.eps)]
        if len(arcs) != 1:
            return
        bell.append(arcs[0])
    if len(set(bell)) < 2:
        return
    neck = [min(nearby[k], key=lambda p: p[1]) for k in bell]
    collars = [
        k
        for k, v in nearby.items()
        if 3 <= len(v) <= 5 and all(hits(a, v, g.eps) for a in neck)
    ]
    if len(collars) != 1:
        return
    collar = collars[0]
    endpoints = nearby[collar][:: len(nearby[collar]) - 1]
    stages = [
        k
        for k, v in nearby.items()
        if len(v) > 5
        and all(hits(a, v, g.eps) for a in endpoints)
        and abs(g.s.paths[k]["bbox"][1] - base) < g.eps
    ]
    if len(stages) != 1:
        return
    internals = [
        k
        for k, v in nearby.items()
        if len(v) > 5
        and max(b for a, b in v) < base
        and abs(center(g.s.paths[k]["bbox"])[0] - x) < g.eps
        and all(any(hits(a, g.edges[i], g.eps) for i in shell) for a in [v[0], v[-1]])
    ]
    if len(internals) != 1:
        return
    outlets = {
        (k, pt)
        for j in shell
        for k, pt in g.contacts(j, g.join(list(shell)))
        if k not in shell
        and abs(pt[0] - x) > 0.55 * size
        and min(abs(pt[0] - a) for a in box[::2]) < g.eps
        and box[1] + g.eps < pt[1] < box[3] - g.eps
    }
    if len({pt for k, pt in outlets}) != 1:
        return
    line, pt = max(
        outlets, key=lambda kv: (dist(g.edges[kv[0]][0], g.edges[kv[0]][-1]), -kv[0])
    )
    return (
        label,
        dict(stage=[collar, *stages], intake=[*bell, bar], internal=internals),
        [face(g, bar, "in", center(g.s.paths[bar]["bbox"])), face(g, line, "out", pt)],
    )


def horizontal(g, shell, anchor, size, motor):
    """侧驱泵的上方吸入口与下方偏置排出口。重叠线按同一物理端点处理。"""
    box = union(g.s.paths[k]["bbox"] for k in shell)
    w, h = dimensions(box)
    if not (
        0.7 * size < w < 1.3 * size
        and 0.75 * w < h < 1.4 * w
        and any("C" in g.s.paths[i]["commands"] for i in shell)
    ):
        return
    contacts = defaultdict(list)
    loop = g.join(list(shell))
    for i in shell:
        for k, p in g.contacts(i, loop):
            if k in shell or abs(p[0] - anchor[0]) < g.eps:
                continue
            if abs(p[1] - box[1]) < g.eps or abs(p[1] - box[3]) < g.eps:
                contacts[p].append(k)
    if len(contacts) != 2:
        return
    a, b = sorted(contacts, key=lambda p: p[1])
    if (
        abs(a[0] - center(box)[0]) > g.eps
        or abs(b[0] - a[0]) < 0.15 * w
        or b[1] - a[1] < h - 0.01 * h - g.eps
    ):
        return
    if any(
        len({tuple(sorted(g.edges[i])) for i in ids}) > 1 for ids in contacts.values()
    ):
        return
    supports = [
        k
        for k, v in g.edges.items()
        if 3 <= len(v) <= 5
        and min(q[0] for q in v) < box[0]
        and all(hits(p, loop, 2 * g.eps) for p in (v[0], v[-1]))
        and abs(v[0][1] - v[-1][1]) > 0.4 * h
    ]
    if len(supports) != 1:
        return

    def proximity(q):
        return min(dist(center(q[1]), p) for p in (center(box), motor))

    labels = [
        q
        for q in g.labels
        if (
            category(q[0]) == "pump" or re.fullmatch(r"(?:RAS|WAS)[- ]?\d+[A-Z]?", q[0])
        )
        and proximity(q) < 2.6 * w
    ]
    if not labels:
        return
    labels.sort(key=proximity)
    if len(labels) > 1 and proximity(labels[1]) - proximity(labels[0]) < 0.35 * w:
        return
    return (
        labels[0],
        dict(support=supports),
        [face(g, min(contacts[a]), "in", a), face(g, min(contacts[b]), "out", b)],
    )


def groups(g):
    for frame, p in g.closed.items():
        w, h = dimensions(p["bbox"])
        if not 0.65 * h < w < 1.65 * h or not any(
            t["text"] == "M" and contains(p["bbox"], *center(t["bbox"]))
            for t in g.s.words.values()
        ):
            continue
        x, y = center(p["bbox"])
        for stem, contact in g.contacts(frame):
            v = g.edges[stem]
            if len(v) != 2 or not 0.18 * h < dist(*v) < 3 * h:
                continue
            anchor = v[0] if v[1] == contact else v[1]
            top = abs(contact[0] - x) < g.eps and anchor[1] > contact[1] > y
            side = abs(contact[1] - y) < g.eps and anchor[0] < contact[0] < x
            if not (top or side):
                continue
            found = []
            for shell in loops(g, anchor, (6 if top else 2) * w):
                result = (
                    vertical(g, shell, anchor, w)
                    if top
                    else horizontal(g, shell, anchor, w, (x, y))
                )
                if result:
                    label, parts, ports = result
                    found.append(
                        dict(
                            tag=label[0],
                            words=label[2],
                            parts=dict(shell=list(shell), **parts),
                            ports=ports,
                            drive=[frame, stem],
                            axis="vertical" if top else "horizontal",
                        )
                    )
            if len(found) == 1:
                yield found[0]


def members(row):
    return [i for ids in row["parts"].values() for i in ids]


def plan(g):
    from sheet import number

    if hasattr(g, "plans"):
        return g.plans
    rows = list(groups(g))
    g.plans = {}
    for r in rows:
        if any(
            other is not r
            and (
                other["tag"] == r["tag"]
                or set(members(r) + r["drive"]) & set(members(other) + other["drive"])
            )
            for other in rows
        ):
            continue
        if len(set(members(r) + r["drive"])) != len(members(r)) + 2:
            continue
        if any(typ != "pump" for typ, _ in g.names.get(r["tag"], [])):
            continue
        k = r["parts"]["shell"][0]
        r["box"] = union(g.s.paths[i]["bbox"] for i in members(r))
        r["connections"] = [number(v["source"]) for v in r["ports"]]
        g.plans[k] = r
    return g.plans


def assemble(g, row, op, seen, taken, objects):
    from pen_review import expand

    keys = members(row)
    external = set(row["connections"]) - set(keys)
    require(
        set(keys + row["drive"]) | external <= seen
        and not taken.intersection(keys + row["drive"] + list(external)),
        "部件、驱动或管口未查看或已被占用",
    )
    require(op["type"] == "pump" and op.get("tag") == row["tag"], "泵位号或类型不一致")
    require(
        expand(str(op["pens"])) == sorted(row["parts"]["shell"]),
        "主体只填 shell，泵级、支撑和电机分开",
    )
    require(
        isinstance(op.get("parts"), dict)
        and {k: expand(str(v)) for k, v in op["parts"].items()}
        == {k: sorted(v) for k, v in row["parts"].items() if k != "shell"},
        "附属部件缺失或归属不符",
    )
    require(
        [op.get("in"), op.get("out")] == row["connections"],
        "管口未接真实端面或方向不符",
    )
    require(
        not any(
            o.get("tag") == row["tag"]
            or set(row["words"]).intersection(o.get("words", []))
            for o in objects
        ),
        "位号已占用",
    )
    o = entity(
        g.s.paths[keys[0]],
        "pump",
        row["tag"],
        parts=row["parts"],
        portBasis=row["axis"],
        drive=row["drive"],
    )
    return dict(
        o,
        source="Agent",
        form="assembly",
        paths=[g.s.paths[i]["id"] for i in keys],
        words=row["words"],
        ports=row["ports"],
        bbox=row["box"],
    )


def spec(ids):
    return ",".join(map(str, sorted(ids)))


def proposal(r):
    return {
        "kind": "build",
        "type": "pump",
        "pens": spec(r["parts"]["shell"]),
        "parts": {k: spec(v) for k, v in r["parts"].items() if k != "shell"},
        "tag": r["tag"],
        "in": r["connections"][0],
        "out": r["connections"][1],
    }


def hints(g, box, used, offset):
    out = {}
    seen = set()
    for k, r in plan(g).items():
        ids = members(r) + r["drive"] + r["connections"]
        if used.intersection(ids) or not contains(box, *center(r["box"])):
            continue
        if offset > 0:
            offset -= 1
            continue
        if len(out) >= 12:
            break
        out[str(k)] = dict(
            box=r["box"],
            tag=r["tag"],
            parts=r["parts"],
            drive=r["drive"],
            ports=r["ports"],
            lines=r["connections"],
        )
        seen.update(ids)
    return out, seen


def feedback(g, op, used, seen):
    from pen_review import expand

    try:
        chosen = set(expand(str(op.get("pens", ""))))
    except ValueError:
        return {}
    matches = []
    for k, r in plan(g).items():
        body = set(members(r))
        if not chosen.intersection(body | set(r["drive"])):
            continue
        if not (body | set(r["drive"] + r["connections"])) <= seen:
            continue
        matches.append(
            dict(
                owner="E" + str(k),
                shell=r["parts"]["shell"],
                removeFromShell=sorted(chosen - set(r["parts"]["shell"])),
                separate={key: v for key, v in r["parts"].items() if key != "shell"},
                tag=r["tag"],
                lines=r["connections"],
                motor=r["drive"],
                occupied=sorted(body & used),
            )
        )
    if matches:
        return dict(groups=matches[:3])
    if not chosen <= seen:
        return {}
    if len(chosen) == 1 and next(iter(chosen)) in g.closed:
        k = next(iter(chosen))
        return dict(contour=g.inspect(k))
    paths = chosen.intersection(g.edges)
    if not paths or len(paths) > 32:
        return {}
    loose = []
    for k in sorted(paths):
        for pt in [g.edges[k][0], g.edges[k][-1]]:
            if k in g.closed or any(hits(pt, g.edges[j], g.eps) for j in paths - {k}):
                continue
            loose.append(
                [
                    k,
                    pt,
                    [
                        j
                        for j in sorted(seen.intersection(g.edges) - paths - used)
                        if hits(pt, g.edges[j], g.eps)
                    ][:4],
                ]
            )
    return dict(
        closed=sorted(paths.intersection(g.closed)),
        loose=loose[:5],
        occupied=sorted(used & chosen),
    )


def automatic(g, graph, objects, taken):
    from branch_edits import drive
    from plant import short

    for k, r in plan(g).items():
        try:
            obj = assemble(g, r, proposal(r), g.edges.keys(), taken, objects)
            (motor,) = drive(
                g.s,
                dict(graph, objects=objects + [obj]),
                short(obj["id"]),
                [g.s.paths[i] for i in r["drive"]],
                g.span * 0.0002,
            )
        except ValueError:
            continue
        objects.extend([dict(obj, source="程序"), dict(motor, source="程序")])
        taken.update(members(r) + r["drive"] + r["connections"])
    for k, p in g.closed.items():
        if k in taken:
            continue
        tags = [
            t
            for t, b, ids in g.aligned(p["bbox"])
            if contains(p["bbox"], *center(b))
            and len(g.names.get(t, [])) == 1
            and g.names[t][0][0] == "aerator"
        ]
        if len(tags) != 1:
            continue
        row = g.inspect(k)
        x, y, u, v = p["bbox"]
        inputs = [
            int(i)
            for i, pt in row["ends"].items()
            if abs(pt[0] - x) < g.eps
            and "PIPE" in g.s.paths[int(i)].get("layer", "").upper()
        ]
        outputs = [
            int(i)
            for i, pt in row["ends"].items()
            if abs(pt[1] - v) < g.eps
            and "PIPE" in g.s.paths[int(i)].get("layer", "").upper()
        ]
        if len(inputs) != 1 or len(outputs) != 1:
            continue
        try:
            obj = g.build(
                {
                    "type": "aerator",
                    "pens": str(k),
                    "tag": tags[0],
                    "in": inputs[0],
                    "out": outputs[0],
                },
                g.edges.keys(),
                taken,
                objects,
            )
        except ValueError:
            continue
        obj["evidence"]["portBasis"] = "leftBottom"
        objects.append(dict(obj, source="程序"))
        taken.update([k, *inputs, *outputs])
