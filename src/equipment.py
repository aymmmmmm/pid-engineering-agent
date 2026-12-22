"""从几何轮廓、邻近文字和重复符号识别设备。识别本体不依赖管线连通。"""

from collections import defaultdict
from math import dist
import re


from runtime import center, dimensions, union
from primitives import Primitives


def category(text):
    text = text.upper().strip(" .,()").replace("—", "-")
    for name, pattern in (
        ("pump", r"PUMP(?:-\w+)?|PMP-?\d+\w*|P-\d*"),
        ("filter", r"(?:PRE)?FILTER|F-\d+"),
        ("tank", r"TANK|TNK"),
        ("compressor", r"COMPRESSOR|AC-\d+"),
        ("cylinder", r"CYLINDER"),
    ):
        if re.fullmatch(pattern, text):
            return name
    return None


class Symbols(Primitives):
    def __init__(self, s):
        super().__init__(s)
        self.assemblies = s.raw["adaptive"].get("assemblies", False)
        self.labels = defaultdict(list)
        for w in s.words.values():
            if kind := category(w["text"]):
                self.labels[kind].append(w)
        for w in s.raw["adaptive"]["words"]:
            if w["confidence"] >= 40 and (kind := category(w["text"])):
                self.labels[kind].append(w)
        self.bodies = []
        self.taken = set()

    def nearby(self, p, kind, reach=0.65):
        b = p["bbox"]
        w, h = dimensions(b)
        x, y = center(b)
        labels = [
            v
            for v in self.labels[kind]
            if abs(center(v["bbox"])[0] - x) < w * (0.55 + reach)
            and abs(center(v["bbox"])[1] - y) < h * (0.55 + reach)
        ]
        return min(labels, key=lambda v: dist(center(v["bbox"]), (x, y)), default=None)

    def parts(self, p, pad=0.8):
        return [
            q
            for q in self.nearby_paths(p["bbox"], pad)
            if q is not p and q["id"] not in self.taken
        ]

    def add(self, kind, form, body, label=None):
        ids = list(dict.fromkeys(p["id"] for p in body))
        if self.taken.intersection(ids):
            return
        self.taken.update(ids)
        self.bodies.append(
            dict(
                id=ids[0],
                paths=ids,
                bbox=union(p["bbox"] for p in body),
                kind=kind,
                form=form,
                name=label["text"] if label else "",
                tag=label["text"]
                if label
                and re.fullmatch(r"(?:P|AC|F|PMP)-?\d+[A-Z]?", label["text"])
                and label.get("confidence", 100) >= 70
                else "",
                ports=[],
                words=[],
                captionIds=[label["id"]] if label and "id" in label else [],
                evidence=dict(shape=form, label=label, topology="unverified"),
                source="程序",
            )
        )

    def vessels(self):
        for p in self.paths:
            b = p["bbox"]
            w, h = dimensions(b)
            if (
                p["id"] in self.taken
                or "C" in p["commands"]
                or not (
                    18 * self.scale < min(w, h)
                    and max(w, h) < self.scale * 380
                    and 0.4 < w / h < 3
                )
            ):
                continue
            vs = self.coords[p["id"]]
            if not 3 <= len(vs) <= 5 or p.get("dash"):
                continue
            vertical = [
                a[0]
                for a, z in zip(vs, vs[1:])
                if abs(a[0] - z[0]) < self.eps and abs(a[1] - z[1]) > 0.5 * h
            ]
            if not vertical:
                continue
            parts = self.parts(p)
            side = [
                q
                for q in parts
                if len(self.coords[q["id"]]) == 2
                and abs(q["bbox"][1] - b[1]) < self.eps
                and q["bbox"][3] <= b[3] + self.eps
                and dimensions(q["bbox"])[0] < self.eps
                and dimensions(q["bbox"])[1] > 0.5 * h
                and min(abs(q["bbox"][0] - b[i]) for i in (0, 2)) < self.eps
            ]
            if not all(
                any(
                    abs(x - b[i]) < self.eps
                    for x in vertical + [q["bbox"][0] for q in side]
                )
                for i in (0, 2)
            ):
                continue
            caps = [
                q
                for q in parts
                if "C" in q["commands"]
                and all(abs(q["bbox"][i] - b[i]) < self.eps for i in (0, 2))
                and (
                    abs(q["bbox"][3] - b[1]) < self.eps
                    or abs(q["bbox"][1] - b[3]) < self.eps
                )
            ]
            same = [
                q
                for q in parts
                if max(abs(a - z) for a, z in zip(q["bbox"], b)) < self.eps
                and 3 <= len(self.coords[q["id"]]) <= 5
            ]
            body = [p, *same, *side, *caps]
            if (label := self.nearby(p, "filter", 0.60 if caps else 0.18)) and (
                caps or len(vs) == 5
            ):
                self.add("filter", "vessel", body, label)
            elif (label := self.nearby(p, "tank", 0.20)) and len(vs) >= 4:
                self.add("tank", "vessel", body, label)
            elif (
                len(vs) == 5
                and (label := self.nearby(p, "compressor", 1.25))
                and label["text"].upper() == "COMPRESSOR"
                and abs(center(label["bbox"])[0] - center(b)[0]) < w * 0.6
                and center(label["bbox"])[1] < b[1]
            ):
                self.add("compressor", "package", body, label)
            elif len(caps) == 1 and len(vs) == 3 and side and self.labels["cylinder"]:
                feet = [
                    q
                    for q in parts
                    if abs(q["bbox"][1] - b[3]) < self.eps
                    and w < dimensions(q["bbox"])[0] < 1.5 * w
                    and abs(center(q["bbox"])[0] - center(b)[0]) < 0.05 * w
                ]
                if (
                    feet
                    and min(
                        dist(center(v["bbox"]), center(b))
                        for v in self.labels["cylinder"]
                    )
                    < 5 * w
                ):
                    self.add(
                        "cylinder",
                        "domeAndFoot",
                        body + feet,
                        self.nearby(p, "cylinder", 5),
                    )

    def pumps(self):
        for p in sorted(self.paths, key=lambda q: -min(dimensions(q["bbox"]))):
            b = p["bbox"]
            w, h = dimensions(b)
            if p["id"] in self.taken or not (
                15 * self.scale < min(w, h)
                and max(w, h) < 140 * self.scale
                and 0.7 < w / h < 1.6
            ):
                continue
            vs = self.coords[p["id"]]
            curves = p["commands"].count("C")
            if curves < 3 and len(vs) < 45:
                continue
            label = self.nearby(p, "pump", 0.92)
            parts = self.parts(p)
            if not label:
                # 带底座和切向出口的双层泵壳。仪表圆圈不具备这三项证据。
                base = [
                    q
                    for q in parts
                    if len(self.coords[q["id"]]) == 4
                    and abs(center(q["bbox"])[0] - center(b)[0]) < 0.08 * w
                    and 0.8 * w < dimensions(q["bbox"])[0] < 1.2 * w
                    and b[3] < center(q["bbox"])[1] < b[3] + 0.25 * h
                ]
                shell = [
                    q
                    for q in parts
                    if q["commands"].count("C") >= 3
                    and dist(center(q["bbox"]), center(b)) < 0.10 * w
                    and 0.85 * w < dimensions(q["bbox"])[0] < 1.15 * w
                ]
                mouth = [
                    q
                    for q in parts
                    if b[2] < q["bbox"][2] < b[2] + 0.6 * w
                    and abs(center(q["bbox"])[1] - b[1]) < 0.22 * h
                    and 4 <= len(self.coords[q["id"]]) <= 8
                    and dimensions(q["bbox"])[0] > 0.5 * w
                ]
                if base and shell and mouth:
                    arc = [
                        q
                        for q in parts
                        if "C" in q["commands"]
                        and abs(q["bbox"][0] - shell[0]["bbox"][0]) < self.eps
                        and abs(q["bbox"][2] - mouth[0]["bbox"][0]) < self.eps
                        and 0.35 * h < dimensions(q["bbox"])[1] < 0.65 * h
                    ]
                    self.add(
                        "pump", "doubleCasing", [p, shell[0], base[0], mouth[0], *arc]
                    )
                continue
            if curves >= 3:
                # 由壳体开口两端沿同线宽原笔闭合出水口。
                group = [p]
                tip = vs[0]
                for _ in range(4):
                    if dist(tip, vs[-1]) < self.eps:
                        break
                    matches = []
                    for q in parts:
                        pts = self.coords[q["id"]]
                        if (
                            q in group
                            or len(pts) > 5
                            or q["strokeWidth"] != p["strokeWidth"]
                        ):
                            continue
                        for a, z in ((pts[0], pts[-1]), (pts[-1], pts[0])):
                            if dist(tip, a) < self.eps:
                                matches.append((q, z))
                    if len(matches) != 1:
                        break
                    q, tip = matches[0]
                    group.append(q)
                if dist(tip, vs[-1]) < self.eps:
                    base = self.base(p, parts)
                    if len(group) > 1 or base:
                        self.add("pump", "volute", group + base, label)
            elif (
                len(vs) > 45
                and abs(vs[0][1] - vs[-1][1]) < self.eps
                and abs(vs[0][0] - vs[-1][0]) > 0.85 * w
            ):
                frame = [
                    q
                    for q in parts
                    if len(self.coords[q["id"]]) == 5
                    and abs(center(q["bbox"])[0] - center(b)[0]) < 0.05 * w
                    and abs(q["bbox"][3] - b[3]) < 0.12 * h
                    and 0.25 * w < dimensions(q["bbox"])[0] < 0.7 * w
                ]
                if frame:
                    self.add("pump", "meteringPump", [p, frame[0]], label)

    def base(self, p, parts):
        b = p["bbox"]
        w, h = dimensions(b)
        for q in parts:
            pts = self.coords[q["id"]]
            if (
                q["bbox"][1] < b[3] - 0.25 * h
                or q["bbox"][3] > b[3] + 0.45 * h
                or "C" in q["commands"]
                or q["dash"]
            ):
                continue
            for a, z in zip(pts, pts[1:]):
                if (
                    max(abs(a[1] - b[3]), abs(z[1] - b[3])) < self.eps
                    and 0.6 * w < abs(a[0] - z[0]) < 1.4 * w
                    and abs((a[0] + z[0]) / 2 - center(b)[0]) < 0.1 * w
                ):
                    return [q]
        return []

    def enclosure(self, box, d):
        # 识别由窄填充面或直线组成的矩形外壳，四边均应包围转子。
        sides = defaultdict(list)
        for p in self.nearby_paths(box, 0.45):
            b = p["bbox"]
            w, h = dimensions(b)
            if p["dash"] or min(w, h) > 0.1 * d or not 1.4 * d < max(w, h) < 2.6 * d:
                continue
            axis = 0 if w < h else 1
            j = 1 - axis
            if b[j] > box[j] or b[j + 2] < box[j + 2]:
                continue
            for i in (axis, axis + 2):
                delta = (box[i] - center(b)[axis]) * (1 if i < 2 else -1)
                if 0 < delta < 0.7 * d:
                    sides[i].append(p)
        if len(sides) != 4:
            return []
        frame = [p for side in sides.values() for p in side]
        outer = union(p["bbox"] for p in frame)
        return [
            p
            for i, side in sides.items()
            for p in side
            if abs(p["bbox"][i] - outer[i]) < 0.1 * d
        ]

    def twin_rotors(self):
        if not self.labels["compressor"]:
            return
        discs = []
        for p in self.paths:
            w, h = dimensions(p["bbox"])
            if (
                15 * self.scale < w < 140 * self.scale
                and 0.9 * w < h < 1.1 * w
                and p["commands"].count("C") >= 2
            ):
                discs.append(p)
        for i, p in enumerate(discs):
            d = dimensions(p["bbox"])[0]
            for q in discs[i + 1 :]:
                if abs(dimensions(q["bbox"])[0] - d) > 0.08 * d:
                    continue
                gap = sorted(
                    abs(x - y) for x, y in zip(center(p["bbox"]), center(q["bbox"]))
                )
                if gap[0] > 0.08 * d or not d <= gap[1] < 1.4 * d:
                    continue
                b = union([p["bbox"], q["bbox"]])
                label = self.nearby(dict(bbox=b), "compressor", 1.55)
                if (
                    label
                    and label["text"].upper().startswith("AC")
                    and dist(center(label["bbox"]), center(b)) < 2.1 * d
                ):
                    self.add(
                        "compressor", "twinRotors", [p, q, *self.enclosure(b, d)], label
                    )

    def horizontal(self):
        for p in self.paths:
            b = p["bbox"]
            w, h = dimensions(b)
            if (
                len(self.coords[p["id"]]) != 2
                or h > self.eps
                or w < 18 * self.scale
                or p["id"] in self.taken
            ):
                continue
            if not self.labels["pump"]:
                continue
            # 两条平行直边，两端分别有弧形封头。
            if not any(
                dist(center(v["bbox"]), center(b)) < 2 * w for v in self.labels["pump"]
            ):
                continue
            parts = self.parts(p)
            for q in parts:
                a = q["bbox"]
                if not (
                    len(self.coords[q["id"]]) == 2
                    and 0.25 * w < a[1] - b[1] < w
                    and dimensions(a)[1] < self.eps
                    and all(abs(a[i] - b[i]) < self.eps for i in (0, 2))
                ):
                    continue
                caps = []
                for i in (0, 2):
                    cap = [
                        z
                        for z in parts
                        if z["commands"].count("C") >= 2
                        and all(
                            dist(u, v) < self.eps
                            for u, v in zip(
                                sorted(
                                    (self.coords[z["id"]][0], self.coords[z["id"]][-1]),
                                    key=lambda t: t[1],
                                ),
                                [(b[i], b[1]), (b[i], a[1])],
                            )
                        )
                    ]
                    if len(cap) == 1:
                        caps += cap
                if len(caps) == 2 and (
                    label := self.nearby(dict(bbox=union([b, a])), "pump", 1.55)
                ):
                    if self.assemblies:
                        shell = union(v["bbox"] for v in [p, q, *caps])
                        x, y = center(label["bbox"])
                        # 端盖包围的位号框不具备泵壳证据。
                        if any(
                            re.search(
                                r"ANNO|TEXT|TAG|LABEL", v.get("layer") or "", re.I
                            )
                            for v in [p, q, *caps]
                        ) or (
                            shell[0] <= x <= shell[2]
                            and shell[1] <= y <= shell[3]
                            and dimensions(shell)[1]
                            < 2.3 * dimensions(label["bbox"])[1]
                        ):
                            continue
                    self.add(
                        "pump",
                        "horizontalCasing",
                        [p, q, *caps],
                        label,
                    )
                    break

    def detect(self):
        self.vessels()
        self.twin_rotors()
        self.pumps()
        self.horizontal()
        return self.bodies
