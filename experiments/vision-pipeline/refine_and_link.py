"""模型给对象的大致位置，程序从笔画里取精确外框，再用两种提线合并的线网求连接。

外框校正：把模型给的框四周放宽 0.75 倍字高，取完整落在这个范围里的实线笔画（虚线不算），
它们的并集就是新外框。穿过对象的管线会伸出这个范围，所以不会被算进来。
范围里一笔都没有，或新框与模型的框重叠不到一半时，保留模型的框。仪表不参与连接，但同样校正。

连接：程序从笔画提线和渲染后提线各枚举一次候选，取并集。不调用模型。

用法：python refine_and_link.py <单页 PDF> <raw-paths.json> <对象文件> <输出目录> [--keep-boxes] [--extend] [--snap]
加 --keep-boxes 时不校正外框，用来对照。
加 --extend 时先做端头延伸（见 extend_ends.py）再求连接。
加 --snap 时先把小对象的外框贴到图上的小图形（见 snap_boxes.py）。
"""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from link_by_strokes import load_objects  # noqa: E402
from link_candidates import enumerate_candidates  # noqa: E402
import link_candidates  # noqa: E402
import tag_objects  # noqa: E402
from extend_ends import extend  # noqa: E402
from snap_boxes import snap  # noqa: E402
from raster_lines import ZOOM, extract, render, text_height  # noqa: E402
from tag_objects import analyse, atoms, network  # noqa: E402

MARGIN = 0.75  # 模型框放宽量，单位为字高


def refine(raw, objects):
    h = text_height(raw)
    strokes = [
        a["bbox"]
        for p in raw["paths"]
        if p["kind"] == "path" and p["commands"] and not p["dash"] and not p.get("hidden")
        for a in atoms(p)
    ]
    moved = 0
    for o in objects:
        x0, y0, x1, y1 = o["bbox"]
        m = MARGIN * h
        inside = [b for b in strokes if b[0] >= x0 - m and b[1] >= y0 - m and b[2] <= x1 + m and b[3] <= y1 + m]
        if not inside:
            continue
        box = [min(b[0] for b in inside), min(b[1] for b in inside), max(b[2] for b in inside), max(b[3] for b in inside)]
        if box[2] - box[0] < 0.3 * h or box[3] - box[1] < 0.3 * h:
            continue  # 只圈到一小段线，不可信
        w = min(box[2], x1) - max(box[0], x0)
        d = min(box[3], y1) - max(box[1], y0)
        both = max(w, 0) * max(d, 0)
        if both / ((x1 - x0) * (y1 - y0) + (box[2] - box[0]) * (box[3] - box[1]) - both) < 0.5:
            continue  # 新框和模型的框差别太大（例如大设备的轮廓伸出范围，只圈到内部构件），保留模型的框
        o["bbox_model"], o["bbox"] = o["bbox"], [round(v, 2) for v in box]
        moved += 1
    return moved


def stroke_edges(raw):
    """程序从笔画提出的线网，做法与 link_candidates.enumerate_candidates 不给线网时相同。"""
    tag_objects.Page.pipe_styles = link_candidates.all_solid_styles
    link_candidates.thick_fills_to_strokes(raw)
    found = analyse(raw)
    edges = [(tuple(e["a"]), tuple(e["b"])) for e in found.edges]
    for o in found.objects:
        if o["kind"] not in ("instrument", "terminal") and len(o.get("ports", [])) == 2:
            edges.append(tuple(tuple(p["point"]) for p in o["ports"]))
    return edges, found.page.h


def with_extensions(edges, h, black, objects, raw):
    """补上悬空端的延伸线段，再重新合并端点、在相交处分段。"""
    added = extend(edges, h, black, ZOOM, objects, raw["texts"])
    lines = [dict(id=f"x{n}", a=tuple(a), b=tuple(b), flow=False) for n, (a, b) in enumerate(list(edges) + added)]
    return [(e["a"], e["b"]) for e in network(lines, max(1.0, 0.1 * h))], len(added)


def main():
    pdf, raw_file, object_file, out = sys.argv[1:5]
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    raw = json.loads(Path(raw_file).read_text(encoding="utf-8"))
    objects = load_objects(object_file)
    moved = 0 if "--keep-boxes" in sys.argv else refine(raw, objects)
    snapped = snap(pdf, raw, objects) if "--snap" in sys.argv else 0
    extended = [0, 0]
    if "--extend" in sys.argv:
        black = render(pdf, raw)
        edges, h = stroke_edges(copy.deepcopy(raw))
        edges, extended[0] = with_extensions(edges, h, black, objects, raw)
        by_strokes = enumerate_candidates(raw, objects, (edges, h))[0]
        edges, h, _ = extract(pdf, raw)
        edges, extended[1] = with_extensions(edges, h, black, objects, raw)
        by_raster = enumerate_candidates(raw, objects, (edges, h))[0]
    else:
        by_strokes = enumerate_candidates(copy.deepcopy(raw), objects)[0]
        edges, h, _ = extract(pdf, raw)
        by_raster = enumerate_candidates(raw, objects, (edges, h))[0]
    seen, links = set(), []
    for c in by_strokes + by_raster:
        pair = frozenset((c["a"], c["b"]))
        if pair not in seen:
            seen.add(pair)
            links.append(dict(src=c["a"], dst=c["b"], flow=False))
    graph = dict(
        source=dict(sha256=raw["sha256"], width=raw["width"], height=raw["height"], recogniser="vision-objects+stroke-boxes+merged-lines"),
        objects=objects,
        links=links,
        meta=dict(snapped=snapped, extended=extended, refined=moved, objects=len(objects), by_strokes=len(by_strokes), by_raster=len(by_raster), links=len(links)),
    )
    (folder / "graph.json").write_text(json.dumps(graph, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(graph["meta"], ensure_ascii=False))


if __name__ == "__main__":
    main()
