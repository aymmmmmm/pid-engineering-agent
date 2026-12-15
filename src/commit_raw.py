"""从模型提交的原始笔画构造工程事实。只用局部原图几何验证，不查其他版本的对象。"""

from copy import deepcopy
from math import dist

from field_geometry import row_text
from graph_view import intersects
from plant import rebuild
from raw_page import by_id
from runtime import center
from sheet import hits, key, near_box, number, points


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def get_ids(a, k, available):
    ids = a.get(k)
    require(
        isinstance(ids, list) and all(type(i) is int and i in available for i in ids),
        k + " 需要原始整数编号",
    )
    require(len(ids) == len(set(ids)), k + " 重复编号")
    return ids


def triangle(p):
    pts = points(p)
    if len(pts) < 4 or len(set(pts)) != 3 or dist(pts[0], pts[-1]) > 0.2:
        return False
    x, y, b, c = p["bbox"]
    return 3 < b - x < 15 and 3 < c - y < 15 and len(set(pts[:3])) == 3


def marker_body(s, t):
    """仪表中心线上可能另有信号笔穿过三角，保留它的独立归属。"""
    box = t["bbox"]
    x = center(box)[0]
    body = []
    for k, p in s.paths.items():
        a, b, c, d = p["bbox"]
        if near_box([a, b], box) < 0.2 and near_box([c, d], box) < 0.2:
            if (
                len(points(p)) == 2
                and abs(a - x) < 0.25
                and abs(c - x) < 0.25
                and d - b > 1
            ):
                continue
            body.append(k)
    return sorted(body)


def marker(s, g, a, body):
    parent = by_id(g).get(a.get("owner"))
    require(parent and parent["kind"] == "instrument", "仪表归属错误")
    shapes = [s.paths[i] for i in body if triangle(s.paths[i])]
    require(shapes, "没有闭合三角形")
    t = shapes[0]
    box = t["bbox"]
    require(all(p["bbox"] == box for p in shapes), "混合了多个符号")
    # 原图有重复描边和填充附边。必须由模型明确选择，缺笔时报错而不补写。
    close = set(marker_body(s, t))
    require(set(body) == close, "符号内部原笔画不全或混入引线")
    tip = next((v for v in points(t)[:3] if abs(v[0] - center(box)[0]) < 0.3), None)
    require(
        tip and a.get("tip") == ("up" if tip[1] < center(box)[1] else "down"),
        "尖端朝向不符",
    )
    require(a.get("fill") == ("open" if t["fill"] == "none" else "solid"), "填充不符")
    x, y = center(parent["bbox"])
    require(
        abs(x - center(box)[0]) < 0.5 and abs(parent["bbox"][3] - box[1]) < 0.5,
        "未贴附所报仪表",
    )
    return dict(
        id="aux-" + str(min(body)),
        kind="directionMark",
        bbox=box,
        paths=list(map(key, body)),
        words=[],
        name="",
        tag="",
        ports=[],
        contacts=[],
        peer=parent["id"],
        tip=a["tip"],
        fill=a["fill"],
    )


def wire(s, g, a, body):
    require(len(body) == 1, "短线必须为一条原笔")
    p = s.paths[body[0]]
    pts = points(p)
    require(len(pts) == 2 and 1 < dist(*pts) < 100, "超出直接短线范围")
    ins = by_id(g).get(a.get("instrument"))
    valve = by_id(g).get(a.get("valve"))
    require(
        ins and ins["kind"] == "instrument" and valve and valve["kind"] == "valve",
        "连接两端类型错误",
    )
    require(
        all(p["id"] != v["source"] for o in g["objects"] for v in o["ports"]),
        "工艺管不能作为仪表短线",
    )

    def attached(u, v):
        return any(hits(u, s.paths[number(k)]) for k in ins["paths"]) and any(
            hits(v, s.paths[number(k)])
            and s.paths[number(k)]["bbox"] == valve["actuator"]
            for k in valve["paths"]
        )

    require(attached(*pts) or attached(*pts[::-1]), "短线未同时触及仪表和执行机构轮廓")
    return dict(
        id="aux-" + str(body[0]),
        kind="instrumentLead",
        bbox=p["bbox"],
        paths=[p["id"]],
        ports=[],
        contacts=[],
        words=[],
        name="",
        tag="",
        peer=valve["id"],
        instrument=ins["id"],
    )


def contact(s, source, points_to_match):
    matches = {
        tuple(q)
        for e in s.lines
        if e["id"] == key(source)
        for q in [e["a"], e["b"]]
        if any(dist(q, t) < 0.48 for t in points_to_match)
    }
    require(len(matches) == 1, "接管未触及唯一介质端面")
    return dict(source=key(source), point=list(matches.pop()))


def inlet(s, a, body):
    require(len(body) == 1, "接续符必须是单个闭合轮廓")
    p = s.paths[body[0]]
    coords = points(p)
    require(len(coords) == 7 and coords[0] == coords[-1], "不是完整箭形接续框")
    x, y, b, c = p["bbox"]
    tips = [v for v in coords[:-1] if abs(v[1] - (y + c) / 2) < 0.45]
    require(len(tips) == 2 and b - x > 2 * (c - y), "缺少接续框尖端")
    outward = [v for v in tips if min(abs(v[0] - x), abs(v[0] - b)) < 0.45]
    require(len(outward) == 1, "接续框方向不唯一")
    dx = 1 if abs(outward[0][0] - b) < 0.45 else -1
    words = get_ids(a, "words", s.words)
    lines = get_ids(a, "lines", s.paths)
    require(len(lines) == 1 and words, "缺少原文或接管")
    region = {
        i for i, t in s.words.items() if near_box(center(t["bbox"]), p["bbox"]) < 70
    }
    require(set(words) == region, "接续框原文不完整或越界")
    port = contact(s, lines[0], outward)
    require(
        any(
            (t[0] - port["point"][0]) * dx > 0
            for e in s.lines
            if e["id"] == port["source"]
            for t in (e["a"], e["b"])
        ),
        "原图流向不是入口",
    )
    return dict(
        id=p["id"],
        kind="terminal",
        form="terminal",
        role="in",
        paths=[p["id"]],
        bbox=p["bbox"],
        dx=dx,
        tips=sorted([[round(u, 2), round(v, 2)] for u, v in tips], reverse=dx == 1),
        ports=[port],
        words=[],
        captionIds=["word-" + str(i) for i in words],
        tag="",
        name=row_text([s.words[i] for i in words]),
    )


