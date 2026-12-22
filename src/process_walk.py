"""沿实接端面量取直管、箭头和中断处。调用者选择起点、沿途实体和接续方向。"""

from collections import defaultdict
from math import dist
import re

from commit_raw import require
from equipment import Symbols
from field_survey import SIGNAL, check_media
from outline_objects import entity
from part_graph import boundary, hits
from runtime import center, dimensions, union, contains, vertices
from sheet import number
from sheet_regions import excluded


def profile(v, axis, eps):
    """取轴向两端面的宽度和中心。单个尖顶不能成为第二个阀口。"""
    groups = defaultdict(set)
    for p in v:
        groups[p[axis]].add(p[1 - axis])
    faces = []
    for x in [min(groups), max(groups)]:
        a, b = min(groups[x]), max(groups[x])
        q = (x, round((a + b) / 2, 2))
        faces.append((q if not axis else q[::-1], b - a))
    (a, w), (b, h) = faces
    if dist(a, b) > eps and abs(a[1 - axis] - b[1 - axis]) <= eps:
        return faces


def form(v, axis, eps):
    faces = profile(v, axis, eps)
    if not faces:
        return
    (a, w), (b, h) = faces
    if min(w, h) <= eps:
        return
    diagonals = [
        (p, q) for p, q in zip(v, v[1:]) if min(abs(p[i] - q[i]) for i in (0, 1)) > eps
    ]
    if not diagonals:
        return
    if abs(w - h) <= eps and any(
        abs(p[1 - axis] - q[1 - axis]) >= w - eps for p, q in diagonals
    ):
        return "valve"
    if (
        min(w, h) < 0.85 * max(w, h)
        and len(diagonals) in (1, 2)
        and len(set(v)) == 4
        and all(abs(p[axis] - q[axis]) >= dist(a, b) - eps for p, q in diagonals)
    ):
        return "reducer"


def upper_connections(s, body, eps):
    """两侧斜边、共用顶边与填充管带相接，核对泵头出口。"""
    shell = boundary(s.paths[number(body["paths"][0])])
    if len(shell) != 2:
        return
    w, h = dimensions(body["bbox"])
    sides = defaultdict(list)
    bars = []
    bands = []
    for k, p in s.paths.items():
        if (
            p["dash"]
            or SIGNAL.search(p.get("layer") or "")
            or excluded(p["bbox"], s.excluded_regions)
        ):
            continue
        a, b, c, d = p["bbox"]
        if (
            b > shell[0][1] + eps
            or d < shell[0][1] - 4 * h
            or a > shell[1][0] + w
            or c < shell[0][0] - w
        ):
            continue
        if p["fill"] != "none":
            vs = {v for path in vertices(p) for v in path}
            if (
                c - a > w
                and eps < d - b < h * 0.4
                and vs == {(x, y) for x in (a, c) for y in (b, d)}
            ):
                bands.append((k, (a, (b + d) / 2), (c, (b + d) / 2), d - b))
            continue
        v = boundary(p)
        if len(v) != 2:
            continue
        if b == d and 0.25 * w < c - a < w:
            bars.append((k, *sorted(v)))
        for j, pt in enumerate(sorted(shell)):
            for src, end in [v, v[::-1]]:
                if (
                    dist(src, pt) < eps
                    and h < src[1] - end[1] < 4 * h
                    and (1 - 2 * j) * (end[0] - src[0]) > eps
                ):
                    sides[j].append((k, end))
    for left, x in sides[0]:
        for right, y in sides[1]:
            for cap, a, b in bars:
                if dist(x, a) > eps or dist(y, b) > eps:
                    continue
                for rim, u, v in bars:
                    if not a[0] > u[0] or not b[0] < v[0] or not eps < u[1] - a[1] < h:
                        continue
                    for k, first, last, width in bands:
                        for q, t, z in [(v, first, last), (u, last, first)]:
                            if dist(q, t) <= width * 0.55:
                                yield dict(
                                    parts=[left, right, cap, rim], out=t, band=k, far=z
                                )


