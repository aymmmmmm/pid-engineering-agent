"""由原图测量备选修改。仅在模型调用测量工具后可见。"""

from itertools import combinations, product

from graph_view import intersects
from pen_review import (
    check_body,
    contact,
    divider,
    endpoints,
    meter_lead,
    occupied,
    runs,
)
from raw_page import by_id


def identity(kind, ends, ids):
    return (kind, tuple(sorted(ends)), tuple(sorted(ids)))


def enumerate_geometry(s, g):
    """从同一组未占用笔枚举兼容对象、单段和一次折转的组合。"""
    items = by_id(g)
    used = occupied(g)
    free = {k: p for k, p in s.paths.items() if k not in used}
    results = set()
    for name, o in items.items():
        if o["kind"] not in ("instrument", "basin", "tank"):
            continue
        kind = "panel" if o["kind"] == "instrument" else "internal"
        near = [i for i, p in free.items() if intersects(p["bbox"], o["bbox"])]
        for i in near:
            if divider(s, o, free[i]):
                results.add(identity("divider", [name], [i]))
        for a, b in combinations(near, 2):
            try:
                check_body(kind, o, [free[a], free[b]])
                results.add(identity(kind, [name], [a, b]))
            except ValueError:
                pass
    groups = [ids for ids in runs(s) if len(ids) >= 3 and set(ids) <= free.keys()]
    for ids in groups + [a + b for a, b in combinations(groups, 2)]:
        try:
            tips = endpoints([free[i] for i in ids])
        except ValueError:
            continue
        owners = [[k for k, o in items.items() if contact(s, o, z)] for z in tips]
        for a, b in product(*owners):
            if a != b and "instrument" in (items[a]["kind"], items[b]["kind"]):
                results.add(identity("dash", [a, b], ids))
    return results


def options(s, g, residual):
    for owner, body, tip, fill in residual["contours"]:
        yield dict(kind="mark", owner=owner, body=body, tip=tip, fill=fill)
    for instrument, valve, pen in residual["segments"]:
        yield dict(kind="wire", instrument=instrument, valve=valve, body=[pen])
    for kind, ends, ids in sorted(enumerate_geometry(s, g)):
        if kind == "dash":
            # 转折处可能有支线汇入，保留给模型另行取证。
            if any(
                p["bbox"][2] - p["bbox"][0] > 1 for p in (s.paths[i] for i in ids)
            ) and any(
                p["bbox"][3] - p["bbox"][1] > 1 for p in (s.paths[i] for i in ids)
            ):
                continue
        yield dict(
            kind=kind,
            ends=list(ends),
            pens=",".join(map(str, ids))
            if ids[-1] - ids[0] + 1 != len(ids)
            else f"{ids[0]}-{ids[-1]}",
        )
    free = s.paths.keys() - occupied(g)
    items = by_id(g)
    for name, obj in items.items():
        if obj["kind"] != "meter":
            continue
        for tag, ins in items.items():
            if ins["kind"] == "instrument" and ins.get("tag") == obj.get("tag"):
                for i in sorted(free):
                    if meter_lead(s, ins, obj, s.paths[i]):
                        yield dict(kind="meterLead", ends=[tag, name], pens=str(i))
