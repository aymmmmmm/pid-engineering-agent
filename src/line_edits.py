"""从当前版本内的阀门端面切分原管段。草稿、放弃、撤销均不改动原始线表。"""

from collections import Counter
from math import dist
import re

from overlay import valves, layer


def split_at_faces(lines, main, faces, eps):
    (left, y), (right, t) = faces
    if not left < right or abs(y - t) > eps:
        raise ValueError("阀端面次序或轴线不符")
    result = []
    matches = []
    for e in lines:
        a, b = e["a"], e["b"]
        lo, hi = sorted([a[0], b[0]])
        if (
            e["id"] == main
            and max(abs(y - a[1]), abs(y - b[1])) < eps
            and lo + eps < left < right < hi - eps
        ):
            if not e.get("flow") or not e.get("inferred"):
                raise ValueError("只在已定向的直管上切分，不能占用箭头")
            first, last = faces if a[0] < b[0] else faces[::-1]
            matches.append((first, last))
            result.extend([dict(e, b=first), dict(e, a=last)])
        else:
            result.append(e)
    if len(matches) != 1:
        raise ValueError("两个端面须在同一条管段内部且不跨分支")
    return result, matches[0]


def inline_pens(objects):
    inline = {
        i
        for o in objects
        if (o.get("connection") or {}).get("kind") == "journey"
        for i in o.get("approvedOrder", [])[1:-1]
    }
    return {
        pen
        for o in objects
        if o["id"] in inline and o.get("form") == "inline"
        for pen in o["paths"]
    }


def active_lines(sheet, objects):
    lines = sheet.lines
    if any(e.get("standIn") for e in lines):
        # 无名的沿线图形由一段桥接线代过。图形成为对象后，它两个管口之间的桥接线作废。
        ports = [{tuple(p["point"]) for p in o["ports"]} for o in objects]
        lines = [
            e
            for e in lines
            if not e.get("standIn")
            or not any({tuple(e["a"]), tuple(e["b"])} <= held for held in ports)
        ]
    if any(o.get("discharge") or o.get("equipped") for o in objects):
        from process_walk import verified_lines

        lines = lines + verified_lines(sheet, objects, lines)
    if any(o.get("connection") for o in objects):
        from mapped_route import verified_lines

        directed = verified_lines(sheet, objects, lines)
        replaced = {e["id"] for e in directed}
        # 按路线复算确认的部件端面属于部件本身，不能同时作为无向外管。
        owned = inline_pens(objects)
        if owned & replaced or any(e["flow"] and e["id"] in owned for e in lines):
            raise ValueError("部件原笔与有向管线重叠")
        lines = [e for e in lines if e["id"] not in replaced | owned] + directed
    for o in objects:
        if o.get("fieldRoute"):
            from field_survey import route

            spec = o["fieldRoute"]
            verified = route(
                sheet, objects, spec["order"], set(spec["pens"]), spec["partial"]
            )
            if {e["id"] for e in verified} & {e["id"] for e in lines}:
                raise ValueError("管段已占用")
            lines = lines + verified
    for o in objects:
        if o.get("splice"):
            lines, _ = split_at_faces(
                lines, o["splice"], o["evidence"]["faces"], max(sheet.box) * 0.48 / 2400
            )
    return lines


def splice_valve(s, g, main, pens, eps):
    from drawing_tools import rebuild_all
    from pen_review import free_text

    if type(main) is not int or main not in s.paths:
        raise ValueError("主管原笔号无效")
    pipe = s.paths[main]
    if not any(pipe["id"] in link["paths"] for link in g["links"]):
        raise ValueError("主管须已有实际上下游连接")
    if not layer(pipe, "PIPE|PIPING|PROCESS") or not all(
        layer(p, "VALV|VALVE") for p in pens
    ):
        raise ValueError("须指定工艺管和阀门图层上的实体笔")
    labels = [
        w
        for w in free_text(s, g)
        if re.fullmatch(r"[A-Z]{1,4}V\d*-\d+[A-Z]?", w["text"])
    ]
    selected = {p["id"] for p in pens}
    found = []
    for e in active_lines(s, g["objects"]):
        if e["id"] != pipe["id"] or abs(e["a"][1] - e["b"][1]) > eps:
            continue
        a, b = sorted([e["a"][0], e["b"][0]])
        for o in valves(pens, labels, a, b, e["a"][1], eps):
            if set(o["paths"]) == selected:
                found.append(o)
    if len(found) != 1:
        raise ValueError("所选原笔须能唯一核对阀位号、双端面和内部轮廓")
    valve = found[0]
    faces = valve["evidence"]["faces"]
    _, pair = split_at_faces(active_lines(s, g["objects"]), pipe["id"], faces, eps)
    for v in g.get("measurementBranches", []):
        if (
            v["main"] == pipe["id"]
            and faces[0][0] - eps <= v["at"][0] <= faces[1][0] + eps
        ):
            raise ValueError("阀体覆盖测量支路")
    valve.update(
        source="Agent",
        splice=pipe["id"],
        ports=[
            dict(point=p, source=pipe["id"], direction=d)
            for p, d in zip(pair, ("in", "out"))
        ],
    )
    updated = rebuild_all(s, g["objects"] + [valve])
    key = valve["id"]
    upstream = [e for e in updated["links"] if e["dst"] == key]
    downstream = [e for e in updated["links"] if e["src"] == key]
    if not upstream or not downstream:
        raise ValueError("两端没有实际的上下游对象")

    def original_links(graph):
        return Counter(
            (e["src"], e["dst"])
            for e in graph["links"]
            if key not in (e["src"], e["dst"])
        )

    pairs = original_links(updated)
    pairs.update((a["src"], b["dst"]) for a in upstream for b in downstream)

    def routes(graph):
        return Counter(
            tuple(i for i in route["order"] if i != key) for route in graph["delivery"]
        )

    if pairs != original_links(g) or routes(updated) != routes(g):
        raise ValueError("阀体以外的连通关系发生变化")
    if any(dist(pair[0], e["points"][-1]) > eps for e in upstream) or any(
        dist(pair[1], e["points"][0]) > eps for e in downstream
    ):
        raise ValueError("上下游与真实阀口不符")
    return updated
