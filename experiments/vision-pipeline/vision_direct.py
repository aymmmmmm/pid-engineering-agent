"""让多模态模型直接看图识别 P&ID：先看整页总结工艺背景，再分块识别对象，最后判断工艺管线连接。

不使用识别程序的任何输出。结果写成 score_public.py 能读的 graph.json（坐标为页面显示坐标，单位点）。
用法：python vision_direct.py <单页 PDF> <输出目录>
"""

import base64
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf

URL = os.environ["PID_MODEL_URL"]  # OpenAI 兼容的多模态模型地址，不写进仓库
MODEL = os.environ.get("PID_MODEL_NAME", "dsv41")
WORKERS = 8
# 模型会把每张图压到约 1000 个图片 token，所以对象识别用小图块；连接判断需要看到两端，用大图块。
OBJECT_GRID = (6, 4, 0.30)  # 列数、行数、相邻图块的重叠比例
LINK_GRID = (3, 2, 0.35)

RULES = """对象分三类：
- equipment：泵、罐、池、井、塔、反应器、过滤器、风机、压缩机、换热器、混合器等设备本体，以及旁边写有位号（字母加数字的编号，如 V-101）的阀门。没有位号的小阀门、异径管、法兰不要列。控制盘、电气柜、变频器不要列。
- instrument：仪表圈或方框套圆，里面写功能字母和回路号（如 PI 101、FIT-0608）。每个圈一项。
- opc：页间或界区接续符，箭头形或五边形的框，写着来自或去往哪里。
图框、标题栏、图例、说明文字、备注不要列。"""


def call(content, max_tokens=4000):
    """发一次请求，返回文本。关闭思考：实测开启思考时输出全部耗在思考上，正文为空。"""
    body = dict(
        model=MODEL,
        temperature=0,
        max_tokens=max_tokens,
        thinking=dict(type="disabled"),
        chat_template_kwargs=dict(enable_thinking=False, thinking=False),
        messages=[dict(role="user", content=content)],
    )
    req = urllib.request.Request(
        URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for attempt in range(3):
        try:
            reply = json.load(opener.open(req, timeout=600))
            return reply["choices"][0]["message"].get("content") or ""
        except Exception:  # 网络错误重试两次
            if attempt == 2:
                raise
            time.sleep(3)


def image_part(png):
    url = "data:image/png;base64," + base64.b64encode(png).decode()
    return dict(type="image_url", image_url=dict(url=url))


def parse_items(text, key):
    """取出 JSON 里的列表。回答被截断时，逐个取出完整的对象。"""
    try:
        start = text.index("{")
        return json.loads(text[start : text.rindex("}") + 1])[key]
    except (ValueError, KeyError, json.JSONDecodeError):
        items = []
        for piece in re.findall(r"\{[^{}]*\}", text):
            try:
                items.append(json.loads(piece))
            except json.JSONDecodeError:
                pass
        return items


def tiles(page, grid):
    cols, rows, overlap = grid
    width, height = page.rect.width, page.rect.height
    tw = width / (cols - (cols - 1) * overlap)
    th = height / (rows - (rows - 1) * overlap)
    for r in range(rows):
        for c in range(cols):
            x, y = c * tw * (1 - overlap), r * th * (1 - overlap)
            yield pymupdf.Rect(x, y, min(width, x + tw), min(height, y + th))


def render(page, clip, pixels):
    zoom = pixels / max(clip.width, clip.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip)
    return pix.tobytes("png"), pix.width, pix.height, zoom


def background(page):
    png, *_ = render(page, page.rect, 2200)
    words = " ".join(dict.fromkeys(w[4] for w in page.get_text("words")))[:6000]
    prompt = (
        "这是一张工艺管道及仪表流程图（P&ID）的整页图片，后面附有页面上的文字。"
        "请用中文写一段不超过 400 字的工艺背景：这页图画的是什么装置或系统，有哪些主要设备（写出位号或名称），"
        "介质从哪里来、经过哪些设备、去往哪里，位号的命名规律，以及页面上哪些区域是图例、标题栏、备注或控制系统层（不是工艺设备）。"
        "只写图上能看到的内容。\n页面文字：" + words
    )
    return call([dict(type="text", text=prompt), image_part(png)], 1200).strip()


def find_objects(page, clip, context):
    png, w, h, zoom = render(page, clip, 1400)
    prompt = (
        f"工艺背景：{context}\n\n下面是这张 P&ID 的一个局部，图片宽 {w} 像素、高 {h} 像素。"
        f"逐个列出局部图中完整可见的对象，不要遗漏，被图片边缘切断的不要列。\n{RULES}\n"
        '只返回 JSON：{"items":[{"kind":"equipment|instrument|opc","class":"pump|tank|valve|...","label":"图上的位号或名称，没有就写空字符串","box":[x0,y0,x1,y1]}]}，'
        "box 用这张图片的像素坐标，贴合图形外轮廓，不含旁边的文字。"
    )
    found = []
    for item in parse_items(call([dict(type="text", text=prompt), image_part(png)]), "items"):
        box = item.get("box")
        if item.get("kind") not in ("equipment", "instrument", "opc") or not isinstance(box, list) or len(box) != 4:
            continue
        x0, y0, x1, y1 = (float(v) / zoom for v in box)
        if x1 <= x0 or y1 <= y0:
            continue
        bbox = [clip.x0 + x0, clip.y0 + y0, clip.x0 + x1, clip.y0 + y1]
        cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
        # 离图块中心越近越可信，合并重复项时保留这一项
        depth = min(cx - clip.x0, clip.x1 - cx, cy - clip.y0, clip.y1 - cy)
        found.append(
            dict(kind=item["kind"], cls=str(item.get("class", "")), label=str(item.get("label", "")).strip(), bbox=bbox, depth=depth)
        )
    return found


def overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - w * h)


