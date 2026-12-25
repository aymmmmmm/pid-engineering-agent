"""位号补认：用文字层的位号找出看图识别漏掉的对象，再让模型在给定位置上回答。

1. 程序从文字层取出形似位号的词（同时含字母和至少两位数字，不含小写字母）。
2. 附近 8 倍字高内没有任何已认对象带这个位号的，记为“无主位号”。
3. 每个无主位号裁一张小图，把这个词用粉色框标出，已认对象用灰色框标出，
   问模型它是不是某个对象的位号；是的话给出类别和外框。
4. 模型给的新对象与已有对象不重叠时加入清单。

用法：python tag_recover.py <单页 PDF> <raw-paths.json> <看图识别的 graph.json> <输出 graph.json>
"""

import io
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vision_direct import RULES, call, image_part, key, overlap  # noqa: E402

NEAR = 8  # 位号与对象算“在附近”的距离，单位为字高
HALF = 110  # 裁剪图的半边长，单位为点
MAX_ASK = 200
TAG = re.compile(r"(?=.*[A-Z])(?=(?:.*\d){2})[A-Z0-9][A-Z0-9./+-]{2,19}")


def gap(box, point):
    dx = max(box[0] - point[0], point[0] - box[2], 0)
    dy = max(box[1] - point[1], point[1] - box[3], 0)
    return (dx * dx + dy * dy) ** 0.5


def orphans(raw, objects):
    words = [t for t in raw["texts"] if t["source"] == "PDF text"]
    heights = sorted(t["bbox"][3] - t["bbox"][1] for t in words)
    h = heights[len(heights) // 2]
    labelled = [(key(o.get("tag") or ""), o["bbox"]) for o in objects if key(o.get("tag") or "")]
    found = []
    for t in words:
        text = t["text"].strip()
        if not TAG.fullmatch(text):
            continue
        k = key(text)
        centre = ((t["bbox"][0] + t["bbox"][2]) / 2, (t["bbox"][1] + t["bbox"][3]) / 2)
        if any((k in label or label in k) and gap(box, centre) <= NEAR * h for label, box in labelled):
            continue
        found.append(dict(text=text, bbox=t["bbox"], centre=centre))
    return found[:MAX_ASK], h


def ask(page, item, objects):
    cx, cy = item["centre"]
    rect = pymupdf.Rect(cx - HALF, cy - HALF, cx + HALF, cy + HALF) & page.rect
    zoom = 1100 / max(rect.width, rect.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=rect)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    draw = ImageDraw.Draw(image)
    to = lambda x, y: ((x - rect.x0) * zoom, (y - rect.y0) * zoom)  # noqa: E731
    for o in objects:
        b = o["bbox"]
        if b[2] > rect.x0 and b[0] < rect.x1 and b[3] > rect.y0 and b[1] < rect.y1:
            draw.rectangle([*to(b[0], b[1]), *to(b[2], b[3])], outline=(150, 150, 150), width=3)
    b = item["bbox"]
    x0, y0 = to(b[0], b[1])
    x1, y1 = to(b[2], b[3])
    draw.rectangle([x0 - 5, y0 - 5, x1 + 5, y1 + 5], outline=(255, 0, 200), width=4)
    out = io.BytesIO()
    image.save(out, format="PNG")
    prompt = (
        f"这是一张 P&ID 的局部，图片宽 {pix.width} 像素、高 {pix.height} 像素。粉色框标出了文字“{item['text']}”。"
        "灰色框是已经识别出的对象。\n"
        "请判断粉色框里的文字是不是图上某个还没有被灰色框框住的对象的位号。\n"
        f"{RULES}\n"
        "如果这段文字是管线号、管径、尺寸、图号、备注编号、标题栏内容，或者它所属的对象已经有灰色框，回答 none。\n"
        '只返回 JSON：{"kind":"equipment|instrument|opc|none","class":"pump|tank|valve|filter|...","label":"完整位号","box":[x0,y0,x1,y1]}，'
        "box 是这个对象图形在图片中的像素外框，不含文字。"
    )
    text = call([dict(type="text", text=prompt), image_part(out.getvalue())], 300)
    try:
        reply = json.loads(text[text.index("{") : text.rindex("}") + 1])
    except ValueError:
        return None
    box = reply.get("box")
    if reply.get("kind") not in ("equipment", "instrument", "opc") or not isinstance(box, list) or len(box) != 4:
        return None
    bbox = [rect.x0 + box[0] / zoom, rect.y0 + box[1] / zoom, rect.x0 + box[2] / zoom, rect.y0 + box[3] / zoom]
    if bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
        return None
    kinds = dict(equipment="equipment", instrument="instrument", opc="terminal")
    label = str(reply.get("label") or item["text"]).strip()
    return dict(kind=kinds[reply["kind"]], cls=str(reply.get("class", "")), tag=label, name=label, bbox=[round(v, 1) for v in bbox], source="tag-recover", asked=item["text"])


def main():
    pdf, raw_file, object_file, out = sys.argv[1:5]
    raw = json.loads(Path(raw_file).read_text(encoding="utf-8"))
    graph = json.loads(Path(object_file).read_text(encoding="utf-8"))
    objects = graph["objects"]
    items, _ = orphans(raw, objects)
    page = pymupdf.open(pdf)[0]
    with ThreadPoolExecutor(10) as pool:
        replies = list(pool.map(lambda item: ask(page, item, objects), items))
    added = []
    for new in replies:
        if not new:
            continue
        cx, cy = (new["bbox"][0] + new["bbox"][2]) / 2, (new["bbox"][1] + new["bbox"][3]) / 2
        clash = any(
            overlap(o["bbox"], new["bbox"]) > 0.3 or (o["kind"] == new["kind"] and o["bbox"][0] <= cx <= o["bbox"][2] and o["bbox"][1] <= cy <= o["bbox"][3])
            for o in objects + added
        )
        if not clash:
            new["id"] = f"T{len(added) + 1}"
            added.append(new)
    graph["objects"] = objects + added
    graph["links"] = []
    graph["meta"] = dict(graph.get("meta", {}), orphan_tags=len(items), recovered=len(added))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(graph, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(dict(orphan_tags=len(items), answered=sum(bool(r) for r in replies), recovered=len(added), added=[(a["kind"], a["tag"]) for a in added][:30]), ensure_ascii=False))


if __name__ == "__main__":
    main()
