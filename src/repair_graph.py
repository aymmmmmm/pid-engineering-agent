"""按提案逐笔建立实体和非介质关系，工艺管只接触经核实的实体端面。"""

from copy import deepcopy
from math import dist

from field_geometry import row_text
from runtime import center, index
from sheet import hits, key, near_box, number, points


def ends(p):
    a = points(p)
    return a[0], a[-1]


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def fields(s, a):
    for k in ["body", "words", "lines"]:
        ids = a.get(k)
        require(
            isinstance(ids, list) and all(type(i) is int for i in ids), "字段格式无效"
        )
        require(
            len(ids) == len(set(ids))
            and set(ids) <= (s.words.keys() if k == "words" else s.paths.keys()),
            "原文或笔画编号无效",
        )
    require(a["body"] and not set(a["body"]) & set(a["lines"]), "实体缺失或混入接线")
    require(
        type(a.get("peer")) is int and isinstance(a.get("kind"), str), "缺少对端字段"
    )


def aux(s, a):
    body = a["body"]
    lines = a["lines"]
    peer = a["peer"]
    kind = a["kind"]
    ids = body + lines
    require(not set(ids) & s.owners.keys(), "已登记实体或笔画冲突")
    require(
        not {key(i) for i in ids}
        & {p for link in s.base["links"] for p in link["paths"]},
        "与工艺管重叠",
    )
    require(
        not set(a["words"])
        & {number(k) for o in s.base["objects"] for k in o["words"] + o["captionIds"]},
        "文字已归属其他实体",
    )
    b = s.body(body)
    tips = []
    for i in lines:
        p = s.paths[i]
        u, v = ends(p)
        if not any(hits(u, s.paths[k]) for k in body):
            u, v = v, u
        require(any(hits(u, s.paths[k]) for k in body), "接线未碰到实体")
        if peer:
            require(peer in s.owners and hits(v, s.paths[peer]), "另一端未接到所报轮廓")
        tips.append(dict(path=key(i), point=u, end=v))
    owner = s.owners.get(peer)
    obj = index(s.base["objects"]).get(owner, {})
    if kind in ("power", "sensor"):
        require(owner and len(tips) == 1, "缺少唯一接线和对端")
        p = s.paths[body[0]]
        u, v = ends(p)
        if kind == "sensor":
            require(
                obj.get("kind") == "instrument" and not a["words"],
                "感测件对端或原文不符",
            )
            closed = len(body) == 1 and dist(u, v) < 0.48 and len(points(p)) >= 4
            if len(body) == 2:
                pair = ends(s.paths[body[1]])
                closed = all(min(dist(t, q) for q in pair) < 0.48 for t in (u, v))
            require(closed and min(b[2] - b[0], b[3] - b[1]) > 5, "感测轮廓未闭合")
        else:
            require(obj.get("actuator") == s.paths[peer]["bbox"], "未接到执行机构")
            require(
                len(body) == 1
                and len(points(p)) == 3
                and dist(points(p)[1], tips[0]["point"]) < 0.48,
                "接口缺少尖端",
            )
            words = [s.words[i] for i in a["words"]]
            values = {w["text"] for w in words}
            require(
                len(words) == 3
                and "V" in values
                and any(t.isdigit() for t in values)
                and any(len(t) > 1 and t.isalpha() for t in values)
                and all(dist(center(w["bbox"]), tips[0]["point"]) < 42 for w in words),
                "供电原文不完整或过远",
            )
    elif kind == "mark":
        require(
            len(body) == 1 and not peer and len(lines) >= 3 and len(a["words"]) == 1,
            "标记缺少接线或原文",
        )
        pts = points(s.paths[body[0]])
        require(
            len(pts) == 5
            and dist(pts[0], pts[-1]) < 0.48
            and near_box(center(s.words[a["words"][0]]["bbox"]), b) == 0
            and len({tuple(t["point"]) for t in tips}) == len(lines),
            "标记轮廓、接触或文字不符",
        )
    elif kind in ("part", "symbol"):
        require(
            obj.get("kind") == "tank" and not lines and not a["words"],
            "附属构件缺少主体或归属不清",
        )
        box = obj["bbox"]
        if kind == "symbol":
            require(all(near_box(t, box) == 0 for t in (b[:2], b[2:])), "标记超出设备")
            bars = [
                s.paths[i]
                for i in body
                if len(points(s.paths[i])) == 2
                and s.paths[i]["bbox"][3] - s.paths[i]["bbox"][1] < 0.2
            ]
            require(
                len(bars) == 3
                and len(body) == 4
                and any(
                    len(points(s.paths[i])) == 4 and dist(*ends(s.paths[i])) < 0.48
                    for i in body
                ),
                "缺少成组短横线或闭合三角",
            )
        else:
            require(
                len(body) >= 2
                and b[3] <= box[1] + 0.5
                and all(
                    any(hits(t, s.paths[i]) for i in body)
                    for t in ([box[0], box[1]], [box[2], box[1]])
                ),
                "上部轮廓未接到两侧",
            )
            require(
                all(near_box(center(s.paths[i]["bbox"]), box) < 100 for i in body),
                "含远处笔画",
            )
    else:
        raise ValueError("无对应的独立核验方法")
    return dict(
        id="aux-" + str(min(body)),
        kind=kind,
        bbox=b,
        paths=list(map(key, body)),
        words=["word-" + str(i) for i in a["words"]],
        peer=owner,
        peerPath=key(peer) if peer else None,
        contacts=tips,
        ports=[],
        tag="",
        name=row_text([s.words[i] for i in a["words"]]),
    )


def build(s, items):
    original = s.base
    graph = deepcopy(original)
    occupied = {k for obj in graph["objects"] for k in obj["paths"]}
    log = []
    for source, a in items:
        row = dict(source=source, proposal=a)
        log.append(row)
        try:
            fields(s, a)
            if source != "扫描":
                require(a.get("why"), "缺原图依据")
            o = aux(s, a)
            ids = set(o["paths"]) | {v["path"] for v in o.get("contacts", [])}
            require(not ids & occupied, "已登记或与已有修改重复")
            occupied.update(ids)
            graph["objects"].append(o)
            row.update(
                created=o["id"],
                addedFill=sorted(set(o["paths"]) - set(map(key, a["body"]))),
            )
        except ValueError as err:
            row["reject"] = str(err)
    graph["auxiliaryLinks"] = [
        dict(
            src=o["id"],
            dst=o["peer"],
            paths=[v["path"] for v in o["contacts"]],
            kind=o["kind"],
            process=False,
        )
        for o in graph["objects"]
        if o.get("peer")
    ]
    return graph, log
