"""工程对象、非介质归属、实际端口与入口到终点的路径。识别阶段不读教师参考。"""

import json

from containment import search
from controls import detect
from field_solver import Field, ports_graph
from graph_view import intersects
from line_edits import active_lines
from postcheck import scan
from repair_graph import build
from runtime import center, index
from sheet import Sheet, number
from split_fields import Extended

PAGE = [0, 0, 2448, 1584]


def clean(data):
    return json.loads(json.dumps(data, allow_nan=False))


def short(k):
    return ("A" if k.startswith("aux-") else "E") + str(number(k))


def port_map(o):
    return {str(number(p["source"])): p for p in o["ports"]}


def paths(g):
    return [list(map(short, r["order"])) for r in g["delivery"]]


def anatomy(o):
    return {k: v for k, v in o.items() if k not in ("source", "ports")}


def rebuild(s, objects):
    items = index(objects)
    if len(items) != len(objects):
        raise ValueError("同一实体重复")
    links, routes = ports_graph(items, active_lines(s, objects))
    aux = []
    for o in objects:
        if o.get("peer"):
            if o["peer"] not in items:
                raise ValueError("所属对象缺失")
            aux.append(
                dict(
                    src=o["id"],
                    dst=o["peer"],
                    paths=[v["path"] for v in o["contacts"]],
                    kind=o["kind"],
                    process=False,
                )
            )
    # 共同支管可达不代表有向输送。可从入口、储罐或已核实的泵排出口出发，在储罐或出口结束。
    delivery = []
    for route in routes:
        first, last = map(items.get, (route["order"][0], route["order"][-1]))
        if (
            route["directed"]
            and (
                first.get("role") == "in"
                or first["kind"] == "tank"
                or (
                    first["kind"] == "pump"
                    and (
                        first.get("discharge")
                        or first.get("approvedOrder") == route["order"]
                        and first.get("connection")
                    )
                )
            )
            and (last.get("role") == "out" or last["kind"] == "tank")
        ):
            # 回流可以进入工艺关系，但重复经过同一接点的走法不再算作另一条输送路线。
            points = [tuple(pt) for part in route["points"] for pt in part]
            if len(set(points)) == len(points):
                if first.get("connection"):
                    if route["order"] != first["approvedOrder"]:
                        continue
                    route = dict(route, inferences=first["assumptions"])
                delivery.append(route)
    graph = dict(
        objects=objects,
        links=links,
        routes=routes,
        claims=[],
        delivery=delivery,
        auxiliaryLinks=aux,
    )
    if getattr(routes, "truncated", False):
        # 路线枚举达到上限，routes 和 delivery 均不完整，需缩小范围后再查。
        graph["routesTruncated"] = len(routes)
    return clean(graph)


class Drawing(Sheet):
    def __init__(self, raw, extended=True):
        self.raw = raw
        self.paths = {
            number(p["id"]): p
            for p in self.raw["paths"]
            if p["kind"] == "path" and p["commands"]
        }
        self.words = {
            number(t["id"]): t for t in self.raw["texts"] if t["source"] == "PDF text"
        }
        self.engine = (Extended if extended else Field)(self.raw)
        self.lines = self.engine.lines
        self.base = clean(self.engine.materialize(self.engine.automatic(True)))
        self.owners = {
            number(k): o["id"] for o in self.base["objects"] for k in o["paths"]
        }
        proposals = [("扫描", x) for x in detect(self)] + list(search(self))
        proposals.extend(("扫描", a) for a, _ in scan(self))
        graph, self.candidates = build(self, proposals)
        self.full = rebuild(self, graph["objects"])
        self.parts = {short(o["id"]): o for o in self.full["objects"]}

    def contact(self, o):
        """阀体的左右端面与执行机构上出现的线端分别列出。"""
        if o["kind"] != "valve":
            return []
        x, y, b, c = o["bbox"]
        h = (y + c) / 2
        evidence = []
        for line in self.lines:
            for a in [line["a"], line["b"]]:
                if min(abs(a[0] - x), abs(a[0] - b)) < 3 and y - 40 < a[1] < c + 3:
                    evidence.append(
                        [
                            number(line["id"]),
                            round(a[0], 2),
                            round(a[1], 2),
                            round(a[1] - h, 2),
                        ]
                    )
        return evidence


def local(box, p):
    return [round(100 * (p[i] - box[i]) / (box[i + 2] - box[i]), 1) for i in [0, 1]]


def visible(o, box):
    return intersects(o["bbox"], box)


def caption(o):
    return " ".join(v for v in [o.get("tag"), o.get("name")] if v)


def describe(o, box):
    return [
        short(o["id"]),
        o["kind"],
        caption(o),
        local(box, center(o["bbox"])),
        list(port_map(o)),
        short(o["peer"]) if o.get("peer") else "",
    ]


def inventory(g, box):
    return [describe(o, box) for o in g["objects"] if visible(o, box)]


def jump(rect, page=None):
    """百分比范围换算为页面坐标。未给页面时沿用早期两张研发图的尺寸。"""
    page = page or PAGE
    if (
        not isinstance(rect, list)
        or len(rect) != 4
        or any(type(t) not in (int, float) or not 0 <= t <= 100 for t in rect)
    ):
        raise ValueError("坐标不合法")
    a, b, c, d = [round(v * page[2 + i % 2] / 100) for i, v in enumerate(rect)]
    if c - a < 36 or d - b < 36:
        raise ValueError("范围太小或次序不对")
    return [a, b, c, d]


def gaps(g):
    """仅依据现图列出未接通的出口和单端设备，保留未知。"""
    ends = {p["order"][-1] for p in g["delivery"]}
    return [
        short(o["id"])
        for o in g["objects"]
        if (o.get("role") == "out" and o["id"] not in ends)
        or (o["kind"] in ("valve", "meter") and len(o["ports"]) != 2)
    ]
