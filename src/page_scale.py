"""按本页管线线宽归一化比例。只在原比例得不到任何对象时使用，结果换回 PDF 点。"""

import re
from collections import Counter
from copy import deepcopy
from math import dist

from field_geometry import runs
from runtime import axis

NUMBER = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
# 程序的线宽和距离判据按主管线宽约 2 点的图纸写成。
REFERENCE = 2.0
SHARE = 0.1
TRIALS = 4


def factors(raw):
    """候选比例，按线宽从粗到细排列。每个候选把一类正交直笔的线宽换成参考线宽。"""
    lengths = Counter()
    for p in raw["paths"]:
        if p["kind"] != "path" or not p["strokeWidth"] or p["dash"] or p.get("hidden"):
            continue
        for vs in runs(p):
            for a, b in zip(vs, vs[1:]):
                if axis(a, b) is not None:
                    lengths[round(p["strokeWidth"], 2)] += dist(a, b)
    total = sum(lengths.values())
    found = []
    for width in sorted(lengths, reverse=True):
        k = REFERENCE / width
        if lengths[width] >= SHARE * total and not 0.67 < k < 1.34 and k <= 8:
            found.append(k)
    return found[:TRIALS]


def scaled(raw, k):
    def f(v):
        return round(v * k, 4)

    page = deepcopy(raw)
    page["width"], page["height"] = f(raw["width"]), f(raw["height"])
    for p in page["paths"]:
        p["bbox"] = [f(v) for v in p["bbox"]]
        p["commands"] = NUMBER.sub(lambda m: str(f(float(m[0]))), p["commands"])
        for part in p.get("subpaths", []):
            part["start"] = [f(v) for v in part["start"]]
            part["end"] = [f(v) for v in part["end"]]
        if p["strokeWidth"]:
            p["strokeWidth"] = f(p["strokeWidth"])
        p["dash"] = [f(v) for v in p["dash"]]
        if p.get("clip"):
            p["clip"] = [f(v) for v in p["clip"]]
    for t in page["texts"]:
        t["bbox"] = [f(v) for v in t["bbox"]]
    return page


def restore(value, k):
    """把图中的坐标换回原比例。坐标总是成组的小数，标量和整数不动。"""
    if isinstance(value, dict):
        return {key: restore(v, k) for key, v in value.items()}
    if isinstance(value, list):
        if len(value) >= 2 and all(type(v) is float for v in value):
            return [round(v / k, 3) for v in value]
        return [restore(v, k) for v in value]
    return value
