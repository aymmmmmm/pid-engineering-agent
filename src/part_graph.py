"""按边界实接、包含与独立文字核对设备部件。几何接触本身不证明介质流向。"""

from collections import defaultdict
from math import dist
import re
from commit_raw import require
from field_geometry import segment
from outline_objects import entity, vote
from runtime import center, contains, dimensions, union, distance_to_segment
from sheet import number
from sheet_regions import excluded
from port_contact import along_edge, departs
from tags import normalize_tag

TAG = r"(?:\d{1,4}[- ]?)?[A-Z]{1,6}[- ]?\d{2,6}[A-Z]?"
NON_PROCESS = (
    r"SIGNAL|INSTR|(?:^|[-_| ])(?:SGL|ELE|SIG|ANNO|DIM|WIRE|TAG|TXT)(?:[-_| ]|$)"
)


def boundary(p):
    """展开单条轮廓。曲线采样点只用于接触检查，重绘仍使用原笔。"""
    if not p.get("strokeWidth") or p["dash"] or p["fill"] != "none":
        return []
    if "subpaths" in p and sum(bool(sp["hasLength"]) for sp in p["subpaths"]) != 1:
        return []
    if "C" not in p["commands"]:
        return segment(p)
    vs = []
    for cmd, tail in re.findall(r"([MLCZ])([^MLCZ]*)", p["commands"]):
        v = list(map(float, tail.split()))
        if cmd == "M" and vs:
            break
        if cmd in "ML":
            vs.append(tuple(v))
        elif cmd == "Z":
            vs.append(vs[0])
        elif cmd == "C":
            a = vs[-1]
            for j in range(1, 13):
                t = j / 12
                vs.append(
                    tuple(
                        (1 - t) ** 3 * a[i]
                        + 3 * t * (1 - t) ** 2 * v[i]
                        + 3 * t * t * (1 - t) * v[i + 2]
                        + t**3 * v[i + 4]
                        for i in range(2)
                    )
                )
    return vs


def hits(point, vs, eps):
    return any(distance_to_segment(point, a, b) <= eps for a, b in zip(vs, vs[1:]))


def inside(pt, vs):
    x, y = pt
    return (
        sum(
            1
            for (a, b), (c, d) in zip(vs, vs[1:])
            if (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b)
        )
        % 2
        == 1
    )


def labels(s):
    words = list(s.words.values())
    for q in words:
        text = normalize_tag(q["text"])
        if re.fullmatch(TAG, text):
            yield text, q["bbox"], [q["id"]]
        elif re.fullmatch(r"[A-Z]{1,5}", text):
            x, y = center(q["bbox"])
            h = dimensions(q["bbox"])[1]
            below = [
                v
                for v in words
                if re.fullmatch(r"\d{2,6}[A-Z]?", v["text"])
                and abs(center(v["bbox"])[0] - x) < 0.6 * h
                and 0.5 * h < center(v["bbox"])[1] - y < 1.85 * h
            ]
            if len(below) == 1:
                v = below[0]
                yield (
                    text + "-" + v["text"],
                    union([q["bbox"], v["bbox"]]),
                    [q["id"], v["id"]],
                )
    for q in s.raw["adaptive"].get("labelRuns", []):
        text = normalize_tag(vote(q))
        if re.fullmatch(TAG, text):
            yield text, q["bbox"], []


def category(tag):
    code = re.sub("[^A-Z]", "", re.sub(r"\d+[A-Z]?$", "", normalize_tag(tag)))
    if re.fullmatch("P|PMP|PU|PP[A-Z]?|[A-Z]{1,3}P", code):
        return "pump"
    if code in ("T", "TK", "TNK", "V", "RES"):
        return "tank"
    if code in ("FM", "FE", "FIT", "FT"):
        return "meter"
    if re.fullmatch("[A-Z]{0,3}V", code):
        return "valve"
    return "instrument"


