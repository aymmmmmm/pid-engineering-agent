"""按原文、空间范围与物理端口分别验证。程序和读图建议共享证据。"""

import re
from collections import defaultdict, deque
from math import dist

from field_geometry import infrastructure, key, near, row_text, segment
from runtime import center, contains, dimensions, index, point

LABELS = {
    "tank": r"\b(TANK|RESERVOIR|WELL|SUMP)\b",
    "pump": r"\bPUMPS?\b",
    "basin": r"\b(BASIN|CHAMBER|CHANNEL|VAULT)\b",
    "valve": r"\bVALVES?\b",
    "filter": r"\b(FILTERS?|STRAINERS?)\b",
}


# 并联设备之间的无向管段会让可达走法按阶乘增长。超过上限即停止枚举并留下标记。
ROUTE_LIMIT = 50000


class Routes(list):
    """路线列表。truncated 为真表示枚举达到上限，列表不完整。"""

    truncated = False


def role(name):
    for label, pattern in LABELS.items():
        if re.search(pattern, name.upper()):
            return label
    return ""


def where(block, item, raw):
    if not point(item.get("at"), 2):
        return None
    b = block["box"]
    return [
        size * (b[j] + (b[j + 2] - b[j]) * item["at"][j] / 1000) / 1000
        for j, size in enumerate((raw["width"], raw["height"]))
    ]


def paired_port(objs, src, port):
    """两件共用一个端面时，双方必须各有一个方向相反、归属明确的口。"""
    dst = port.get("mate")
    if dst == src or dst not in objs:
        return False

    def matches(obj, target, direction):
        faces = obj.get("evidence", {}).get("faces", [])
        if (
            obj.get("form") != "inline"
            or len(faces) != 2
            or faces[int(direction == "out")] != port["point"]
        ):
            return False
        same = [p for p in obj["ports"] if p["point"] == port["point"]]
        return (
            len(same) == 1
            and same[0].get("mate") == target
            and same[0]["direction"] == direction
            and same[0]["source"] in obj["paths"]
        )

    direction = port["direction"]
    return (
        direction in ("in", "out")
        and matches(objs[src], dst, direction)
        and matches(objs[dst], src, "out" if direction == "in" else "in")
    )


def ports_graph(objs, lines):
    # 只连接真实工艺端点。对中间设备，单独记录两个口之间是否可以穿越。
    arrows = {e["id"] for e in lines if e["flow"] and not e.get("inferred")}
    graph = defaultdict(list)
    for e in lines:
        graph[tuple(e["a"])].append((tuple(e["b"]), e["id"], 1 if e["flow"] else 0))
        graph[tuple(e["b"])].append((tuple(e["a"]), e["id"], -1 if e["flow"] else 0))
    stops = defaultdict(list)
    for k, o in objs.items():
        for p in o["ports"]:
            stops[tuple(p["point"])].append(k)
    links = []
    for src, o in objs.items():
        for port in o["ports"]:
            start = tuple(port["point"])
            # 共用端面的两件之间没有独立管笔。只接受双方都明确指向对方的端口。
            if port.get("mate"):
                target = port["mate"]
                if port["direction"] == "out" and paired_port(objs, src, port):
                    links.append(
                        dict(
                            src=src,
                            dst=target,
                            paths=[],
                            points=[list(start)],
                            flow=True,
                            arrow=False,
                        )
                    )
                continue
            q = deque([(start, [], [start], [])])
            seen = {start}
            while q:
                pos, path, pts, votes = q.popleft()
                if pos != start and stops[pos]:
                    for end in stops[pos]:
                        if src == end:
                            continue
                        roles = [o.get("role"), objs[end].get("role")]
                        signs = set(votes)
                        for i, r in enumerate(roles):
                            if r:
                                signs.add(1 if (i == 0) == (r == "in") else -1)
                        if -1 in signs:
                            continue
                        links.append(
                            dict(
                                src=src,
                                dst=end,
                                paths=path,
                                points=pts,
                                flow=bool(signs),
                                arrow=not arrows.isdisjoint(path),
                            )
                        )
                    continue
                for nxt, edge, flow in graph[pos]:
                    if nxt not in seen:
                        seen.add(nxt)
                        q.append(
                            (
                                nxt,
                                path + [edge],
                                pts + [nxt],
                                votes + ([flow] if flow else []),
                            )
                        )
    routes = Routes()
    leaving = defaultdict(list)
    for link in links:
        leaving[link["src"]].append(link)
    for link in links:
        if routes.truncated:
            break
        q = [([link["src"], link["dst"]], [link])]
        while q:
            if len(routes) >= ROUTE_LIMIT:
                routes.truncated = True
                break
            walk, steps = q.pop()
            routes.append(
                dict(
                    order=walk,
                    paths=[x for s in steps for x in s["paths"]],
                    points=[s["points"] for s in steps],
                    directed=any(s["flow"] for s in steps)
                    and all(
                        s["flow"]
                        or len(steps) > 1
                        and objs[s["dst"]]["kind"] == "meter"
                        and len(objs[s["dst"]]["ports"]) == 2
                        for s in steps
                    ),
                )
            )
            k = walk[-1]
            if (
                objs[k]["kind"]
                not in (
                    "basin",
                    "valve",
                    "pump",
                    "meter",
                    "filter",
                    "reducer",
                    "seal",
                    "coupling",
                    "expansion_joint",
                )
                or len(objs[k]["ports"]) != 2
            ):
                continue
            for other in leaving[k]:
                if (
                    other["dst"] not in walk
                    and other["points"][0] != steps[-1]["points"][-1]
                ):
                    q.append((walk + [other["dst"]], steps + [other]))
    return links, routes