def key(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def merge(found):
    """相邻图块重叠处同一个对象会出现多次：同类且外框重叠，或标签相同且位置接近，只留一项。"""
    kept = []
    for item in sorted(found, key=lambda o: -o["depth"]):
        size = max(item["bbox"][2] - item["bbox"][0], item["bbox"][3] - item["bbox"][1])
        for other in kept:
            if other["kind"] != item["kind"]:
                continue
            near = abs(other["bbox"][0] + other["bbox"][2] - item["bbox"][0] - item["bbox"][2]) / 2 < 1.5 * size and abs(
                other["bbox"][1] + other["bbox"][3] - item["bbox"][1] - item["bbox"][3]
            ) / 2 < 1.5 * size
            if overlap(other["bbox"], item["bbox"]) > 0.3 or (key(item["label"]) and key(item["label"]) == key(other["label"]) and near):
                break
        else:
            kept.append(item)
    for number, item in enumerate(kept, 1):
        item["id"] = f"O{number}"
    return kept


def find_links(page, clip, objects, context):
    png, w, h, zoom = render(page, clip, 2000)
    inside = [
        o
        for o in objects
        if o["kind"] != "instrument"
        and clip.x0 <= (o["bbox"][0] + o["bbox"][2]) / 2 <= clip.x1
        and clip.y0 <= (o["bbox"][1] + o["bbox"][3]) / 2 <= clip.y1
    ]
    if len(inside) < 2:
        return []
    listing = "\n".join(
        f'{o["id"]} {o["cls"]} “{o["label"]}” 中心({round(((o["bbox"][0] + o["bbox"][2]) / 2 - clip.x0) * zoom)},{round(((o["bbox"][1] + o["bbox"][3]) / 2 - clip.y0) * zoom)})'
        for o in inside
    )
    prompt = (
        f"工艺背景：{context}\n\n下面是这张 P&ID 的一个局部，图片宽 {w} 像素、高 {h} 像素。已识别的对象如下（编号、类别、标签、在图片中的中心像素坐标）：\n{listing}\n\n"
        "请沿工艺管线（输送介质的实线管道）判断哪些对象直接相连：从一个对象出发，沿管线不经过清单里其他对象就能到达的，算一对。"
        "中间的无位号小阀门、异径管、三通视为直通。虚线信号线、电气线不算。看不清或不确定的不要写。\n"
        '只返回 JSON：{"links":[{"from":"编号","to":"编号","flow":true或false}]}，能从箭头看出流向时按流向写并令 flow 为 true。'
    )
    ids = {o["id"] for o in inside}
    return [
        link
        for link in parse_items(call([dict(type="text", text=prompt), image_part(png)]), "links")
        if link.get("from") in ids and link.get("to") in ids and link["from"] != link["to"]
    ]


def main():
    pdf, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    page = pymupdf.open(pdf)[0]
    context = background(page)
    (out / "background.txt").write_text(context, encoding="utf-8")
    with ThreadPoolExecutor(WORKERS) as pool:
        object_tiles = list(tiles(page, OBJECT_GRID))
        found = [o for part in pool.map(lambda c: find_objects(page, c, context), object_tiles) for o in part]
        objects = merge(found)
        link_tiles = list(tiles(page, LINK_GRID)) + [page.rect]
        raw_links = [l for part in pool.map(lambda c: find_links(page, c, objects, context), link_tiles) for l in part]
    links, seen = [], set()
    for link in raw_links:
        pair = frozenset((link["from"], link["to"]))
        if pair not in seen:
            seen.add(pair)
            links.append(dict(src=link["from"], dst=link["to"], flow=bool(link.get("flow"))))
    kinds = dict(equipment="equipment", instrument="instrument", opc="terminal")
    graph = dict(
        source=dict(file=pdf.name, sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(), width=page.rect.width, height=page.rect.height, recogniser="vision-direct"),
        objects=[dict(id=o["id"], kind=kinds[o["kind"]], cls=o["cls"], tag=o["label"], name=o["label"], bbox=[round(v, 1) for v in o["bbox"]]) for o in objects],
        links=links,
        meta=dict(model=MODEL, requests=1 + len(object_tiles) + len(link_tiles), seconds=round(time.time() - started), raw_objects=len(found)),
    )
    (out / "graph.json").write_text(json.dumps(graph, ensure_ascii=False, indent=1), encoding="utf-8")
    count = {k: sum(o["kind"] == k for o in objects) for k in kinds}
    print(json.dumps(dict(objects=count, links=len(links), **graph["meta"]), ensure_ascii=False))


if __name__ == "__main__":
    main()
