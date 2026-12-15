"""全图程序对照。从已有实体向外找引线、独立闭合符号、标注和多端标记。"""

from math import dist

from runtime import center
from sheet import hits, near_box, number, points


def extent(p):
    b = p["bbox"]
    return max(b[2] - b[0], b[3] - b[1])


def ends(p):
    pts = points(p)
    return pts[0], pts[-1]


def detect(s):
    free = {n: p for n, p in s.unindexed() if 3 < extent(p) < 480}
    small = {n: p for n, p in free.items() if extent(p) < 80}
    for k, p in small.items():
        pts = points(p)
        if len(pts) != 5 or dist(pts[0], pts[-1]) > 0.5:
            continue
        texts = [
            i for i, w in s.words.items() if near_box(center(w["bbox"]), p["bbox"]) == 0
        ]
        leads = [
            i for i, t in free.items() if i != k and any(hits(q, p) for q in ends(t))
        ]
        if len(leads) >= 3 and texts:
            yield dict(kind="mark", body=[k], lines=leads, words=texts, peer=0)
    for o in s.base["objects"]:
        actuator = o.get("actuator")
        if not actuator and o["kind"] != "instrument":
            continue
        for h in o["paths"]:
            j = number(h)
            target = s.paths[j]
            if actuator and list(target["bbox"]) != list(actuator):
                continue
            for i, p in free.items():
                if "C" in p["commands"] or len(points(p)) > 4:
                    continue
                a, b = ends(p)
                if not hits(a, target):
                    a, b = b, a
                if not hits(a, target) or hits(b, target):
                    continue
                for k, f in small.items():
                    if k == i or near_box(b, f["bbox"]) > 0.5 or not hits(b, f):
                        continue
                    u, v = ends(f)
                    if actuator:
                        if len(points(f)) != 3 or dist(points(f)[1], b) > 0.5:
                            continue
                        words = [
                            m
                            for m, t in s.words.items()
                            if near_box(center(t["bbox"]), p["bbox"]) < 31
                            and abs(center(t["bbox"])[1] - b[1]) < 15
                        ]
                        if any(s.words[m]["text"] == "V" for m in words):
                            yield dict(
                                kind="power", body=[k], words=words, lines=[i], peer=j
                            )
                    elif o.get("tag", "").startswith("L") and len(points(f)) >= 3:
                        # 允许多笔闭合，不能把另一侧的虚线当成实体。
                        body = [k]
                        if dist(u, v) > 0.48:
                            matches = [
                                n
                                for n, t in small.items()
                                if n != k
                                and all(
                                    any(dist(z, w) < 0.48 for w in ends(t))
                                    for z in (u, v)
                                )
                            ]
                            if len(matches) != 1:
                                continue
                            body += matches
                        yield dict(
                            kind="sensor", body=body, lines=[i], peer=j, words=[]
                        )
