"""从同一版工程对象、原笔和端点图生成可查询的管线证据。"""

from collections import defaultdict
from math import dist

from commit_raw import require
from plant import gaps, paths, short
from line_edits import active_lines
from raw_page import by_id
from runtime import center, union
from sheet import number


def branches(lines, links):
    """仅检查工艺路径实际经过的结点，不能用两条线的包围框交叠推断相连。"""
    adjacent = defaultdict(lambda: defaultdict(set))
    for line in lines:
        a, b = tuple(line["a"]), tuple(line["b"])
        for at, other in ((a, b), (b, a)):
            adjacent[at][other].add(number(line["id"]))
    visited = {tuple(pt) for link in links for pt in link["points"]}
    return [
        dict(
            at=list(at),
            arms=[
                dict(to=list(p), pens=sorted(ids))
                for p, ids in sorted(adjacent[at].items())
            ],
        )
        for at in sorted(visited)
        if len(adjacent[at]) >= 3
    ]


def actuator_contacts(s, objects):
    """只记录同一原线段两端分别落在执行器侧面和出口的情况。"""
    outputs = defaultdict(list)
    for k, o in objects.items():
        if o.get("role") == "out":
            for p in o["ports"]:
                outputs[(p["source"], tuple(p["point"]))].append(k)
    result = []
    for k, o in objects.items():
        if o["kind"] != "valve" or not o.get("actuator"):
            continue
        x, y, r, b = o["actuator"]
        for line in s.lines:
            for tip, end in ((line["a"], line["b"]), (line["b"], line["a"])):
                if min(dist(tip, (a, (y + b) / 2)) for a in (x, r)) >= 0.48:
                    continue
                offset = round(abs(tip[1] - center(o["bbox"])[1]), 2)
                if offset < 0.48:
                    continue
                for target in outputs.get((line["id"], tuple(end)), ()):
                    result.append(
                        dict(
                            valve=k,
                            outlet=target,
                            pen=number(line["id"]),
                            at=list(tip),
                            offsetY=offset,
                            process=False,
                        )
                    )
    return result


def attachments(g):
    result = {}
    motors = [
        dict(
            motor=short(o["id"]),
            pump=short(o["peer"]),
            shaft=number(o["contacts"][0]["path"]),
        )
        for o in g["objects"]
        if o["kind"] == "motor" and o.get("peer")
    ]
    if motors:
        result["drives"] = motors
    taps = [
        dict(
            main=number(v["main"]),
            at=list(v["at"]),
            instrument=short(v["instrument"]),
            fitting=short(v["fitting"]),
            legs=list(map(number, v["legs"])),
        )
        for v in g.get("measurementBranches", [])
    ]
    if taps:
        result["measurementBranches"] = taps
    return result


def network(s, g):
    objects = by_id(g)
    from pipe_runs import records

    runs = records(s, g)
    faces = s.ports(g)
    tips = getattr(s, "recognition", {}).get("network", {}).get("openTips")
    return dict(
        **({"openPipeTips": [list(q) for q in tips]} if tips and g["links"] else {}),
        **({"unconfirmedPipeRuns": runs} if runs else {}),
        **attachments(g),
        routes=paths(g),
        openEnds=gaps(g),
        portConflicts=[k for k, f in faces.items() if f["conflict"]],
        junctions=branches(active_lines(s, g["objects"]), g["links"]),
        actuatorContacts=actuator_contacts(s, objects),
    )


def engineering_index(s, g):
    """只导出派生数据。真实管线方向来自 delivery，邻接本身不证明输送。"""
    objects = by_id(g)
    interpreted = [
        e
        for e in active_lines(s, g["objects"])
        if e.get("interpretation") and any(e["id"] in v["paths"] for v in g["links"])
    ]
    return dict(
        **({"interpretations": interpreted} if interpreted else {}),
        **network(s, g),
        **(
            {"excludedLines": s.rejected_runs}
            if getattr(s, "rejected_runs", [])
            else {}
        ),
        **(
            {"excludedTables": s.excluded_regions}
            if getattr(s, "excluded_regions", [])
            else {}
        ),
        objects={
            k: dict(
                kind=o["kind"],
                name=o.get("name", ""),
                tag=o.get("tag", ""),
                bbox=o["bbox"],
                pens=list(map(number, o["paths"])),
                ports=o["ports"],
                **(
                    {
                        "parts": o["evidence"]["parts"],
                        "portBasis": o["evidence"]["portBasis"],
                    }
                    if o.get("form") == "assembly"
                    else {}
                ),
                **(
                    {"future": o["evidence"]["future"]}
                    if "future" in o.get("evidence", {})
                    else {}
                ),
            )
            for k, o in objects.items()
        },
        segments=[
            dict(
                ends=[short(e["src"]), short(e["dst"])],
                pens=list(map(number, e["paths"])),
                points=e["points"],
                directed=e["flow"],
            )
            for e in g["links"]
        ],
        delivery=[
            dict(
                order=list(map(short, r["order"])),
                pens=list(map(number, r["paths"])),
                points=r["points"],
            )
            for r in g["delivery"]
        ],
    )


