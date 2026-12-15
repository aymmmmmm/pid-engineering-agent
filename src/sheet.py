"""读取现有授权原图与原始 PDF 笔画。识别过程不读参考和评分。"""

import re
from math import dist

from runtime import center, union
from vision import CROSS

PAGES = {"P401": "开发", "P501": "留出"}


def native(name):
    return CROSS / PAGES[name] / "提取/input/对照/custom/raw.json"


def key(n):
    return f"geo-{n:04d}"


def number(s):
    return int(s.split("-")[-1])


def points(p):
    # 贝塞尔曲线保留控制点供展示，接触判断仅使用两端。
    return [
        tuple(map(float, m)) for m in re.findall(r"([-\d.]+) ([-\d.]+)", p["commands"])
    ]


def near_box(pos, b):
    return dist(pos, [min(max(pos[j], b[j]), b[j + 2]) for j in (0, 1)])


def hits(pos, p):
    coords = points(p)
    if "C" in p["commands"]:
        x, y = center(p["bbox"])
        a, b = x - p["bbox"][0], y - p["bbox"][1]
        if a and abs(a - b) < 0.3 and dist(coords[0], coords[-1]) < 0.5:
            return abs(dist(pos, [x, y]) - a) < 0.55
        return min(dist(pos, coords[i]) for i in (0, -1)) < 0.5
    for u, v in zip(coords, coords[1:]):
        d = dist(u, v)
        if d == 0:
            continue
        f = sum((pos[j] - u[j]) * (v[j] - u[j]) for j in (0, 1)) / d**2
        if dist(pos, [u[j] + max(0, min(1, f)) * (v[j] - u[j]) for j in (0, 1)]) < 0.48:
            return True
    return False


class Sheet:
    def body(self, ids):
        return list(union(self.paths[i]["bbox"] for i in ids))

    def unindexed(self):
        return [
            (n, p)
            for n, p in self.paths.items()
            if n not in self.owners and p["fill"] == "none"
        ]
