"""按页统计线宽。未确认的线段与可用于连通计算的管段分离。"""

from collections import Counter, defaultdict
from math import dist
from statistics import median
import re

from equipment import Symbols
from field_geometry import segment
from sheet import number


def strokes(sheet, scale):
    for p in sheet.paths.values():
        if p["dash"] or p["fill"] != "none" or not p["strokeWidth"]:
            continue
        vs = segment(p)
        if not 2 <= len(vs) <= 6 or dist(vs[0], vs[-1]) < scale:
            continue
        pairs = list(zip(vs, vs[1:]))
        if any(min(abs(x - u), abs(y - v)) > scale * 0.06 for (x, y), (u, v) in pairs):
            continue
        for a, b in pairs:
            yield dict(
                id=p["id"],
                a=a,
                b=b,
                width=p["strokeWidth"],
                layer=p.get("layer", ""),
                straight=len(vs) == 2,
            )


def side(sheet, o, pt, face, eps):
    x, y = pt
    if abs(o["bbox"][face] - x) > eps:
        return False
    # 确认端点落在直边原笔上，不能只碰到外框。
    for pen in o["paths"]:
        vs = segment(sheet.paths[number(pen)])
        for (u, v), (r, t) in zip(vs, vs[1:]):
            if (
                max(abs(u - x), abs(r - x)) <= eps
                and min(v, t) + eps < y < max(v, t) - eps
            ):
                return True
    return False


def direct(sheet, bodies, lines, e, eps):
    (x, y), (z, t) = sorted((e["a"], e["b"]))
    if (
        not e["straight"]
        or abs(y - t) > eps
        or re.search(
            "SIGNAL|CONTROL|ELECT|INSTR|ANNOT|DIMENSION", e["layer"] or "", re.I
        )
    ):
        return
    ends = []
    for pt, face in [((x, y), 2), ((z, t), 0)]:
        matches = [o for o in bodies if side(sheet, o, pt, face, eps)]
        if len(matches) != 1 or matches[0]["form"] != "vessel":
            return
        o = matches[0]
        if e["width"] <= (sheet.paths[number(o["id"])]["strokeWidth"] or 0):
            return
        ends.append(o)
    if ends[0] is ends[1]:
        return
    for o in bodies:
        a, b, c, d = o["bbox"]
        if o not in ends and x < c and z > a and b <= y <= d:
            return
    # 分支、重叠线或共享端点都保留给复核。
    for q in lines:
        if q is not e and any(
            x - eps <= u <= z + eps and abs(v - y) <= eps for u, v in (q["a"], q["b"])
        ):
            return
    return [(o["id"], pt) for o, pt in zip(ends, [(x, y), (z, t)])]


def analyze(sheet):
    symbols = Symbols(sheet)
    bodies = symbols.detect()
    lines = list(strokes(sheet, symbols.scale))
    long = [e for e in lines if dist(e["a"], e["b"]) >= 12 * symbols.scale]
    width = median([e["width"] for e in long]) if long else None
    candidates = [e for e in long if e["width"] >= width]
    known = {e["id"] for e in sheet.lines}
    contacts = []
    if len(bodies) >= 2:
        for e in candidates:
            if ends := direct(sheet, bodies, lines, e, symbols.eps):
                if any(
                    q["id"] != e["id"]
                    and any(
                        dist(p, pt) <= symbols.eps
                        for _, pt in ends
                        for p in [q["a"], q["b"]]
                    )
                    for q in sheet.lines
                ):
                    continue
                contacts.append(dict(id=e["id"], ends=ends))
                if e["id"] not in known:
                    sheet.lines.append(dict(id=e["id"], a=e["a"], b=e["b"], flow=False))
    raw = sheet.raw["adaptive"]
    return dict(
        primitives=symbols.by_shape,
        status="partial" if raw["vector"] else "noVectorGeometry",
        vector=raw["vector"],
        ocr=raw["ocr"],
        wordCount=len(raw["words"]),
        scale=symbols.scale,
        widths=dict(Counter(e["width"] for e in long)),
        medianWidth=width,
        bodies=bodies,
        candidates=candidates,
        contacts=contacts,
    )


def merge(s, g, attempts):
    used = {
        p
        for o in g["objects"]
        for p in o["paths"]
        + [c["path"] for c in o.get("contacts", [])]
        + [v["source"] for v in o["ports"]]
    }
    used.update(p for e in g["links"] for p in e["paths"])
    ids = {o["id"] for o in g["objects"]}
    accepted = {}
    ports = defaultdict(list)
    for o in s.recognition["bodies"]:
        keep = o["id"] not in ids and used.isdisjoint(o["paths"])
        item = dict(kind=o["kind"], id=o["id"], kept=keep)
        if keep:
            accepted[o["id"]] = o
        else:
            item.update(reason="已有对象或管线占用原笔")
        attempts.append(item)
    for c in s.recognition["contacts"]:
        if c["id"] in used or not all(k in accepted for k, _ in c["ends"]):
            continue
        for k, pt in c["ends"]:
            ports[k].append(dict(source=c["id"], point=pt))
    return g["objects"] + [
        dict(
            o,
            ports=ports[k],
            evidence=dict(
                o["evidence"], topology="adjacent" if ports[k] else "unverified"
            ),
        )
        for k, o in accepted.items()
    ]
