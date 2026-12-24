"""从接续框和图签读取对端图号。图号、接续号和方向均须独立核对。"""

import re

from field_geometry import segment, row_text, pt
from runtime import center, dimensions, point_on

SHEET = re.compile(r"[A-Z]{1,4}\d*(?:-\d+|\d{2,})[A-Z]?")
KEY = re.compile(r"[A-Z]\d{0,2}")


def drawing_id(raw):
    width, height = raw["width"], raw["height"]
    candidates = [
        w
        for w in raw["texts"]
        if w["source"] == "PDF text"
        and SHEET.fullmatch(w["text"])
        and w["bbox"][0] > 0.9 * width
        and w["bbox"][1] > 0.9 * height
    ]
    if len(candidates) == 1:
        return candidates[0]["text"]


def frames(paths, words):
    """水平单向接续框。尖端进图为入口，平端接管为出口。"""
    for p in paths:
        x, y, r, b = p["bbox"]
        w, h = dimensions(p["bbox"])
        if p["dash"] or not 2 * h < w < 6 * h or h <= 0:
            continue
        vs = segment(p)
        if len(vs) < 6 or vs[0] != vs[-1]:
            continue
        mid = (y + b) / 2
        tips = [a for a, v in vs[:-1] if abs(v - mid) < h * 0.03]
        if len(tips) != 1 or abs(tips[0] - r) > h * 0.03:
            continue
        labels = [
            t
            for t in words
            if x - h * 0.1 < center(t["bbox"])[0] < r + h * 0.1
            and b < center(t["bbox"])[1] < b + 1.5 * h
        ]
        roles = [t["text"] for t in labels if t["text"] in ("FROM", "TO")]
        if len(roles) != 1:
            continue
        inlet = roles[0] == "FROM"
        numbers = [
            t
            for t in words
            if SHEET.fullmatch(t["text"])
            and x < center(t["bbox"])[0] < r
            and y < center(t["bbox"])[1] < b
        ]
        keys = [
            t
            for t in words
            if KEY.fullmatch(t["text"])
            and abs(center(t["bbox"])[1] - mid) < h / 3
            and (
                x - 1.2 * h < center(t["bbox"])[0] < x
                if inlet
                else r < center(t["bbox"])[0] < r + 1.2 * h
            )
        ]
        evidence = dict(shape="offPage", faces=[pt([r if inlet else x, mid])])
        if len(numbers) == len(keys) == 1:
            evidence["connector"] = dict(
                key=keys[0]["text"],
                peer=numbers[0]["text"],
                words=[keys[0]["id"], numbers[0]["id"]],
            )
        yield dict(
            id=p["id"],
            kind="terminal",
            form="offPage",
            bbox=p["bbox"],
            paths=[p["id"]],
            ports=[],
            role="in" if inlet else "out",
            words=[t["id"] for t in labels + numbers + keys],
            captionIds=[],
            name=row_text(labels),
            tag="",
            source="程序",
            evidence=evidence,
        )


def reference(obj, words):
    """分笔绘制的窄框以实接端口为锚，须有同排接续编号和对端图号。"""
    evidence = obj.get("evidence", {})
    if "connector" in evidence:
        return evidence["connector"]
    if obj.get("form") != "boundaryText" or len(obj["ports"]) != 1:
        return None
    x, y = obj["ports"][0]["point"]
    sign = -1 if obj["role"] == "in" else 1
    row = []
    for t in words:
        a, b = center(t["bbox"])
        h = dimensions(t["bbox"])[1]
        if abs(b - y) < 0.5 * h and 0 < (a - x) * sign < 12 * h:
            row.append(t)
    targets = [w for w in row if SHEET.fullmatch(w["text"])]
    keys = [w for w in row if KEY.fullmatch(w["text"])]
    if len(targets) == len(keys) == 1 and keys[0]["bbox"][2] < targets[0]["bbox"][0]:
        return dict(
            key=keys[0]["text"],
            peer=targets[0]["text"],
            words=[keys[0]["id"], targets[0]["id"]],
        )


def measurements(row, branches, objects):
    segments = [(a, b) for part in row["points"] for a, b in zip(part, part[1:])]
    if len(segments) == len(row["paths"]):
        pairs = list(zip(row["paths"], segments))
    else:
        # 共用端面的连接没有独立管笔，段数与笔数不再一一对应。改为核对主管笔和位置。
        pairs = [(source, seg) for source in row["paths"] for seg in segments]
    return [
        dict(tag=objects[t["instrument"]]["tag"], **t)
        for t in branches
        if any(t["main"] == source and point_on(t["at"], a, b) for source, (a, b) in pairs)
    ]


