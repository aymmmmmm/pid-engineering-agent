"""外框贴靠：模型给的小对象外框有几个点的偏差，把它贴到图上实际的小图形上。

做法不依赖图纸用什么方式画线：
1. 渲染整页（虚线已涂白），把文字层的文字涂白，再把横平竖直的长线（管线、设备轮廓）涂白。
2. 剩下的笔墨按连通关系分成一个个小图形：阀门、小泵、箭头、短线头等。
3. 对每个小对象（长边不超过 4 倍字高），找中心离它最近的小图形，把紧挨着的碎片并进来，
   用它们的外框代替模型的框。找不到宽高与模型框相近的图形时，保留模型的框。
4. 两个对象抢同一个小图形时，离得近的那个贴过去，另一个保留模型的框。
大对象（储罐、成套设备框等）的轮廓本身就是长线，不在这里处理。
"""

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from raster_lines import ZOOM, bars, render, text_height

SMALL = 4.0  # 长边不超过这么多倍字高的对象才贴靠
REACH = 1.0  # 小图形的中心离模型框多远以内才算候选，单位为字高
JOIN = 0.3  # 相距这么近的碎片算同一个图形，单位为字高
LOW, HIGH = 0.5, 1.8  # 小图形的宽、高与模型框对应边的比例范围
MAX_BLOB = 6.0  # 比这更大的连通块不是小图形，单位为字高


def blobs(pdf, raw):
    """返回 (小图形外框列表, 字高)。外框为页面显示坐标。"""
    h = text_height(raw)
    black = render(pdf, raw).copy()
    canvas = Image.fromarray(black.astype(np.uint8) * 255)
    draw = ImageDraw.Draw(canvas)
    for t in raw["texts"]:
        if t.get("text", "").strip():
            x0, y0, x1, y1 = (v * ZOOM for v in t["bbox"])
            draw.rectangle([x0 - 1, y0 - 1, x1 + 1, y1 + 1], fill=0)
    for horizontal in (True, False):
        for a, b, thick in bars(black, h, horizontal):
            draw.line([a[0] * ZOOM, a[1] * ZOOM, b[0] * ZOOM, b[1] * ZOOM], fill=0, width=int(thick * ZOOM) + 3)
    ink = np.asarray(canvas) > 0
    # 涂掉穿过图形的管线后图形会断成几片，膨胀一点让它们重新连上
    grown = ndimage.binary_dilation(ink, iterations=max(1, int(JOIN * h * ZOOM / 2)))
    labels, _ = ndimage.label(grown, structure=np.ones((3, 3), bool))
    found = []
    for n, (rows, cols) in enumerate(ndimage.find_objects(labels), 1):
        part = ink[rows, cols] & (labels[rows, cols] == n)
        ys, xs = np.nonzero(part)
        if not len(xs):
            continue
        box = [(cols.start + xs.min()) / ZOOM, (rows.start + ys.min()) / ZOOM, (cols.start + xs.max() + 1) / ZOOM, (rows.start + ys.max() + 1) / ZOOM]
        w, d = box[2] - box[0], box[3] - box[1]
        if max(w, d) > MAX_BLOB * h or max(w, d) < 0.4 * h:
            continue
        found.append(box)
    return found, h


def snap(pdf, raw, objects):
    """就地修改 objects 的 bbox，原来的框存到 bbox_model。返回贴靠的个数。"""
    shapes, h = blobs(pdf, raw)
    wishes = []
    for o in objects:
        if o["kind"] == "instrument":
            continue
        x0, y0, x1, y1 = o["bbox"]
        if max(x1 - x0, y1 - y0) > SMALL * h:
            continue
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        best = None
        for n, b in enumerate(shapes):
            bx, by = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (x0 - REACH * h <= bx <= x1 + REACH * h and y0 - REACH * h <= by <= y1 + REACH * h):
                continue
            # 模型给的框大小基本可信，偏的是位置：图形的宽和高都要与模型框相近，碎片和连成一片的不要
            if not (LOW <= (b[2] - b[0]) / (x1 - x0) <= HIGH and LOW <= (b[3] - b[1]) / (y1 - y0) <= HIGH):
                continue
            far = ((bx - cx) ** 2 + (by - cy) ** 2) ** 0.5
            if best is None or far < best[0]:
                best = (far, n)
        if best:
            wishes.append((best[0], best[1], o))
    taken, moved = set(), 0
    for far, n, o in sorted(wishes, key=lambda w: w[0]):
        if n in taken:
            continue
        taken.add(n)
        o["bbox_model"], o["bbox"] = o["bbox"], [round(v, 2) for v in shapes[n]]
        moved += 1
    return moved
