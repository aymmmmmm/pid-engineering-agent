"""原笔层只描述几何性质，不预先把线分成设备或管道。"""

from bisect import bisect_left, bisect_right
from math import dist
from runtime import center, dimensions
from sheet import points


class Primitives:
    def __init__(self, sheet):
        self.scale = max(sheet.box) / 2400
        self.eps = 0.48 * self.scale
        self.coords = {}
        self.by_shape = {}
        self.paths = []
        for p in sheet.paths.values():
            pts = points(p)
            if not pts:
                continue
            self.coords[p["id"]] = pts
            shape = self.classify(p, pts)
            self.by_shape.setdefault(shape, []).append(p["id"])
            if max(dimensions(p["bbox"])) > 7 * self.scale:
                self.paths.append(p)
        self.ordered = sorted(
            (center(p["bbox"])[0], i) for i, p in enumerate(self.paths)
        )
        self.xs = [x for x, _ in self.ordered]

    def classify(self, p, pts):
        d = p["commands"]
        closed = "Z" in d or (len(pts) > 2 and dist(pts[0], pts[-1]) < self.eps)
        if d.count("M") > 1:
            return "compound"
        if "C" in d:
            return "closedCurve" if closed else "curve"
        if closed:
            return "polygon"
        if len(pts) == 2:
            return "line"
        return "polyline" if len(pts) > 2 else "point"

    def nearby_paths(self, box, pad):
        x, y = center(box)
        size = max(dimensions(box)) * (0.5 + pad)
        lo = bisect_left(self.xs, x - size)
        hi = bisect_right(self.xs, x + size)
        for i in sorted(i for _, i in self.ordered[lo:hi]):
            p = self.paths[i]
            if (
                abs(center(p["bbox"])[1] - y) < size
                and max(dimensions(p["bbox"])) <= 2 * size
            ):
                yield p