class Geometry:
    def __init__(self, s):
        self.s = s
        self.span = max(s.box)
        self.eps = self.span / 7000
        self.regions = getattr(s, "excluded_regions", [])
        self.labels = list(labels(s))
        self.ownership = s.raw["adaptive"].get("ownership", False)
        from ownership import equipment_names

        self.names = equipment_names(self) if self.ownership else {}
        self.edges = {}
        self.closed = {}
        self.tips = defaultdict(list)
        self.rows = {}
        self.letters = []
        for k, p in s.paths.items():
            w, h = dimensions(p["bbox"])
            if max(w, h) < self.eps * 2 or excluded(p["bbox"], self.regions):
                continue
            v = boundary(p)
            if len(v) < 2:
                continue
            self.edges[k] = v
            if pump_letter(v):
                self.letters.append(k)
            if len(v) >= 4 and dist(v[0], v[-1]) < self.eps:
                if min(w, h) > 0.003 * self.span and max(w, h) < 0.75 * self.span:
                    self.closed[k] = p
            elif (
                len(v) <= 8
                and "C" not in p["commands"]
                and not re.search(NON_PROCESS, p.get("layer", ""), re.I)
            ):
                for a, b in [(v[0], v[1]), (v[-1], v[-2])]:
                    if (
                        min(abs(a[0] - b[0]), abs(a[1] - b[1])) < self.eps
                        and dist(a, b) > self.eps * 5
                    ):
                        self.tips[round(a[0] / self.span * 100)].append((k, a, b))

    def contacts(self, k, shell=None):
        box = self.s.paths[k]["bbox"]
        v = self.edges[k]
        for j in range(
            round(box[0] / self.span * 100) - 1, round(box[2] / self.span * 100) + 2
        ):
            for line, a, b in self.tips[j]:
                if (
                    line == k
                    or not contains(box, *a, self.eps)
                    or not hits(a, v, self.eps)
                ):
                    continue
                sample = tuple(
                    x + (z - x) * min(1, 4 * self.eps / dist(a, b))
                    for x, z in zip(a, b)
                )
                if (shell is not None and inside(sample, shell)) or (
                    k in self.closed and inside(sample, v)
                ):
                    continue
                if hits(sample, v, self.eps):
                    # 切线在起步处仍贴着弧线。沿直边重描的不算，
                    # 其余按整笔是否离壳判断，壳内、穿壳和回接的仍排除。
                    outlines = [v] if shell is None else [v, shell]
                    if along_edge(sample, b, outlines, self.eps) or not departs(
                        a, b, outlines, self.eps, box
                    ):
                        continue
                yield line, a

    def aligned(self, box):
        x, y, r, b = box
        w, h = dimensions(box)
        for tag, rect, ids in self.labels:
            u, t = center(rect)
            # 远处设备表、侧旁仪表及其他列的标签不属于这个实体。
            if (
                x <= u <= r
                and y <= t <= b
                or (
                    abs(u - (x + r) / 2) < min(w * 0.65, 0.013 * self.span)
                    and 0 < t - b < min(0.04 * self.span, 1.8 * max(w, h))
                )
            ):
                yield tag, rect, ids

    def inspect(self, k):
        if k in self.rows:
            return self.rows[k]
        p = self.closed[k]
        box = p["bbox"]
        w, h = dimensions(box)
        contacts = dict(self.contacts(k))
        drives = []
        for shaft, a in contacts.items():
            v = self.edges[shaft]
            if len(v) != 2 or abs(v[0][0] - v[1][0]) > self.eps:
                continue
            end = v[1] if v[0] == a else v[0]
            if end[1] >= a[1]:
                continue
            for j, q in self.closed.items():
                if (
                    j != k
                    and contains(q["bbox"], *end, self.eps)
                    and hits(end, self.edges[j], self.eps)
                    and any(
                        word["text"] == "M"
                        and contains(q["bbox"], *center(word["bbox"]))
                        for word in self.s.words.values()
                    )
                ):
                    drives.append([j, shaft])
        for _, shaft in drives:
            contacts.pop(shaft, None)
        tags = list(self.aligned(box))
        result = dict(
            box=[round(z, 2) for z in box],
            ends={str(i): list(a) for i, a in contacts.items()},
        )
        if 0.9 * h < w < 1.1 * h:
            glyph = [
                i
                for i in self.letters
                if dist(center(self.s.paths[i]["bbox"]), center(box)) < w * 0.15
                and all(inside(z, self.edges[k]) for z in self.edges[i])
            ]
            if len(glyph) == 1:
                result["P"] = glyph[0]
        if tags:
            result["labels"] = [t[0] for t in tags]
        if tags and self.ownership:
            names = {
                t: self.names[t][0][0]
                for t, b, ids in tags
                if len(self.names.get(t, [])) == 1
                and not set(ids).intersection(self.names[t][0][1])
            }
            if names:
                result["equipment"] = names
        if drives:
            result["drives"] = drives
        if p.get("layer"):
            result["layer"] = p["layer"].split("|")[-1]
        self.rows[k] = result
        return result

    def browse(self, box, used, offset):
        rows = []
        for k, p in self.closed.items():
            if (
                k in used
                or not contains(box, *center(p["bbox"]))
                or re.search(NON_PROCESS, p.get("layer", ""), re.I)
            ):
                continue
            r = self.inspect(k)
            if not r["ends"] and not r.get("labels") and not r.get("drives"):
                continue
            rows.append((k, r))
        rows.sort(
            key=lambda item: (
                not bool(item[1].get("equipment")),
                not bool(item[1].get("drives") or item[1].get("P")),
                not bool(item[1].get("labels") and item[1]["ends"]),
                len(item[1]["ends"]) != 2,
                item[0],
            )
        )
        shown = dict(rows[offset : offset + 36])
        seen = set(shown)
        for r in shown.values():
            seen.update(map(int, r["ends"]))
            if "P" in r:
                seen.add(r["P"])
            for pair in r.get("drives", []):
                seen.update(pair)
        if self.ownership:
            from ownership import hints

            groups, extra = hints(self, box, used, offset)
            return dict(
                assemblies=groups,
                pens=sorted(seen | extra),
                shells=shown,
                total=len(rows),
            )
        return dict(pens=sorted(seen), shells=shown, total=len(rows))

    def join(self, keys):
        """多笔壳体只允许首尾相接的单环，拒绝不相干的笔或旁支。"""
        require(
            keys and all(k in self.edges for k in keys), "外壳必须是可核验的实线原笔"
        )
        v = list(self.edges[keys[0]])
        pending = keys[1:]
        while pending:
            require(dist(v[-1], v[0]) > self.eps, "外壳已经闭合，不能继续拼接")
            choices = [
                (i, part)
                for i in pending
                for part in (self.edges[i], self.edges[i][::-1])
                if dist(v[-1], part[0]) <= self.eps
            ]
            require(len(choices) == 1, "边界断开或多解，请将附属件移到 parts")
            i, part = choices[0]
            v.extend(part[1:])
            pending = [j for j in pending if j != i]
        require(len(v) >= 4 and dist(v[0], v[-1]) <= self.eps, "外壳没有闭合")
        area = abs(sum(a * d - b * c for (a, b), (c, d) in zip(v, v[1:]))) / 2
        require(area > self.eps**2 * 40, "外壳面积过小")
        return v

    def build(self, op, seen, used, objects):
        from pen_review import expand

        kind = op["type"]
        require(
            kind in ("pump", "tank", "meter", "instrument", "valve")
            or self.ownership
            and kind in ("aerator", "blower"),
            "不支持的对象类别",
        )
        keys = expand(str(op["pens"]))
        if self.ownership:
            from ownership import plan, assemble, members

            for r in plan(self).values():
                if set(keys).intersection(members(r) + r["drive"]):
                    return assemble(self, r, op, seen, used, objects)
        parts = op.get("parts", {})
        require(
            isinstance(parts, dict) and set(parts) <= {"internal", "support", "nozzle"},
            "parts 仅接受 internal、support、nozzle",
        )
        roles = {role: expand(str(ids)) for role, ids in parts.items()}
        body = keys + [i for group in roles.values() for i in group]
        require(
            len(body) == len(set(body)) <= 32
            and set(body) <= seen
            and not used.intersection(body),
            "须逐笔查看，部件不能重复、越界或被占用",
        )
        shell = self.join(keys)
        box = union(self.s.paths[i]["bbox"] for i in keys)
        require(not excluded(box, self.regions), "原笔位于图例或表格")
        for role, ids in roles.items():
            for k in ids:
                v = self.edges.get(k, [])
                require(v, "部件缺少可核验原笔")
                if role == "internal":
                    require(
                        all(inside(a, shell) or hits(a, shell, self.eps) for a in v),
                        "内部部件越过主体边界",
                    )
                else:
                    require(
                        any(hits(a, shell, self.eps) for a in v)
                        and max(dimensions(self.s.paths[k]["bbox"]))
                        < 1.5 * max(dimensions(box)),
                        "附属件必须实际接触外壳",
                    )
        labels = []
        for q in self.aligned(box):
            names = self.names.get(q[0], [])
            known = len(names) == 1 and not set(q[2]).intersection(names[0][1])
            if known and contains(box, *center(q[1])):
                require(
                    kind == names[0][0],
                    "设备表中的类型为 " + names[0][0] + "，位号 " + q[0],
                )
            if (names[0][0] if known else category(q[0])) == kind:
                labels.append(q)
        if kind in ("aerator", "blower"):
            require(
                len(labels) == 1 and len(self.names.get(labels[0][0], [])) == 1,
                "缺少唯一设备表名称与位号",
            )
        tag = op.get("tag", "")
        if tag:
            require(
                len(labels) == 1 and labels[0][0] == tag,
                "位号不唯一、与主体错列或类别不匹配",
            )
        if len(labels) == 1:
            tag, rect, words = labels[0]
        else:
            words = []
        if tag:
            require(
                not any(
                    o["tag"] == tag or set(o.get("words", [])).intersection(words)
                    for o in objects
                ),
                "位号或文字已归属其他对象",
            )
        ports = []
        for side in ("in", "out"):
            i = op.get(side)
            if i is None:
                continue
            if i == "bottom" and side == "in":
                x, y, r, b = box
                require(
                    kind == "pump"
                    and b - y > 3 * (r - x)
                    and tag
                    and any(
                        other not in body
                        and contains(p["bbox"], (x + r) / 2, b)
                        and p["bbox"][1] > y
                        and dimensions(p["bbox"])[0] > 3 * (r - x)
                        for other, p in self.closed.items()
                    ),
                    "底部吸入口必须有浸没和独立位号证据",
                )
                point = ((x + r) / 2, b)
                require(hits(point, shell, self.eps), "底面未接触主体")
                i = keys[0]
            else:
                require(
                    type(i) == int and i in seen and i not in body and i not in used,
                    "管口需要已查看且未占用的外接管原笔",
                )
                matches = set()
                for j in keys + roles.get("nozzle", []):
                    matches.update(
                        a
                        for line, a in self.contacts(j, shell)
                        if line == i
                        and not inside(
                            self.edges[i][-1 if self.edges[i][0] == a else 0], shell
                        )
                    )
                require(len(matches) == 1, "没有唯一相接的外管端点，不能用穿线代替管口")
                point = next(iter(matches))
            require(
                not any(
                    p["source"] == self.s.paths[i]["id"]
                    or dist(point, p["point"]) <= self.eps
                    for p in ports
                ),
                "进出口重复",
            )
            ports.append(
                dict(direction=side, source=self.s.paths[i]["id"], point=list(point))
            )
        if kind == "pump" and len(keys) == 1 and keys[0] in self.closed:
            row = self.inspect(keys[0])
            require(
                not row.get("P") or row["P"] in roles.get("internal", []),
                "必须包含轮廓内的 P 笔画",
            )
            require(
                not any(
                    port["source"] == self.s.paths[i]["id"]
                    for _, i in row.get("drives", [])
                    for port in ports
                ),
                "驱动轴不可当作管口",
            )
        if self.ownership and kind in ("valve", "meter", "tank", "instrument"):
            require(tag, "缺少独立类别证据，不能仅凭两个接点认定设备")
        if self.s.raw["adaptive"].get("fieldSurvey") and kind == "pump":
            from field_survey import check_media

            check_media(self.s, keys, ports)
            for port in ports:
                layer = self.s.paths[number(port["source"])].get("layer") or ""
                require(
                    not re.search(r"EQUI.*PUMP|SHAFT", layer, re.I),
                    "设备轴线不可充当外接管，请核对介质原笔",
                )
            require(
                tag
                or roles.get("internal")
                and any(pump_letter(self.edges[i]) for i in roles["internal"]),
                "缺少泵位号或内部 P 形标志，接点不足以证明是泵",
            )
        require(tag or len(ports) == 2, "未关联位号的对象需要两个独立实接管口")
        require(kind != "pump" or len(ports) == 2, "泵需要进出两个管口")
        require(
            not any(
                re.search(NON_PROCESS, self.s.paths[k].get("layer", ""), re.I)
                for k in keys
            ),
            "不能把标注或信号线当主体",
        )
        obj = entity(
            self.s.paths[keys[0]],
            kind,
            tag,
            [] if words or not tag else [dict(field="run", bbox=rect)],
            parts=dict(shell=keys, **roles),
            portBasis="selected",
        )
        if tag and len(self.names.get(tag, [])) == 1:
            obj["evidence"]["scheduleWords"] = self.names[tag][0][1]
        return dict(
            obj,
            paths=[self.s.paths[k]["id"] for k in body],
            bbox=union(self.s.paths[k]["bbox"] for k in body),
            ports=ports,
            words=words,
            form="assembly",
            source="Agent",
        )


