"""同页复核。复合编号、断开的上下框和带执行机构的阀体分别检查。"""

import re
from math import dist

from field_geometry import near, pt, segment
from field_solver import Field, where
from runtime import axis, center, contains, dimensions, point_on, union


def split_numbers(raw):
    words = raw["texts"]
    paths = [v for v in raw["paths"] if v["kind"] == "path" and v["fill"] == "none"]
    # 逗号不能被当作相邻列的分隔。要求紧接的第二个词与第一个词等高。
    for left in words:
        if not re.fullmatch(r"\d+,", left["text"]):
            continue
        b = left["bbox"]
        h = dimensions(b)[1]
        right = [
            v
            for v in words
            if 0 <= v["bbox"][0] - b[2] < 0.72 * h
            and abs(v["bbox"][1] - b[1]) < 0.15 * h
            and re.fullmatch(r"[0-9]+", v["text"])
        ]
        if len(right) != 1:
            continue
        after = right[0]
        x, y = center(union([b, after["bbox"]]))
        up = [
            v
            for v in words
            if abs(center(v["bbox"])[0] - x) < 0.42 * h
            and 0.9 * h < y - center(v["bbox"])[1] < 1.65 * h
            and re.fullmatch("[A-Z]{1,6}", v["text"])
        ]
        if len(up) != 1:
            continue
        prefix = up[0]
        mid = (y + center(prefix["bbox"])[1]) / 2
        parts = []
        for p in paths:
            a = p["bbox"]
            w, d = dimensions(a)
            if not (
                2.4 * h < w < 4.6 * h
                and abs(center(a)[0] - x) < 0.25 * h
                and abs(center(a)[1] - mid) < 1.82 * h
                and d < 2.2 * h
            ):
                continue
            if d < 0.2 or "C" in p["commands"] or p["commands"].count("L") >= 3:
                parts.append(p)
        if len(parts) < 3:
            continue
        body = union(p["bbox"] for p in parts)
        if not all(contains(body, *center(t["bbox"])) for t in (left, after, prefix)):
            continue
        if not (
            3.1 * h < dimensions(body)[1] < 4.15 * h
            and dist(center(body), (x, mid)) < 1.8
        ):
            continue
        yield dict(
            form="instrument",
            id=parts[0]["id"],
            paths=[p["id"] for p in parts],
            words=[prefix["id"], left["id"], after["id"]],
            bbox=body,
            tag=prefix["text"] + "-" + left["text"] + " " + after["text"],
            ports=[],
        )