def inspect_object(s, g, key):
    objs = by_id(g)
    require(key in objs, "对象编号不存在")
    o = objs[key]
    boxes = [o["bbox"]]
    if o.get("actuator"):
        boxes.append(o["actuator"])
    related = [
        v for v in actuator_contacts(s, objs) if key in (v["valve"], v["outlet"])
    ]
    for v in related:
        boxes.extend([objs[v["valve"]]["bbox"], objs[v["outlet"]]["bbox"]])
    x, y, r, b = union(boxes)
    box = [max(0, x - 65), max(0, y - 65), min(s.box[2], r + 65), min(s.box[3], b + 65)]
    data = dict(
        id=key,
        kind=o["kind"],
        name=o.get("name", ""),
        tag=o.get("tag", ""),
        bbox=o["bbox"],
        pens=list(map(number, o["paths"])),
        ports=o["ports"],
        faces=s.ports(g).get(key),
        actuatorContacts=related,
        routes=[r for r in paths(g) if key in r],
    )
    related = [
        item
        for rows in attachments(g).values()
        for item in rows
        if key in item.values()
    ]
    if related:
        data["attachments"] = related
    if "evidence" in o:
        data["evidence"] = o["evidence"]
    return data, box


def repair_ops(s, g, keys):
    """仅重算用户选择的阀，要求每个端面至多一个真实管端。"""
    require(
        0 < len(keys) <= 40 and len(set(keys)) == len(keys), "选择一至四十个不重复的阀"
    )
    faces = s.ports(g)
    ops = []
    for k in keys:
        require(k in faces and faces[k]["conflict"], f"{k} 没有可校正的阀口冲突")
        left, right = faces[k]["left"], faces[k]["right"]
        require(
            max(len(left), len(right)) <= 1
            and left + right
            and not set(left) & set(right),
            f"{k} 阀口证据缺失或不唯一",
        )
        ops.append(dict(kind="ports", id=k, lines=left + right))
    return ops


def simulate_ports(s, g, keys, why):
    from drawing_tools import edit, rebuild_all

    ops = repair_ops(s, g, keys)
    checked = by_id(edit(s, g, ops, why))
    # 阀体、标识、来源和其他对象保持原样，仅替换经原笔校验的管口。
    objects = [
        dict(o, ports=checked[short(o["id"])]["ports"]) if short(o["id"]) in keys else o
        for o in g["objects"]
    ]
    candidate = rebuild_all(s, objects)
    require(
        not set(keys).intersection(network(s, candidate)["portConflicts"]),
        "校正后仍有阀口冲突",
    )
    return candidate


def trace_pipeline(s, g, key):
    data = network(s, g)
    if key == "*":
        return data
    require(key in by_id(g), "没有该对象")
    idx = engineering_index(s, g)
    routes = [r for r in idx["delivery"] if key in r["order"]]
    adjacent = [e for e in idx["segments"] if key in e["ends"] and e["directed"]]
    return dict(
        id=key,
        delivery=routes,
        directedSegments=adjacent,
        openEnd=key in data["openEnds"],
        portConflict=key in data["portConflicts"],
        actuatorContacts=[
            v for v in data["actuatorContacts"] if key in (v["valve"], v["outlet"])
        ],
    )


def inspect_junction(s, g, at):
    require(len(at) == 2, "填入交点的两个 PDF 坐标")
    candidates = [
        j
        for j in branches(active_lines(s, g["objects"]), g["links"])
        if dist(at, j["at"]) < 0.48
    ]
    taps = [
        v
        for v in attachments(g).get("measurementBranches", [])
        if dist(at, v["at"]) < 0.48
    ]
    if taps and not candidates and len({t["main"] for t in taps}) == 1:
        v = taps[0]
        x, y = v["at"]

        def passes_tap(route):
            # 同一笔可能被多个支路或阀门切开，核实路线经过的实际区间。
            segments = (pair for pts in route["points"] for pair in zip(pts, pts[1:]))
            return any(
                number(pid) == v["main"]
                and max(abs(a[1] - y), abs(b[1] - y)) < 0.48
                and min(a[0], b[0]) - 0.48 <= x <= max(a[0], b[0]) + 0.48
                for pid, (a, b) in zip(route["paths"], segments)
            )

        routes = [list(map(short, r["order"])) for r in g["delivery"] if passes_tap(r)]
        group = {"branches": taps} if len(taps) > 1 else {}
        return dict(**v, **group, kind="measurement", mainRoutes=routes), [
            max(0, x - 100),
            max(0, y - 155),
            min(s.box[2], x + 100),
            min(s.box[3], y + 60),
        ]
    require(len(candidates) == 1, "此处无唯一的管线分支结点")
    j = candidates[0]
    x, y = j["at"]
    box = [
        max(0, x - 120),
        max(0, y - 95),
        min(s.box[2], x + 120),
        min(s.box[3], y + 95),
    ]
    routes = [
        list(map(short, r["order"]))
        for r in g["delivery"]
        if any(j["at"] in part for part in r["points"])
    ]
    return dict(**j, routes=routes), box


def change_evidence(s, before, after, keys):
    """逐对象说明端面证据和路线变化，未贯通端点总数不能证明修改对错。"""
    old, new = by_id(before), by_id(after)
    faces = s.ports(after)
    before_routes = paths(before)
    after_routes = paths(after)
    return dict(
        valves={
            k: dict(
                before=old[k]["ports"],
                after=new[k]["ports"],
                left=faces[k]["left"],
                right=faces[k]["right"],
            )
            for k in keys
        },
        restored=[r for r in after_routes if r not in before_routes],
        removed=[r for r in before_routes if r not in after_routes],
        conflictsAfter=[k for k, v in faces.items() if v["conflict"]],
        notProcess=[row for row in actuator_contacts(s, new) if row["valve"] in keys],
    )