class Field:
    def __init__(self, raw):
        self.raw = raw
        self.forms, self.lines = infrastructure(raw)
        self.words = index(raw["texts"])
        self.paths = index(raw["paths"])
        used = {k for o in self.forms for k in o["words"]}
        self.free = [
            v
            for t, v in self.words.items()
            if t not in used
            and v["source"] == "PDF text"
            and v["text"].strip()
            and v["text"] != "o"
            and dimensions(v["bbox"])[1] < 24
        ]
        self.views = {o["id"]: self.caption(o) for o in self.forms}

    def caption(self, o):
        b = o["bbox"]
        x, y = center(b)
        w, h = dimensions(b)
        available = []
        for word in self.free:
            a = word["bbox"]
            u, v = center(a)
            if o["form"] == "instrument":
                # 同一排的邻居只可使用归属本列的标题文字。
                inside = 0 < b[1] - v < 2.25 * h and abs(x - u) < 0.87 * w
                if inside and any(
                    t["form"] == "instrument"
                    and abs(center(t["bbox"])[1] - y) < 0.45 * h
                    and abs(center(t["bbox"])[0] - u) < abs(x - u)
                    for t in self.forms
                ):
                    continue
            elif o["form"] == "terminal":
                right = o["ports"][0]["point"][0] < x
                inside = abs(v - y) < 1.75 * h and (
                    b[2] - 3 < u < b[2] + 2.8 * w
                    if right
                    else b[0] - 2.8 * w < u < b[0] + 3
                )
            else:
                inside = 0 < v - b[3] < max(46, min(90, h)) and abs(u - x) < max(
                    0.5 * w, 44
                )
            if inside:
                available.append(word)
        return available

    def automatic(self, wide):
        result = {}
        for o in self.forms:
            form = o["form"]
            if form == "meter" and not o["tag"]:
                continue
            words = self.views[o["id"]]
            if form == "meter":
                words = []
            if not wide and form == "instrument":
                words = [
                    t
                    for t in words
                    if abs(center(o["bbox"])[0] - center(t["bbox"])[0])
                    < dimensions(o["bbox"])[0] * 0.57
                ]
            name = row_text(words)
            kind = form if form in ("instrument", "terminal", "meter") else role(name)
            if not kind or (form == "terminal" and not name):
                continue
            result[o["id"]] = dict(
                o,
                kind=kind,
                name=name,
                captionIds=[t["id"] for t in words],
                source="程序",
            )
        return result

    def extra(self, item, at):
        # 无既有轮廓时从提议中心沿原始笔画查找。必须有可核对名称及管线端点。
        kind = item["kind"]
        if kind not in LABELS or role(item["name"]) != kind:
            return []
        candidates = []
        for p in self.paths.values():
            b = p["bbox"]
            if p["kind"] != "path" or p["fill"] != "none" or not contains(b, *at, 3):
                continue
            w, h = dimensions(b)
            if (
                min(w, h) < 12
                or max(w, h) > self.raw["width"] * 0.4
                or not 0.17 < w / h < 6
            ):
                continue
            vs = segment(p)
            if len(vs) < 4 or not near(vs[0], vs[-1]):
                continue
            anchors = {}
            for e in self.lines:
                for u, v in [(e["a"], e["b"]), (e["b"], e["a"])]:
                    if not contains(b, *v, 0.5) and any(near(u, z) for z in vs):
                        anchors[u] = e["id"]
            if len(anchors) < 2:
                continue
            o = dict(
                id=p["id"],
                form="free",
                bbox=b,
                paths=[p["id"]],
                ports=[dict(point=t, source=k) for t, k in anchors.items()],
                words=[],
                tag="",
            )
            if key(row_text(self.caption(o))) == key(item["name"]):
                candidates.append(o)
        return candidates

    def proposal(self, block, item):
        if (
            not isinstance(item, dict)
            or not all(
                isinstance(item.get(k), str)
                for k in ("name", "kind", "tag", "evidence")
            )
            or not item["evidence"].strip()
        ):
            return None, "缺少必要证据"
        at = where(block, item, self.raw)
        if at is None:
            return None, "位置无效"
        kind = item["kind"]
        hits = []
        for o in self.forms:
            form = o["form"]
            if form in ("instrument", "meter", "terminal"):
                if form != kind:
                    continue
            elif kind not in (role(item["name"]), "other"):
                continue
            if form in ("instrument", "meter") and (
                not key(o["tag"]) or key(o["tag"]) != key(item["tag"])
            ):
                continue
            if form == "terminal" and not item["name"]:
                continue
            radius = max(
                48,
                0.6 * max(dimensions(o["bbox"])),
                self.raw["width"] * (block["box"][2] - block["box"][0]) * 0.000085,
            )
            if dist(center(o["bbox"]), at) > radius and not (
                item["name"]
                and key(row_text(self.views[o["id"]])) == key(item["name"])
                and dist(center(o["bbox"]), at) < self.raw["width"] * 0.125
            ):
                continue
            words = self.views[o["id"]]
            if form == "meter":
                words = []
            if item["name"] and not key(item["name"]) == key(row_text(words)):
                if form != "instrument":
                    continue
                # 不将另一个同号仪表的标题附到此处。
                if words:
                    continue
            if form not in ("instrument", "terminal", "meter") and not role(
                row_text(words)
            ):
                continue
            hits.append(o)
        if not hits:
            hits = self.extra(item, at)
        if len(hits) != 1:
            return None, (
                "同号位置或归属不唯一" if hits else "位置、类别、文字或接管不符"
            )
        o = hits[0]
        words = self.views[o["id"]] if o["id"] in self.views else self.caption(o)
        name = item["name"] if kind != "meter" else ""
        if name and key(name) != key(row_text(words)):
            return None, "原文与说明不符"
        if kind not in ("instrument", "meter", "terminal"):
            kind = role(name)
            if not kind:
                return None, "名称没有工程类别证据"
        return dict(
            o,
            kind=kind,
            name=row_text(words) if name else "",
            captionIds=[t["id"] for t in words] if name else [],
            source=block["key"],
        ), "采用"

    def read(self, blocks):
        log = []
        found = {}
        for block in blocks:
            for item in block["output"].get("items", []):
                obj, reason = self.proposal(block, item)
                rec = dict(view=block["key"], item=item, status=reason)
                if obj:
                    k = obj["id"]
                    rec["id"] = k
                    if k in found and (found[k]["name"] or not obj["name"]):
                        rec["status"] = "重复"
                    else:
                        found[k] = obj
                log.append(rec)
        return found, log

    def materialize(self, objects, blocks=()):
        links, routes = ports_graph(objects, self.lines)
        claims = []
        for b in blocks:
            for names in b["output"].get("routes", []):
                if not isinstance(names, list) or not all(
                    type(s) is str and key(s) for s in names
                ):
                    continue
                matches = []
                for r in routes:
                    if len(names) != len(r["order"]) or not r["directed"]:
                        continue
                    if all(
                        key(n) in (key(objects[i]["tag"]), key(objects[i]["name"]))
                        for n, i in zip(names, r["order"])
                    ):
                        matches.append(r["order"])
                claims.append(
                    dict(
                        view=b["key"],
                        names=names,
                        accepted=matches[0] if len(matches) == 1 else None,
                    )
                )
        result = dict(
            objects=list(objects.values()), links=links, routes=routes, claims=claims
        )
        if routes.truncated:
            result["routesTruncated"] = ROUTE_LIMIT
        return result