def read_page(raw, graph):
    if any(graph["source"][k] != raw[k] for k in ("sha256", "page", "width", "height")):
        raise ValueError("单页原图与工程对象来源不符")
    sheet = drawing_id(raw)
    if not sheet:
        raise ValueError("图签缺少唯一图号")
    words = [w for w in raw["texts"] if w["source"] == "PDF text"]
    paths = (p for p in raw["paths"] if p["kind"] == "path" and p["commands"])
    symbols = {o["id"]: o for o in graph["objects"]}
    # 未接入管网的独立框只提供图号互指证据，不能生成可通行的路线。
    candidates = [o for o in symbols.values() if o["kind"] == "terminal"]
    candidates.extend(o for o in frames(paths, words) if o["id"] not in symbols)
    ends = []
    for obj in candidates:
        ref = reference(obj, words)
        if not ref:
            continue
        ports = obj["ports"]
        direction = {"in": "out", "out": "in"}[obj["role"]]
        attached = len(ports) == 1 and ports[0].get("direction") == direction
        ends.append(
            dict(
                **ref,
                sheet=sheet,
                id=obj["id"],
                role=obj["role"],
                bbox=obj["bbox"],
                name=obj.get("name", ""),
                port=ports[0] if attached else None,
            )
        )
    routes = []
    for row in graph["delivery"]:
        if row["directed"]:
            order = row["order"]
            routes.append(
                dict(
                    sheet=sheet,
                    order=order,
                    paths=row["paths"],
                    measurements=measurements(
                        row, graph.get("measurementBranches", []), symbols
                    ),
                    points=row["points"],
                    labels=[
                        symbols[k].get("tag")
                        or symbols[k].get("name")
                        or symbols[k]["kind"]
                        for k in order
                    ],
                )
            )
    return dict(
        sheet=sheet, sha256=raw["sha256"], page=raw["page"], ends=ends, routes=routes
    )


def chains(routes):
    """只沿相同的整条页内路线继续接续。允许回到同一页，禁止重复经过同一条路线。"""
    followers = {}
    targets = set()
    for step in routes:
        left, right = step["upstream"], step["downstream"]
        followers.setdefault(id(left), []).append(step)
        targets.add(id(right))
    stack = [
        ([step["upstream"]], [])
        for step in routes
        if id(step["upstream"]) not in targets
    ]
    seen = set()
    while stack:
        parts, keys = stack.pop()
        state = tuple(map(id, parts))
        if state in seen:
            continue
        seen.add(state)
        if state[-1] not in followers:
            yield dict(keys=keys, parts=parts)
        for step in followers.get(state[-1], []):
            right = step["downstream"]
            if id(right) not in state:
                stack.append((parts + [right], keys + [step["key"]]))


def trace_pages(pages):
    """只接续相邻两张图上已验证的有向路径，保留每张图内的编号和坐标。"""
    index = {p["sheet"]: p for p in pages}
    if len(index) != len(pages):
        raise ValueError("同一批图纸中存在重复图号")
    groups = {}
    pending, pairs, routes = [], [], []
    for page in pages:
        for end in page["ends"]:
            sheets = tuple(sorted((end["sheet"], end["peer"])))
            groups.setdefault((sheets, end["key"]), []).append(end)
    for (sheets, key), ends in sorted(groups.items()):
        if (
            len(ends) != 2
            or len({e["sheet"] for e in ends}) != 2
            or {e["role"] for e in ends} != {"out", "in"}
        ):
            pending.append(
                dict(ends=ends, reason="缺少唯一、图号互指且方向相反的接续框")
            )
            continue
        dst, src = sorted(ends, key=lambda e: e["role"])
        start = len(routes)
        if src["port"] and dst["port"]:
            for left in index[src["sheet"]]["routes"]:
                if (
                    left["order"][-1] != src["id"]
                    or left["points"][-1][-1] != src["port"]["point"]
                ):
                    continue
                for right in index[dst["sheet"]]["routes"]:
                    if (
                        right["order"][0] == dst["id"]
                        and right["points"][0][0] == dst["port"]["point"]
                    ):
                        routes.append(dict(key=key, upstream=left, downstream=right))
        pairs.append(
            dict(key=key, upstream=src, downstream=dst, routeCount=len(routes) - start)
        )
        if len(routes) == start:
            pending.append(
                dict(ends=[src, dst], reason="接续框配对，缺少两端实接的页内有向路径")
            )
    return dict(
        sheets=[{k: p[k] for k in ("sheet", "sha256", "page")} for p in pages],
        pairs=pairs,
        pending=pending,
        routes=routes,
        chains=list(chains(routes)),
    )
