"""端头延伸：管线的一端悬空时，沿它原来的方向往前找到下一条线或下一个对象，有依据才接上。

管线常在这些地方画断：设备接口处的软管和软接头（用曲线画）、无位号的小阀门、线上写管线号留出的空档。
固定距离的接缺口规则换一张图就不够用，这里改为看依据：
- 悬空端：线网里只连着一条线段的端点。
- 目标：从悬空端沿原方向前进，最先碰到的另一条线，或最先进入的对象外框。
- 依据一（笔墨相连）：渲染图上，悬空端和目标之间有连续的黑色像素相连，例如软管、阀门符号、箭头。
- 依据二（文字占位）：悬空端和目标之间的空档，六成以上被文字层的文字占住，例如线上写的管线号。
两条依据都不满足的不接。虚线在渲染时已经涂白，所以信号线不会被当成笔墨。
"""

from collections import Counter

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

REACH = 12.0  # 最远找多远，单位为字高
BAND = 0.8  # 判断笔墨相连时，射线两侧各看多宽，单位为字高
TEXT_SHARE = 0.6


def extend(edges, h, black, zoom, objects, texts):
    """返回要补上的线段列表 [(悬空端, 目标点)]。edges 为 [(a, b)]，坐标是页面显示坐标。"""
    height, width = black.shape
    degree = Counter(p for e in edges for p in e)
    # 线网和对象各画成一张掩膜，沿射线逐像素查
    canvas = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(canvas)
    for a, b in edges:
        draw.line([a[0] * zoom, a[1] * zoom, b[0] * zoom, b[1] * zoom], fill=1, width=3)
    lines = np.asarray(canvas) > 0
    canvas = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(canvas)
    for o in objects:
        if o["kind"] != "instrument":
            draw.rectangle([v * zoom for v in o["bbox"]], fill=1)
    boxes = np.asarray(canvas) > 0
    words = [t["bbox"] for t in texts if t.get("text", "").strip()]
    step_limit = int(REACH * h * zoom)
    skip = int(0.4 * h * zoom)
    band = max(3, int(BAND * h * zoom))
    added = []
    for a, b in edges:
        for end, other in ((a, b), (b, a)):
            if degree[end] != 1:
                continue
            dx, dy = end[0] - other[0], end[1] - other[1]
            if abs(dx) > 1e-6 and abs(dy) > 1e-6 or (dx == 0 and dy == 0):
                continue  # 只处理横平竖直的线
            ux, uy = (1 if dx > 0 else -1 if dx < 0 else 0), (1 if dy > 0 else -1 if dy < 0 else 0)
            x0, y0 = int(round(end[0] * zoom)), int(round(end[1] * zoom))
            if not (0 <= x0 < width and 0 <= y0 < height) or boxes[y0, x0]:
                continue  # 端头已经在对象里
            hit = None
            for n in range(1, step_limit):
                x, y = x0 + ux * n, y0 + uy * n
                if not (0 <= x < width and 0 <= y < height):
                    break
                if boxes[y, x] or (n > skip and lines[max(0, y - 1) : y + 2, max(0, x - 1) : x + 2].any()):
                    hit = n
                    break
            if hit is None or hit <= 2:
                continue
            x1, y1 = x0 + ux * hit, y0 + uy * hit
            # 依据一：射线两侧一条带子里，悬空端和目标之间有连续笔墨
            left, right = sorted((x0, x1))
            top, bottom = sorted((y0, y1))
            pad_x, pad_y = (3, band) if ux else (band, 3)
            L, T = max(0, left - pad_x), max(0, top - pad_y)
            window = black[T : bottom + pad_y + 1, L : right + pad_x + 1]
            labels, _ = ndimage.label(window, structure=np.ones((3, 3), bool))

            def near(px, py, r=3):
                part = labels[max(0, py - T - r) : py - T + r + 1, max(0, px - L - r) : px - L + r + 1]
                return set(part[part > 0].tolist())

            inked = bool(near(x0, y0) & near(x1, y1, max(3, int(0.3 * h * zoom))))
            # 依据二：空档被文字占住
            lo, hi = (left, right) if ux else (top, bottom)
            covered = np.zeros(max(1, hi - lo), bool)
            for w in words:
                wx0, wy0, wx1, wy1 = (v * zoom for v in w)
                if ux and wy0 - 0.3 * h * zoom <= y0 <= wy1 + 0.3 * h * zoom:
                    covered[max(0, int(wx0) - lo) : max(0, int(wx1) - lo)] = True
                if uy and wx0 - 0.3 * h * zoom <= x0 <= wx1 + 0.3 * h * zoom:
                    covered[max(0, int(wy0) - lo) : max(0, int(wy1) - lo)] = True
            worded = covered.mean() >= TEXT_SHARE
            if inked or worded:
                # 多走半个字高，让补上的线段确实伸进对象外框或越过目标线
                reach = hit + (int(0.5 * h * zoom) if boxes[y1, x1] else 1)
                added.append((end, (round((x0 + ux * reach) / zoom, 2), round((y0 + uy * reach) / zoom, 2))))
    return added
