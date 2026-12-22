"""识别两段圆弧围住位号、两根短管经双端面圆形构件接至主管的取压支路。"""

import re
from math import dist

from branch_edits import component, round_frame
from inline_symbols import on_shell
from pen_review import axis, free_text, occupied
from runtime import center, dimensions, point_on, union
from sheet import number


def one(items):
    items = list(items)
    return items[0] if len(items) == 1 else None


def branch(ring, pens, words, lines, eps):
    x, y = center(ring["bbox"])
    w = dimensions(ring["bbox"])[0]
    # 此型式的两个端面间距为圆直径的两倍，圆本身不接触端面。
    bars = [
        one(
            p
            for p in pens
            if axis(p) == 0
            and dist(center(p["bbox"]), (x, v)) < eps
            and abs(dimensions(p["bbox"])[0] - w) < eps
        )
        for v in (y - w, y + w)
    ]
    if not all(bars):
        return
    legs = [
        one(
            p
            for p in pens
            if axis(p) == 1
            and dist((p["bbox"][0], p["bbox"][k]), center(bar["bbox"])) < eps
        )
        for k, bar in zip((3, 1), bars)
    ]
    if not all(legs):
        return
    upper, lower = legs
    tap = tuple(lower["bbox"][2:])
    main = one(e for e in lines if point_on(tap, e["a"], e["b"], eps))
    if not main:
        return
    tip = upper["bbox"][:2]
    arcs = [
        p
        for p in pens
        if p["commands"].count("C") >= 2 and abs(center(p["bbox"])[0] - x) < eps
    ]
    bottom = one(
        p for p in arcs if abs(p["bbox"][3] - tip[1]) < eps and on_shell(p, tip, eps)
    )
    if not bottom:
        return
    top = one(
        p
        for p in arcs
        if p["bbox"][3] < bottom["bbox"][1]
        and abs(dimensions(p["bbox"])[0] - (tip[1] - p["bbox"][1])) < eps
        and dimensions(p["bbox"])[0] > dimensions(bottom["bbox"])[0]
    )
    if not top:
        return
    instrument = dial(bottom, top, words, ("PIT", "PT", "PI"))
    if not instrument:
        return
    fitting = component("fitting", bars + [ring])
    fitting.update(
        source="程序",
        contacts=[
            dict(path=p["id"], point=p["bbox"][2:], end=p["bbox"][:2])
            for p in (lower, upper)
        ],
        measurement=dict(
            instrument=instrument["id"],
            main=main["id"],
            at=list(tap),
            legs=[lower["id"], upper["id"]],
            directed=False,
        ),
    )
    return instrument, fitting


def dial(bottom, top, words, kinds):
    box = union([top["bbox"], bottom["bbox"]])
    labels = [
        t
        for t in words
        if box[0] < center(t["bbox"])[0] < box[2]
        and box[1] < center(t["bbox"])[1] < box[3]
    ]
    typ = one(t for t in labels if t["text"] in kinds)
    tag = one(t for t in labels if re.fullmatch(r"\d+[A-Z]?", t["text"]))
    if not typ or not tag or typ["bbox"][3] >= tag["bbox"][1]:
        return
    instrument = component("instrument", [bottom, top], typ)
    instrument.update(
        source="程序", tag=typ["text"] + "-" + tag["text"], words=[typ["id"], tag["id"]]
    )
    return instrument


def tank_labels(tanks, words, pens, eps):
    """用罐外成对的名称和位号核对罐体。罐内液位表独立登记，不推断取样管方向。"""
    for tank in tanks:
        x, y, r, b = tank["bbox"]
        if not tank["tag"]:
            tag = one(
                t
                for t in words
                if re.fullmatch(r"T-\d+[A-Z]?", t["text"])
                and r < t["bbox"][0] < r + 0.2 * (r - x)
                and y < t["bbox"][1] < b
            )
            if tag:
                tx, ty = center(tag["bbox"])
                h = dimensions(tag["bbox"])[1]
                name = one(
                    t
                    for t in words
                    if t["text"] == "TANK"
                    and abs(center(t["bbox"])[0] - tx) < 2 * h
                    and 0 < ty - center(t["bbox"])[1] < 3 * h
                )
                if (
                    name
                    and sum(
                        1
                        for a in tanks
                        if a["bbox"][1] < ty < a["bbox"][3]
                        and 0 < tx - a["bbox"][2] < 0.3 * dimensions(a["bbox"])[0]
                    )
                    == 1
                ):
                    tank.update(
                        tag=tag["text"], words=tank["words"] + [tag["id"], name["id"]]
                    )
        arcs = [
            p
            for p in pens
            if p["commands"].count("C") >= 2
            and x < p["bbox"][0] < p["bbox"][2] < r
            and y < p["bbox"][1] < p["bbox"][3] < b
        ]
        for top in arcs:
            cx, cy = center(top["bbox"])
            width = dimensions(top["bbox"])[0]
            bottom = one(
                p
                for p in arcs
                if abs(center(p["bbox"])[0] - cx) < eps
                and p["bbox"][1] > top["bbox"][3]
                and abs(p["bbox"][3] - top["bbox"][1] - width) < eps
                and 0.5 * width < dimensions(p["bbox"])[0] < width
            )
            if bottom and (obj := dial(bottom, top, words, ("LT", "LIT"))):
                yield obj


def annotate(s, g):
    traced = s.recognition.get("network", {})
    if traced.get("unlayered") and g["links"]:
        from pressure_taps import annotate as pressure

        return pressure(s, g["objects"], traced), []
    active = {k for e in g["links"] for k in e["paths"]}
    lines = [
        e
        for e in s.recognition.get("network", {}).get("lines", [])
        if e["id"] in active
        and (s.paths[number(e["id"])].get("layer") or "").upper().endswith("DIAG-SYMB")
    ]
    if not lines:
        return g["objects"], []
    eps = max(s.box) * 0.48 / 2400
    used = occupied(g)
    pens = [
        p
        for k, p in s.paths.items()
        if k not in used and not p["dash"] and p["fill"] == "none"
    ]
    words = free_text(s, g)
    objects = [dict(o) for o in g["objects"]]
    tanks = [o for o in objects if o["kind"] == "tank"]
    levels = list(tank_labels(tanks, words, pens, eps))
    results = []
    for ring in pens:
        if ring["commands"].count("C") != 4 or not round_frame(ring, eps):
            continue
        pair = branch(ring, pens, words, lines, eps)
        if pair:
            results.append(pair)
    # 对同一笔或同一位号文字提出了多种解释时不自动归属。
    keys = [
        set(a["paths"] + a["words"] + b["paths"] + b["measurement"]["legs"])
        for a, b in results
    ]
    return objects, levels + [
        o
        for i, pair in enumerate(results)
        if all(i == j or keys[i].isdisjoint(k) for j, k in enumerate(keys))
        for o in pair
    ]
