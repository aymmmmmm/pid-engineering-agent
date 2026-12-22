"""从独立位号、泵筒、泵头和真实接管核对立式泵。"""

from collections import Counter
from math import dist
import re
from field_geometry import segment
from outline_objects import entity, inside
from runtime import center, dimensions, union
from sheet import number


def unique(items):
    rows = list(items)
    return rows[0] if len(rows) == 1 else None


def enclosure(p):
    v = segment(p)
    w, h = dimensions(p["bbox"])
    return (
        len(v) == 5
        and v[0] == v[-1]
        and 1.2 * w < h < 4 * w
        and all(
            abs(a[0] - b[0]) < 0.01 * w or abs(a[1] - b[1]) < 0.01 * w
            for a, b in zip(v, v[1:])
        )
    )


def casing(s, can, head, lines):
    x, y, r, b = can["bbox"]
    w, h = dimensions(can["bbox"])
    l, t, u, z = head["bbox"]
    eps = max(s.box) / 5000
    if not enclosure(can) or not (
        x < l < u < r
        and y - 1.8 * w < t < y - 0.35 * w
        and z <= y + eps
        and l < (x + r) / 2 < u
    ):
        return
    if can["fill"] != "none" or head["fill"] != "none":
        return
    # 吸入管终止于筒侧壁，排出管必须接在泵头外侧的竖直端面中心。
    vs = segment(head)
    faces = [
        ((a[0], (a[1] + c[1]) / 2), max(a[1], c[1]))
        for a, c in zip(vs, vs[1:])
        if abs(a[0] - u) < eps
        and abs(c[0] - u) < eps
        and 0.07 * w < abs(a[1] - c[1]) < 0.5 * w
    ]
    if len(faces) != 1:
        return
    outlet, lip = faces[0]
    left = unique(
        e
        for e in lines
        if abs(e["b"][0] - x) < eps
        and y < e["b"][1] < b
        and e["a"][0] < x - eps
        and abs(e["a"][1] - e["b"][1]) < eps
    )
    right = unique(
        e
        for e in lines
        if dist(e["a"], outlet) < eps
        and e["b"][0] > u + eps
        and abs(e["a"][1] - e["b"][1]) < eps
    )
    if not left or not right or left["layer"] != right["layer"]:
        return
    words = s.words.values()
    labels = [
        a
        for a in words
        if re.fullmatch(r"(?:P|PMP|PU)-?\d+[A-Z]?", a["text"])
        and x - 2 * w < center(a["bbox"])[0] < l
        and abs(center(a["bbox"])[1] - outlet[1]) < 0.55 * w
    ]
    if len(labels) != 1:
        return
    tag = labels[0]
    tx, ty = center(tag["bbox"])
    names = [
        a
        for a in words
        if a["text"].upper() == "PUMP"
        and abs(center(a["bbox"])[0] - tx) < w
        and 0 < center(a["bbox"])[1] - ty < 0.65 * w
    ]
    if len(names) != 1:
        return
    pending = [
        a
        for a in words
        if a["text"].strip("()").upper() == "FUTURE"
        and abs(center(a["bbox"])[0] - tx) < w
        and 0 < center(a["bbox"])[1] - ty < w
    ]
    # 两侧立管必须落在筒顶，接管下侧折线必须接回右侧立管。
    parts = [
        p
        for p in s.paths.values()
        if p["fill"] == "none"
        and p.get("layer") == head.get("layer")
        and x - eps <= p["bbox"][0]
        and p["bbox"][2] <= r + eps
        and t - 0.55 * w <= p["bbox"][1]
        and p["bbox"][3] < y + 0.85 * w
    ]
    points = [v for p in parts for v in segment(p)]
    if not all(
        any(abs(v[0] - a) < eps and abs(v[1] - y) < eps for v in points)
        for a in [l, x + r - l]
    ):
        return
    tip = (u, lip)
    if not any(
        p != head and any(dist(q, tip) < eps for q in segment(p)) for p in parts
    ):
        return
    # 泵筒内进液口的弧线可能在空图层。
    parts.extend(
        p
        for p in s.paths.values()
        if not p.get("layer")
        and "C" in p["commands"]
        and x < p["bbox"][0] < p["bbox"][2] < r
        and y < p["bbox"][1] < p["bbox"][3] < y + 0.85 * w
        and p["fill"] == "none"
        and p not in parts
    )
    if head not in parts:
        return
    body = [can, *parts]
    obj = entity(
        can,
        "pump",
        tag["text"],
        faces=[left["b"], right["a"]],
        pipes=[left["id"], right["id"]],
        head=head["id"],
        can=can["id"],
        future=bool(pending),
        label=tag,
    )
    return dict(
        obj,
        form="canPump",
        bbox=union(p["bbox"] for p in body),
        paths=[p["id"] for p in body],
        captionIds=[p["id"] for p in [tag, *pending]],
    )


def reservoir(s, p):
    box = p["bbox"]
    w, h = dimensions(box)
    v = segment(p)
    if not (
        w > max(s.box) * 0.08
        and h > 0
        and 1 < w / h < 5
        and len(v) > 10
        and v[0] == v[-1]
        and p["fill"] == "none"
    ):
        return
    if (
        sum(
            abs(a[1] - b[1]) > 0.65 * h and abs(a[0] - b[0]) < 0.02 * w
            for a, b in zip(v, v[1:])
        )
        != 2
    ):
        return
    words = [t for t in s.words.values() if inside(box, center(t["bbox"]))]
    tag = unique(
        t for t in words if re.fullmatch(r"(?:T|TK|TNK)-?\d+[A-Z]?", t["text"])
    )
    if not tag:
        return
    tx, ty = center(tag["bbox"])
    names = [
        t
        for t in words
        if t["text"] in ("RESERVOIR", "TANK")
        and dist((tx, ty), center(t["bbox"])) < 0.25 * h
    ]
    if len(names) != 1:
        return
    return dict(
        entity(p, "tank", tag["text"], label=tag),
        form="reservoir",
        captionIds=[tag["id"], names[0]["id"]],
    )


def runs(s):
    from unlayered import primitives, straight

    eps = max(s.box) / 5000
    for e in straight(primitives(s), eps):
        name = s.paths[number(e["id"])].get("layer") or ""
        if not re.search(
            r"ANNOT|ANNO|TEXT|BORDER|DIM|SIGNAL|INST|POWER|ELEC|CTRL|DATA|CABLE",
            name,
            re.I,
        ):
            yield dict(e, layer=name)


def detect(s):
    lines = list(runs(s))
    rows = []
    for p in s.paths.values():
        w, h = dimensions(p["bbox"])
        if min(w, h) < max(s.box) * 0.009 or p["fill"] != "none":
            continue
        tank = reservoir(s, p)
        if tank:
            rows.append(tank)
        if not enclosure(p):
            continue
        x, y, r, b = p["bbox"]
        candidates = [
            q
            for q in s.paths.values()
            if x < q["bbox"][0] < q["bbox"][2] < r
            and y - 1.8 * w < q["bbox"][1] < y - 0.35 * w
            and len(segment(q)) >= 4
        ]
        pumps = [o for q in candidates if (o := casing(s, p, q, lines))]
        if len(pumps) == 1:
            rows.extend(pumps)
    tags = Counter(o["tag"] for o in rows)
    return [o for o in rows if tags[o["tag"]] == 1], lines
