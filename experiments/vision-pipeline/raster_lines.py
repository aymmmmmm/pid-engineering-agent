"""渲染后提线：把页面渲染成图片，从像素里提出横平竖直的长线段，再枚举候选连接。

这样不管原图用线条、实心三角形还是别的方式画线，渲染后都是黑色像素，提线不依赖画法。
步骤：
1. 渲染整页；PDF 里标明是虚线的笔画先涂白（信号线不算工艺管线）。
2. 横向、竖向各做一次开运算：只保留长度不小于 1.5 倍字高的连续黑色像素，文字和斜线因此被去掉。
3. 每个连通块取中心线作为一条线段；太粗的块是实心区域，不要。
4. 同一条直线上相对的两个端点相距不超过 3 倍字高时接起来（中间是无位号的小阀门等沿线图形，或被虚线涂白的缺口）。
5. 用程序已有的端点合并和三通分段，得到线网，交给 link_candidates 枚举候选连接。

用法：python raster_lines.py <单页 PDF> <raw-paths.json> <对象文件> <输出目录>
只输出 graph-candidates.json（全部候选），不调用模型。
"""

import json
import sys
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageDraw
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from link_by_strokes import load_objects  # noqa: E402
from link_candidates import enumerate_candidates  # noqa: E402
from tag_objects import atoms, network  # noqa: E402

ZOOM = 3
MIN_LENGTH = 1.5  # 线段最短长度，单位为字高
MAX_THICK = 0.8  # 线的最大粗细，单位为字高，更粗的当作实心区域
BRIDGE = 3.0  # 同一直线上两个端点可以接起来的最大间隔，单位为字高


def text_height(raw):
    heights = sorted(t["bbox"][3] - t["bbox"][1] for t in raw["texts"] if t["source"] == "PDF text")
    return heights[len(heights) // 2]


def render(pdf, raw):
    page = pymupdf.open(pdf)[0]
    pix = page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), colorspace=pymupdf.csGRAY)
    image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    draw = ImageDraw.Draw(image)
    for p in raw["paths"]:
        if p["kind"] == "path" and p["commands"] and p["dash"] and not p.get("hidden"):
            for a in atoms(p):
                draw.line([(x * ZOOM, y * ZOOM) for x, y in a["points"]], fill=255, width=int((a["width"] or 0.5) * ZOOM) + 3)
    return np.asarray(image) < 200


def bars(black, h, horizontal):
    """一个方向上的长线段，返回 (起点, 终点, 粗细)，单位为点。"""
    size = max(3, int(MIN_LENGTH * h * ZOOM))
    structure = np.ones((1, size), bool) if horizontal else np.ones((size, 1), bool)
    opened = ndimage.binary_opening(black, structure=structure)
    labels, _ = ndimage.label(opened, structure=np.ones((3, 3), bool))
    found = []
    for rows, cols in ndimage.find_objects(labels):
        along, across = (cols, rows) if horizontal else (rows, cols)
        thick = (across.stop - across.start) / ZOOM
        if thick > MAX_THICK * h:
            continue
        mid = (across.start + across.stop) / 2 / ZOOM
        lo, hi = along.start / ZOOM, along.stop / ZOOM
        found.append(((lo, mid), (hi, mid), thick) if horizontal else ((mid, lo), (mid, hi), thick))
    return found


def bridge(segments, h):
    """同一条直线上相对的端点相距很近时补一段，让管线穿过沿线小图形。"""
    added = []
    for k in (0, 1):  # k=0 处理横线，k=1 处理竖线
        group = sorted((s for s in segments if abs(s[0][1 - k] - s[1][1 - k]) < 1e-6), key=lambda s: (round(s[0][1 - k] / (0.25 * h)), s[0][k]))
        for first, second in zip(group, group[1:]):
            offset = abs(first[0][1 - k] - second[0][1 - k])
            space = second[0][k] - first[1][k]
            if offset <= 0.25 * h and 0 < space <= BRIDGE * h:
                added.append((first[1][:2], second[0][:2], 0))
    return added


def extract(pdf, raw):
    h = text_height(raw)
    black = render(pdf, raw)
    segments = bars(black, h, True) + bars(black, h, False)
    # 占页面八成以上的线是图框
    width, height = raw["width"], raw["height"]
    segments = [s for s in segments if not (abs(s[1][0] - s[0][0]) > 0.8 * width or abs(s[1][1] - s[0][1]) > 0.8 * height)]
    segments += bridge(segments, h)
    thick = sorted(s[2] for s in segments if s[2]) or [1]
    eps = min(0.5 * h, max(1.0, 1.2 * thick[int(0.9 * (len(thick) - 1))]))
    lines = [dict(id=f"r{n}", a=tuple(round(v, 2) for v in s[0]), b=tuple(round(v, 2) for v in s[1]), flow=False) for n, s in enumerate(segments)]
    edges = [(e["a"], e["b"]) for e in network(lines, eps)]
    return edges, h, dict(raster_segments=len(segments), eps=round(eps, 2))


def main():
    pdf, raw_file, object_file, out = sys.argv[1:5]
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    raw = json.loads(Path(raw_file).read_text(encoding="utf-8"))
    objects = load_objects(object_file)
    edges, h, info = extract(pdf, raw)
    candidates, _, _, segments, _ = enumerate_candidates(raw, objects, (edges, h))
    graph = dict(
        source=dict(sha256=raw["sha256"], width=raw["width"], height=raw["height"], recogniser="objects+raster-lines"),
        objects=objects,
        links=[dict(src=c["a"], dst=c["b"], flow=False) for c in candidates],
        meta=dict(info, network_edges=segments, candidates=len(candidates)),
    )
    (folder / "graph-candidates.json").write_text(json.dumps(graph, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "lines.json").write_text(json.dumps(edges), encoding="utf-8")
    print(json.dumps(graph["meta"], ensure_ascii=False))


if __name__ == "__main__":
    main()