def valve(s, a, body):
    words = get_ids(a, "words", s.words)
    require(len(words) == 1 and s.words[words[0]]["text"] == "M", "缺少执行机构原文")
    pens = [s.paths[i] for i in body]
    boxes = [
        p
        for p in pens
        if len(points(p)) == 5
        and points(p)[0] == points(p)[-1]
        and near_box(center(s.words[words[0]]["bbox"]), p["bbox"]) == 0
    ]
    require(len(boxes) == 1, "执行机构框不唯一")
    box = boxes[0]["bbox"]
    base = (center(box)[0], box[3])
    bars = [
        p for p in pens if len(points(p)) == 2 and p["bbox"][2] - p["bbox"][0] < 0.2
    ]
    stem = [p for p in bars if min(dist(base, t) for t in points(p)) < 0.45]
    require(len(stem) == 1 and len(bars) == 3, "缺少阀杆或两侧端面")
    hub = max(points(stem[0]), key=lambda t: dist(base, t))
    faces = sorted((p for p in bars if p != stem[0]), key=lambda p: p["bbox"][0])
    tips = [center(p["bbox"]) for p in faces]
    require(
        tips[0][0] < hub[0] < tips[1][0]
        and all(abs(t[1] - hub[1]) < 0.48 for t in tips),
        "阀端不在阀芯中心高度",
    )
    diag = [
        p
        for p in pens
        if len(points(p)) == 2
        and min(p["bbox"][j + 2] - p["bbox"][j] for j in [0, 1]) > 2
        and hits(hub, p)
    ]
    require(len(diag) == 1, "缺少穿过阀芯的斜线")
    fills = {
        i
        for i, p in s.paths.items()
        if p["fill"] != "none" and near_box(hub, p["bbox"]) < 0.2
    }
    require(
        fills and set(body) == fills | {number(p["id"]) for p in boxes + bars + diag},
        "缺少中心填充或混入其他原笔",
    )
    lines = get_ids(a, "lines", s.paths)
    ports = [contact(s, i, tips) for i in lines]
    actual = {
        e["id"]
        for e in s.lines
        for q in (e["a"], e["b"])
        if min(dist(q, t) for t in tips) < 0.48
    }
    require(ports and {v["source"] for v in ports} == actual, "有未登记的实接管端")
    pending = [
        e["id"]
        for e in s.lines
        if any(dist(t, [box[2], center(box)[1]]) < 0.48 for t in (e["a"], e["b"]))
    ]
    return dict(
        id=diag[0]["id"],
        form="valve",
        kind="valve",
        paths=list(map(key, body)),
        name="",
        tag="",
        words=["word-" + str(words[0])],
        captionIds=[],
        actuator=box,
        ports=sorted(ports, key=lambda v: v["point"]),
        bbox=[*faces[0]["bbox"][:2], *faces[1]["bbox"][2:]],
        unresolved=pending,
    )


def apply(s, g, box, a):
    require(isinstance(a, dict) and a.get("why"), "操作缺少依据")
    objects = deepcopy(g["objects"])
    body = get_ids(a, "body", s.paths)
    require(
        body and all(intersects(s.paths[i]["bbox"], box) for i in body),
        "所选笔画为空或超出原图窗口",
    )
    kind = a.get("kind")
    if kind == "mark":
        obj = marker(s, g, a, body)
    elif kind == "wire":
        obj = wire(s, g, a, body)
    elif kind == "inlet":
        obj = inlet(s, a, body)
    elif kind == "valve":
        obj = valve(s, a, body)
    else:
        raise ValueError("未知提案类型")
    replace = a.get("replace")
    if replace:
        old = by_id(g).get(replace)
        require(
            old
            and kind == "valve"
            and old["kind"] == "valve"
            and old["id"] == obj["id"],
            "不可替换其他实体",
        )
        require(set(old["paths"]) <= set(obj["paths"]), "不能丢弃已有阀体证据")
        if set(old["paths"]) == set(obj["paths"]) and old["ports"] == obj["ports"]:
            return g
        objects.remove(old)
    occupied = {
        k
        for o in objects
        for k in o["paths"] + [v["path"] for v in o.get("contacts", [])]
    }
    require(not occupied.intersection(obj["paths"]), "笔画已经归属")
    require(
        not set(obj["paths"]).intersection(
            p for link in g["links"] for p in link["paths"]
        ),
        "与介质管线重叠",
    )
    objects.append(obj)
    out = rebuild(s, objects)
    # 直接线以两个实体为端点，单独登记，不能形成工艺口。
    out["instrumentLinks"] = [
        dict(src=o["instrument"], dst=o["peer"], paths=o["paths"], process=False)
        for o in objects
        if o["kind"] == "instrumentLead"
    ]
    return out