def actuators(raw, lines):
    paths = [p for p in raw["paths"] if p["kind"] == "path" and p["fill"] == "none"]
    singles = [(p, v) for p in paths if len(v := segment(p)) == 2]
    for word in raw["texts"]:
        if word["text"] != "M":
            continue
        x, y = center(word["bbox"])
        boxes = [
            p
            for p in paths
            if contains(p["bbox"], x, y)
            and len(segment(p)) == 5
            and near(segment(p)[0], segment(p)[-1])
            and 8 < min(dimensions(p["bbox"]))
            and max(dimensions(p["bbox"])) < 26
        ]
        if len(boxes) != 1:
            continue
        box = boxes[0]
        size = dimensions(box["bbox"])[0]
        foot = (center(box["bbox"])[0], box["bbox"][3])
        stems = [
            (p, next(a for a in v if not near(a, foot)))
            for p, v in singles
            if axis(*v) == 1
            and any(near(a, foot) for a in v)
            and max(q[1] for q in v) > foot[1] + 0.5 * size
        ]
        if len(stems) != 1:
            continue
        stem, hub = stems[0]
        faces = [
            (p, v)
            for p, v in singles
            if axis(*v) == 1
            and 0.4 * size < abs(v[0][0] - hub[0]) < size
            and abs(center(p["bbox"])[1] - hub[1]) < 0.5
            and 0.9 * size < dist(*v) < 1.55 * size
        ]
        diagonal = [
            p
            for p, v in singles
            if axis(*v) is None
            and point_on(hub, *v, 0.35)
            and 1.1 * size < dist(*v) < 1.65 * size
        ]
        if len(faces) != 2 or len(diagonal) != 1:
            continue
        faces.sort(key=lambda pair: pair[0]["bbox"][0])
        if not faces[0][1][0][0] < hub[0] < faces[1][1][0][0]:
            continue
        ports = []
        for p, v in faces:
            t = pt(center(p["bbox"]))
            hits = [
                (a, e)
                for e in lines
                for a in (e["a"], e["b"])
                if near(a, t) and axis(e["a"], e["b"]) == 0
            ]
            if len(hits) == 1:
                a, e = hits[0]
                ports.append(dict(point=a, source=e["id"]))
        if not ports:
            continue
        dots = [
            p
            for p in raw["paths"]
            if p["kind"] == "path"
            and p["fill"] != "none"
            and contains(p["bbox"], *hub, 0.28)
            and max(dimensions(p["bbox"])) < size / 2
        ]
        if not dots:
            continue
        components = [box, stem, diagonal[0], *(p for p, _ in faces), *dots]
        # 接在执行机构上的实线不能移到阀体缺口上。
        right = (box["bbox"][2], center(box["bbox"])[1])
        wrong = [
            e["id"]
            for e in lines
            if any(
                near(p, right) and q[0] > p[0] and axis(p, q) == 0
                for p, q in [(e["a"], e["b"]), (e["b"], e["a"])]
            )
        ]
        yield dict(
            id=diagonal[0]["id"],
            form="valve",
            paths=[p["id"] for p in components],
            bbox=union(p["bbox"] for p, _ in faces),
            actuator=box["bbox"],
            words=[word["id"]],
            tag="",
            ports=ports,
            unresolved=wrong,
        )


class Extended(Field):
    def __init__(self, raw):
        super().__init__(raw)
        new = list(split_numbers(raw)) + list(actuators(raw, self.lines))
        occupied = {k for o in new for k in o["paths"]}
        self.forms = [o for o in self.forms if not set(o["paths"]) & occupied] + new
        used = {word for o in self.forms for word in o["words"]}
        self.free = [w for w in self.free if w["id"] not in used]
        self.views = {o["id"]: self.caption(o) for o in self.forms}

    def caption(self, o):
        if o["form"] == "valve":
            return []
        label = super().caption(o)
        x, y = center(o["bbox"])
        w, h = dimensions(o["bbox"])
        if o["form"] == "terminal" and not label:
            label = [
                v
                for v in self.free
                if x - w * 0.65 < center(v["bbox"])[0] < x + 1.45 * w
                and 0 < center(v["bbox"])[1] - o["bbox"][3] < 2 * h
            ]
        if o["form"] == "instrument":
            # 有切换状态文字时，短横线从仪表外圈引到旁注。
            if not label:
                label = [
                    t
                    for t in self.free
                    if 0 < t["bbox"][0] - o["bbox"][2] < 0.4 * w
                    and abs(center(t["bbox"])[1] - y) < 0.42 * h
                    and re.fullmatch("[A-Z]{2,5}", t["text"])
                ]
            else:
                label = [
                    v
                    for v in label
                    if abs(center(v["bbox"])[0] - x) < 0.6 * w
                    and not re.fullmatch(r"\d+|V|ES", v["text"])
                ]
        return label

    def automatic(self, wide):
        result = super().automatic(wide)
        for o in self.forms:
            if o["form"] == "valve":
                result[o["id"]] = dict(
                    o, kind="valve", source="程序", name="", captionIds=[]
                )
        return result

    def proposal(self, block, item):
        if item.get("kind") != "valve":
            return super().proposal(block, item)
        at = where(block, item, self.raw)
        if not at or item.get("tag") or item.get("name") or not item.get("evidence"):
            return None, "阀体位置或位号证据不足"
        hits = [
            o
            for o in self.forms
            if o["form"] == "valve" and dist(center(o["bbox"]), at) < 35
        ]
        if len(hits) != 1:
            return None, "找不到唯一的阀芯、阀端和执行机构"
        return dict(
            hits[0], kind="valve", source=block["key"], name="", captionIds=[]
        ), "采用"