def geometry(s):
    if not hasattr(s, "part_geometry"):
        s.part_geometry = Geometry(s)
    return s.part_geometry


def pump_letter(v):
    if not 7 <= len(v) <= 40:
        return False
    x, y, r, b = union([(*p, *p) for p in v])
    w, h = r - x, b - y
    if not 0.35 * h < w < 0.95 * h:
        return False
    return (
        dist(v[0], (x, b)) < 0.1 * h
        and dist(v[1], (x, y)) < 0.1 * h
        and abs(v[-1][0] - x) < 0.1 * w
        and 0.35 * h < v[-1][1] - y < 0.7 * h
        and all(q[1] <= y + 0.75 * h for q in v[1:])
    )


def program_parts(s, g):
    """只在有唯一文字或内部符号、方向和接管证据时自动提交。"""
    from branch_edits import drive
    from pen_review import occupied
    from plant import short

    geo = geometry(s)
    taken = occupied(g)
    objects = g["objects"].copy()
    if geo.ownership:
        from ownership import automatic

        automatic(geo, g, objects, taken)
    for k, p in geo.closed.items():
        if k in taken or re.search(NON_PROCESS, p.get("layer", ""), re.I):
            continue
        info = geo.inspect(k)
        ends = info["ends"]
        op = dict(type="pump", pens=str(k))
        if (
            len(ends) == 1
            and len(info.get("drives", [])) == 1
            and len(info.get("labels", [])) == 1
        ):
            op.update({"in": "bottom", "out": int(next(iter(ends)))})
        elif len(ends) == 2 and info.get("P"):
            x, y = center(p["bbox"])
            inlet = [
                int(i) for i, (a, b) in ends.items() if abs(b - y) < geo.eps and a < x
            ]
            outlet = [
                int(i) for i, (a, b) in ends.items() if abs(a - x) < geo.eps and b < y
            ]
            if len(inlet) != 1 or len(outlet) != 1:
                continue
            op.update(
                {
                    "in": inlet[0],
                    "out": outlet[0],
                    "parts": {"internal": str(info["P"])},
                }
            )
        else:
            continue
        try:
            obj = geo.build(op, geo.edges.keys(), taken, objects)
            obj.update(source="程序")
            obj["evidence"]["portBasis"] = (
                "submerged" if op["in"] == "bottom" else "axialIntake"
            )
            objects.append(obj)
            taken.update(number(pid) for pid in obj["paths"])
            taken.update(number(v["source"]) for v in obj["ports"])
            if info.get("drives"):
                pair = info["drives"][0]
                if not taken.intersection(pair):
                    (motor,) = drive(
                        s,
                        dict(g, objects=objects),
                        short(obj["id"]),
                        [s.paths[i] for i in pair],
                        max(s.box) * 0.0002,
                    )
                    objects.append(dict(motor, source="程序"))
                    taken.update(pair)
        except ValueError:
            continue
    return objects