class Survey:
    def __init__(self, s):
        self.s = s
        self.eps = max(s.box) / 6000
        self.lines = {}
        self.shapes = {}
        self.ends = defaultdict(list)
        self.tips = {}
        self.faces = defaultdict(list)
        self.exits = {}
        for i, p in s.paths.items():
            if SIGNAL.search(p.get("layer") or "") or excluded(
                p["bbox"], s.excluded_regions
            ):
                continue
            v = boundary(p)
            if len(v) < 2:
                continue
            size = max(dimensions(p["bbox"]))
            if (
                len(v) == 2
                and min(dimensions(p["bbox"])) < self.eps
                and size > max(s.box) / 260
            ):
                self.lines[i] = v
                for a in v:
                    self.ends[a].append(i)
            elif size < max(s.box) * 0.065 and size > 3 * self.eps:
                self.shapes[i] = v

        def snap(p):
            matches = [q for q in self.ends if dist(p, q) <= self.eps]
            return matches[0] if len(matches) == 1 else p

        for i, v in self.shapes.items():
            if "C" in s.paths[i]["commands"]:
                continue
            for axis in (0, 1):
                faces = profile(v, axis, self.eps)
                if not faces:
                    continue
                (a, w), (b, h) = faces
                a, b = snap(a), snap(b)
                if (
                    len(set(v)) == 3
                    and v[0] == v[-1]
                    and min(w, h) == 0
                    and max(w, h) > self.eps
                ):
                    base, tip = (a, b) if w else (b, a)
                    if 0.6 < dist(base, tip) / max(w, h) < 3:
                        self.tips[tip] = base, i
                if w and h and form(v, axis, self.eps):
                    for u, t in [(a, b), (b, a)]:
                        if t in self.ends:
                            self.faces[u].append((i, t, axis))
                if (
                    w
                    and not h
                    and len(set(v)) >= 5
                    and a in self.ends
                    and dist(a, b) > w
                ):
                    labels = [
                        q
                        for q in s.words.values()
                        if contains(s.paths[i]["bbox"], *center(q["bbox"]))
                        and re.fullmatch(r"[A-Z0-9][-A-Z0-9.]*\d[A-Z0-9]*", q["text"])
                    ]
                    if len(labels) == 1:
                        self.exits[a] = (i, labels[0], b)
        engine = Symbols(s)
        engine.horizontal()
        self.roots = {}
        for o in engine.bodies:
            if any(
                excluded(s.paths[number(k)]["bbox"], s.excluded_regions)
                for k in o["paths"]
            ):
                continue
            root = number(o["id"])
            box = o["bbox"]
            w, h = dimensions(box)
            tags = [
                q
                for q in s.raw["texts"]
                if q["source"] in ("PDF text", "AutoCAD SHX")
                and re.fullmatch(r"(?:P|PMP|PU)-?\d{2,6}[A-Z]?", q["text"])
                and dist(center(box), center(q["bbox"])) < w * 1.3
            ]
            candidates = list(upper_connections(s, o, self.eps))
            for i, v in self.shapes.items():
                if len(v) != 5 or v[0] != v[-1]:
                    continue
                a, b, c, d = s.paths[i]["bbox"]
                if not (
                    0.55 * h < d - b < 1.6 * h
                    and 0 < c - a < 0.4 * h
                    and abs((b + d) / 2 - center(box)[1]) < self.eps
                ):
                    continue
                for outer, inner, side in [(c, a, 2), (a, c, 0)]:
                    pt = snap((outer, round((b + d) / 2, 2)))
                    if (
                        pt not in self.ends
                        or not 0 < (inner - box[side]) * (side - 1) < h
                    ):
                        continue
                    cap = boundary(s.paths[number(o["paths"][2 + side // 2])])
                    neck = [
                        j
                        for j, u in self.shapes.items()
                        if len(u) == 4
                        and all(hits(p, cap, self.eps) for p in [u[0], u[-1]])
                        and all(
                            abs(p[0] - inner) < self.eps and b < p[1] < d
                            for p in u[1:3]
                        )
                    ]
                    if len(neck) == 1 and len(self.ends[pt]) == 1:
                        candidates.append(dict(parts=neck + [i], out=pt))
            if len(candidates) == 1:
                self.roots[root] = dict(body=o, tags=tags, **candidates[0])

    def forks(self, segments, arrows):
        if not segments or not arrows or segments[-1][0] != arrows[-1]:
            return {}
        pt = segments[-1][2]
        visited = {k for k, _, _ in segments}
        return {
            k: {direction(pt, q): q for q in line if dist(q, pt) > self.eps}
            for k, line in self.lines.items()
            if k not in visited and hits(pt, line, self.eps)
        }

    def walk(self, root):
        require(root in self.roots, "起点没有实接的外管")
        pt = self.roots[root]["out"]
        if "band" in self.roots[root]:
            row = self.roots[root]
            return [], [(row["band"], pt, row["far"])], [], {}
        segments = []
        stops = []
        visited = set()
        arrows = []
        while len(visited) < 80:
            options = [k for k in self.ends.get(pt, ()) if k not in visited]
            if len(options) != 1:
                break
            i = options[0]
            visited.add(i)
            a, b = self.lines[i]
            end = b if a == pt else a
            piece = [(i, pt, end)]
            if end in self.tips and end not in self.faces:
                base, k = self.tips[end]
                require(hits(base, [pt, end], self.eps), "箭头方向与来管不符")
                arrows.append(k)
                piece = [(i, pt, base), (k, base, end)]
            elif pt in self.tips and hits(self.tips[pt][0], [pt, end], self.eps):
                raise ValueError("管段逆箭头")
            for tip, (base, k) in self.tips.items():
                if (
                    end not in self.faces
                    and base == end
                    and not hits(tip, [pt, end], self.eps)
                ):
                    require(hits(end, [pt, tip], self.eps), "箭头不沿来管")
                    piece.append((k, base, tip))
                    arrows.append(k)
                    end = tip
                    break
            segments.extend(piece)
            pt = end
            if pt in self.exits:
                break
            if any(k not in visited for k in self.ends.get(pt, ())):
                continue
            group = self.faces.get(pt)
            if not group:
                break
            require(len({q for _, q, _ in group}) == 1, "端面有多种接法")
            i, q, axis = group[0]
            require(
                abs(pt[1 - axis] - piece[-1][1][1 - axis]) <= self.eps, "管线未正接端面"
            )
            pens = [
                j
                for j, v in self.shapes.items()
                if self.s.paths[j]["bbox"] == self.s.paths[i]["bbox"] and len(v) <= 6
            ]
            if form(self.shapes[i], axis, self.eps) == "reducer":
                v = self.shapes[i]
                if v[0] != v[-1]:
                    closing = [
                        j
                        for j, u in self.shapes.items()
                        if len(u) == 2 and set(u) == {v[0], v[-1]}
                    ]
                    if len(closing) != 1:
                        break
                    pens += closing
            stops.append(
                dict(item=i, pens=pens, at=pt, to=q, axis=axis, index=len(segments))
            )
            pt = q
        outlets = {}
        if pt in self.exits:
            i, label, tip = self.exits[pt]
            outlets[i] = (label, segments, tip)
        else:
            for k, arms in self.forks(segments, arrows).items():
                for side, q in arms.items():
                    if q in self.exits:
                        i, label, tip = self.exits[q]
                        if hits(q, [pt, tip], self.eps):
                            require(i not in outlets, "同一接续框存在多条入管")
                            outlets[i] = (label, segments + [(k, pt, q)], tip)
        return stops, segments, arrows, outlets


def direction(p, q):
    if abs(q[0] - p[0]) > abs(q[1] - p[1]):
        return "right" if q[0] > p[0] else "left"
    return "down" if q[1] > p[1] else "up"


def survey(s):
    if not hasattr(s, "process_walk"):
        s.process_walk = Survey(s)
    return s.process_walk


def inspect(s, image, root, seen):
    from field_survey import montage

    table = survey(s)
    boxes = {}
    if root == 0:
        data = {}
        for k, row in list(table.roots.items())[:16]:
            boxes[k] = dict(
                box=union([row["body"]["bbox"]] + [t["bbox"] for t in row["tags"]])
            )
            data[k] = dict(
                shell=row["body"]["paths"],
                parts=row["parts"],
                at=row["out"],
                text=[t["text"] for t in row["tags"]],
            )
        result = dict(roots=data)
    else:
        row = table.roots[root]
        stops, segments, arrows, exits = table.walk(root)
        boxes[root] = dict(
            box=union([row["body"]["bbox"]] + [t["bbox"] for t in row["tags"]])
        )
        forks = table.forks(segments, arrows)
        if forks:
            exits = {}
        for k in [v["item"] for v in stops] + list(exits):
            boxes[k] = dict(box=s.paths[k]["bbox"])
        require(len(boxes) <= 24, "中断过多，分区查图")
        result = dict(
            junction=forks,
            root=root,
            parts=row["parts"],
            text=[t["text"] for t in row["tags"]],
            stops=stops,
            arrows=arrows,
            segments=segments,
            exits={
                k: dict(text=q["text"], via=edges[-1])
                for k, (q, edges, _) in exits.items()
            },
        )
        seen.add(root)
    return result, montage(image, s, boxes, symbols=boxes) if boxes else None


def branch(s, image, root, pen, side, seen):
    from field_survey import montage

    require(root in seen, "先查该起点原图")
    table = survey(s)
    _, segments, arrows, exits = table.walk(root)
    arms = table.forks(segments, arrows)
    require(pen in arms and side in arms[pen], "选择实际接入的主管原笔和方向")
    end = arms[pen][side]
    found = {
        k: q["text"]
        for k, (q, edges, _) in exits.items()
        if edges[-1][0] == pen and edges[-1][-1] == end
    }
    a, b = end
    size = max(s.box) * 0.028
    boxes = {k: dict(box=s.paths[k]["bbox"]) for k in found} or {
        pen: dict(box=(a - size, b - size, a + size, b + size))
    }
    seen.update((root, k) for k in found)
    return dict(end=end, exits=found), montage(image, s, boxes, symbols=boxes)


def materialize(s, op):
    t = survey(s)
    root = op["root"]
    row = t.roots[root]
    stops, segments, arrows, outlets = t.walk(root)
    require(op["parts"] == row["parts"], "逐一核实接管与端面 " + str(row["parts"]))
    tags = [q for q in row["tags"] if q["text"] == op["tag"]]
    require(
        len(tags) == 1 and len(row["tags"]) == 1, "设备编号必须与唯一相邻泵号逐字一致"
    )
    require(segments and (arrows or "band" in row), "未找到原管上的流向箭头")

    def port(i, point, direction):
        return dict(source=s.paths[i]["id"], point=list(point), direction=direction)

    body = row["body"]
    keys = [number(k) for k in body["paths"]] + row["parts"]
    pump = dict(
        body,
        paths=[s.paths[k]["id"] for k in keys],
        bbox=union(s.paths[k]["bbox"] for k in keys),
        tag=op["tag"],
        words=[tags[0]["id"]],
        ports=[port(segments[0][0], row["out"], "out")],
        source="Agent",
        evidence=dict(body["evidence"], topology="discharge", nozzle=row["parts"]),
    )
    if tags[0]["source"] == "AutoCAD SHX":
        pump["words"] = []
        pump["evidence"]["labels"] = [dict(tags[0], field="run")]
    check_media(s, keys, pump["ports"])
    if op["kind"] == "equip":
        pump["equipped"] = op
        return [pump], []
    target = op["exit"]
    require(target in outlets, "所选接续框并未实接或朝向相反")
    label, edges, tip = outlets[target]
    require(
        op["order"] == [r["item"] for r in stops],
        "请按流向逐个核对中间件，不能跳过端面",
    )
    require(len(op["types"]) == len(stops), "每个中断都需给出类别")
    require(
        len({p for _, a, b in edges for p in [a, b]}) == len(edges) + len(stops) + 1,
        "管段重复经过同一节点",
    )
    objects = [pump]
    lines = [
        dict(
            a=list(a),
            b=list(b),
            id=s.paths[i]["id"],
            flow=True,
            inferred=i not in arrows,
        )
        for i, a, b in edges
    ]
    for r, kind in zip(stops, op["types"]):
        k = r["item"]
        axis = r["axis"]
        v = t.shapes[k]
        require(
            form(v, axis, t.eps) == kind,
            f"原笔 {k} 类别不符，核对两端是否等宽、内部是否为交叉或斜挡板",
        )
        cut = r["index"]
        obj = entity(s.paths[k], kind, faces=[list(r["at"]), list(r["to"])])
        obj.update(
            source="Agent",
            form="inline",
            paths=[s.paths[j]["id"] for j in r["pens"]],
            ports=[
                port(edges[cut - 1][0], r["at"], "in"),
                port(edges[cut][0], r["to"], "out"),
            ],
        )
        objects.append(obj)
    end = entity(s.paths[target], "terminal", boundaryWords=[label])
    end.update(
        name=label["text"],
        source="Agent",
        role="out",
        captionIds=[label["id"]],
        ports=[port(edges[-1][0], edges[-1][2], "in")],
    )
    pump["discharge"] = dict(op, arrows=arrows)
    return objects + [end], lines


def apply(s, g, op, seen):
    from drawing_tools import rebuild_all

    require(op["root"] in seen, "先用 process_walk 查看该起点和沿线原图")
    if op["kind"] == "discharge":
        t = survey(s)
        _, segments, arrows, _ = t.walk(op["root"])
        require(
            not t.forks(segments, arrows) or (op["root"], op["exit"]) in seen,
            "必须先用 take_branch 选择主管方向并看见实际出口",
        )
    added, lines = materialize(s, op)
    ids = [o["id"] for o in added]
    # 只能替换原先由图面判读生成、尚未连入工程关系的重合实体。
    replaced = []
    kept = []
    shared = {p for o in added[1:-1] for p in o["paths"]} | {e["id"] for e in lines}
    faces = [{tuple(p["point"]) for p in o["ports"]} for o in added[1:-1]]
    connected = {
        e[k]
        for e in g["links"] + g.get("auxiliaryLinks", []) + g.get("instrumentLinks", [])
        for k in ("src", "dst")
    }

    for obj in g["objects"]:
        if obj["id"] == ids[0]:
            require(
                obj["kind"] == "pump"
                and set(obj["paths"]) <= set(added[0]["paths"])
                and not obj.get("discharge")
                and obj["ports"] in ([], added[0]["ports"])
                and obj["tag"] in ("", op["tag"]),
                "已有设备或路线冲突，先检查正式图",
            )
        elif (
            shared.intersection(obj["paths"])
            or {tuple(p["point"]) for p in obj["ports"]} in faces
        ):
            require(
                obj["source"] == "Agent"
                and obj.get("evidence", {}).get("observed")
                and obj["id"] not in connected
                and not obj.get("tag")
                and obj["kind"] in ("valve", "reducer", "meter"),
                "已有正式连接或标注，不能覆盖",
            )
            replaced.append(number(obj["id"]))
        elif obj != added[-1]:
            kept.append(obj)
    require(
        sorted(op.get("replace", [])) == sorted(replaced),
        "重合的未连接实体 "
        + str(replaced)
        + "，核实箭头、端面及重复描线后，可用 replace 指定全部冲突编号重新试装",
    )
    require(
        not {p for o in kept for p in o["paths"]}.intersection(
            p for o in added for p in o["paths"]
        ),
        "主体或端面已归属其他对象",
    )
    require(
        not any(
            o["tag"] == op["tag"] or set(o["words"]) & set(added[0]["words"])
            for o in kept
        ),
        "位号已归属其他对象",
    )
    require(added[0] not in g["objects"], "该设备已补全")
    result = rebuild_all(s, kept + added)
    if lines:
        require(any(r["order"] == ids for r in result["delivery"]), "完整路线未贯通")
    return result


def verified_lines(s, objects, existing):
    current = {o["id"]: o for o in objects}
    used = {e["id"] for e in existing}
    lines = []
    for obj in objects:
        if "discharge" not in obj and "equipped" not in obj:
            continue
        expected, edges = materialize(s, obj.get("discharge") or obj["equipped"])
        require(
            obj == expected[0] and all(current.get(o["id"]) == o for o in expected),
            "路线原笔、管口或对象不一致",
        )
        require(not used.intersection(e["id"] for e in edges), "路线占用了既有管段")
        for edge in edges:
            if edge not in lines:
                lines.append(edge)
    # 多条支管共用一根原笔时，在已确认汇入点切段，只保留一次公共管段。
    from collections import Counter

    counts = Counter(e["id"] for e in lines)
    result = []
    for e in lines:
        if counts[e["id"]] == 1:
            result.append(e)
            continue
        a, b = e["a"], e["b"]
        points = sorted(
            {
                tuple(q)
                for other in lines
                if other["id"] == e["id"]
                for q in [other["a"], other["b"]]
                if hits(q, [a, b], 0.001)
            },
            key=lambda q: dist(q, a),
        )
        for u, v in zip(points, points[1:]):
            piece = dict(e, a=list(u), b=list(v))
            require(dict(piece, a=list(v), b=list(u)) not in result, "主管存在相反流向")
            if piece not in result:
                result.append(piece)
    return result
