"""按调研推荐的做法求连接：程序从笔画里枚举候选连接，模型对每条候选只看一张裁剪图做一次判断。

1. 程序不再按线宽和颜色挑管线，把全部实线直笔都放进线网（沿用 tag_objects 的端点合并、三通分段、
   穿过沿线小图形），在对象外框处截断。
2. 从每个对象出发沿线网走，不经过别的对象就能到达的对象，记为一条候选连接，并保留走过的路径。
   外框几乎贴在一起的两个对象也记为候选。
3. 每条候选裁一张图：路径描成红色，两端对象框出并标 A、B，问模型红线是不是直接连接 A 和 B 的工艺管线。

用法：python link_candidates.py <单页 PDF> <raw-paths.json> <对象文件> <输出目录> [--no-model]
输出 graph.json（模型接受的连接）和 graph-candidates.json（全部候选，用来看候选覆盖了多少真值）。
"""

import heapq
import io
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from math import dist
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import tag_objects  # noqa: E402
from link_by_strokes import area, clip, inside, load_objects  # noqa: E402
from tag_objects import analyse, length, straight  # noqa: E402
from vision_direct import call, image_part  # noqa: E402

SLACK = 1.0  # 对象外框放宽量，单位为字高
NEAR = 1.5  # 两个外框相距不超过这么多字高，也记为候选
MAX_CANDIDATES = 600


def all_solid_styles(page):
    """把全部实线画法都当作可能的管线，线宽取直线总长最大的那一种。"""
    run = Counter()
    for a in page.atoms:
        if not a["dash"] and a["width"]:
            vs = straight(a)
            if vs:
                run[a["style"]] += length(vs)
    width = run.most_common(1)[0][0][0] if run else 0
    return width, set(run)


def thick_fills_to_strokes(raw):
    """有的图纸把粗管线画成细长的实心矩形而不是一笔线条，程序的线段提取看不到它们。
    这里把横平竖直、短边不超过 0.6 倍字高、长边至少是短边 4 倍的实心矩形换成它的中心线。"""
    heights = sorted(t["bbox"][3] - t["bbox"][1] for t in raw["texts"] if t["source"] == "PDF text")
    if not heights:
        return 0
    h, changed = heights[len(heights) // 2], 0
    for p in raw["paths"]:
        if p["kind"] != "path" or not p["commands"] or p.get("hidden") or p["fill"] == "none":
            continue
        # 一条粗线常被拆成两个实心三角形，所以按整条路径看：所有顶点都在外框四角上，且外框细长。
        parts = list(tag_objects.atoms(p))
        if not parts or any(not a["painted"] or a["curve"] for a in parts):
            continue
        x0, y0 = min(a["bbox"][0] for a in parts), min(a["bbox"][1] for a in parts)
        x1, y1 = max(a["bbox"][2] for a in parts), max(a["bbox"][3] for a in parts)
        w, d = x1 - x0, y1 - y0
        points = [q for a in parts for q in a["points"]]
        corners = all((abs(x - x0) < 0.05 or abs(x - x1) < 0.05) and (abs(y - y0) < 0.05 or abs(y - y1) < 0.05) for x, y in points)
        if not corners or min(w, d) > 0.6 * h or max(w, d) < 4 * min(w, d) or max(w, d) < h:
            continue
        line = (x0, (y0 + y1) / 2, x1, (y0 + y1) / 2) if w >= d else ((x0 + x1) / 2, y0, (x0 + x1) / 2, y1)
        p["commands"] = "M {:.3f} {:.3f} L {:.3f} {:.3f}".format(*line)
        p["stroke"], p["fill"], p["strokeWidth"], p["dash"] = p["fill"], "none", round(min(w, d), 2), []
        changed += 1
    return changed


def gap(a, b):
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return (dx * dx + dy * dy) ** 0.5


def centre(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def enumerate_candidates(raw, objects, given=None):
    """given 为 (线段列表, 字高) 时直接用外部提供的线网，否则用程序从笔画里提取的线段。"""
    if given:
        edges, h = given
        converted = 0
    else:
        tag_objects.Page.pipe_styles = all_solid_styles
        converted = thick_fills_to_strokes(raw)
        found = analyse(raw)
        h = found.page.h
        edges = [(tuple(e["a"]), tuple(e["b"])) for e in found.edges]
        for o in found.objects:
            if o["kind"] not in ("instrument", "terminal") and len(o.get("ports", [])) == 2:
                edges.append(tuple(tuple(p["point"]) for p in o["ports"]))
    tol = SLACK * h
    piping = {o["id"]: o for o in objects if o["kind"] != "instrument"}
    boxes = {i: [o["bbox"][0] - tol, o["bbox"][1] - tol, o["bbox"][2] + tol, o["bbox"][3] + tol] for i, o in piping.items()}
    holders = {i for i in boxes if any(j != i and inside(boxes[i], centre(b)) and area(b) < area(boxes[i]) for j, b in boxes.items())}
    solid = {i: b for i, b in boxes.items() if i not in holders}

    where, adjacent, port, degree = {}, defaultdict(list), {}, Counter()
    best = {}  # 对象对 -> (路径长度, 路径上的点)

    def offer(a, b, cost, path):
        pair = frozenset((a, b))
        if a != b and (pair not in best or cost < best[pair][0]):
            best[pair] = (cost, path)

    for a, b in edges:
        degree[a] += 1
        degree[b] += 1
        spans = sorted((*t, i) for i, box in solid.items() if (t := clip(a, b, box)))
        cursor, last, pieces = 0.0, None, []
        for t0, t1, i in spans:
            if t0 > cursor + 1e-9:
                pieces.append((cursor, last, t0, i))
            elif last and last != i:
                offer(last, i, 0, [centre(solid[last]), centre(solid[i])])
            if t1 > cursor:
                cursor, last = t1, i
        if cursor < 1 - 1e-9:
            pieces.append((cursor, last, 1.0, None))
        for t0, first, t1, second in pieces:
            ends = []
            for t, who in ((t0, first), (t1, second)):
                node = a if t == 0 else b if t == 1 else ("cut", a, b, round(t, 6))
                where[node] = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
                if who:
                    port[node] = who
                ends.append(node)
            p, q = ends
            d = dist(where[p], where[q])
            adjacent[p].append((q, d))
            adjacent[q].append((p, d))
    # 管线末端停在容器框内的，算接到这个容器。
    for p, n in degree.items():
        if n == 1 and p in where and p not in port:
            hit = [i for i in holders if inside(boxes[i], p)]
            if hit:
                port[p] = min(hit, key=lambda i: area(boxes[i]))

    starts = defaultdict(list)
    for node, who in port.items():
        starts[who].append(node)
    for who, nodes in starts.items():
        seen, heap, count = {}, [(0.0, n, repr(node), node, None) for n, node in enumerate(nodes)], len(nodes)
        heapq.heapify(heap)
        while heap:
            cost, _, _, node, before = heapq.heappop(heap)
            if node in seen:
                continue
            seen[node] = before
            other = port.get(node)
            if other and before is not None:
                if other != who:
                    path, cur = [], node
                    while cur is not None:
                        path.append(where[cur])
                        cur = seen[cur]
                    offer(who, other, cost, path)
                continue  # 到了别的对象或回到自己，都不再往前走
            for nxt, d in adjacent[node]:
                if nxt not in seen:
                    count += 1
                    heapq.heappush(heap, (cost + d, count, repr(nxt), nxt, node))
    # 外框几乎贴在一起的对象之间可能只隔一小段被丢掉的短线。
    ids = sorted(solid)
    for n, i in enumerate(ids):
        for j in ids[n + 1 :]:
            if frozenset((i, j)) not in best and gap(piping[i]["bbox"], piping[j]["bbox"]) <= NEAR * h:
                offer(i, j, 0, [centre(solid[i]), centre(solid[j])])
    ranked = sorted(best.items(), key=lambda item: item[1][0])[:MAX_CANDIDATES]
    return [dict(a=sorted(pair)[0], b=sorted(pair)[1], length=round(cost, 1), path=path) for pair, (cost, path) in ranked], piping, h, len(edges), converted


def judge(page, candidate, piping, folder, number):
    a, b = piping[candidate["a"]], piping[candidate["b"]]
    xs = [p[0] for p in candidate["path"]] + [a["bbox"][0], a["bbox"][2], b["bbox"][0], b["bbox"][2]]
    ys = [p[1] for p in candidate["path"]] + [a["bbox"][1], a["bbox"][3], b["bbox"][1], b["bbox"][3]]
    margin = 45
    box = [min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin]
    for k in (0, 1):  # 裁剪图太窄时模型看不出上下文
        short = 260 - (box[k + 2] - box[k])
        if short > 0:
            box[k] -= short / 2
            box[k + 2] += short / 2
    rect = pymupdf.Rect(*box) & page.rect
    zoom = min(4, 1400 / max(rect.width, rect.height))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=rect)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("RGBA")
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    to = lambda p: ((p[0] - rect.x0) * zoom, (p[1] - rect.y0) * zoom)  # noqa: E731
    traced = candidate["length"] > 0  # 长度为 0 的候选是两个外框贴在一起，没有可描的线路
    if traced:
        draw.line([to(p) for p in candidate["path"]], fill=(255, 0, 0, 110), width=9, joint="curve")
    for o, name, colour in ((a, "A", (0, 90, 255, 255)), (b, "B", (0, 150, 0, 255))):
        x0, y0 = to(o["bbox"][:2])
        x1, y1 = to(o["bbox"][2:])
        draw.rectangle([x0 - 4, y0 - 4, x1 + 4, y1 + 4], outline=colour, width=4)
        draw.text((x0 - 4, max(0, y0 - 30)), name, fill=colour, font_size=26)
    image = Image.alpha_composite(image, layer).convert("RGB")
    out = io.BytesIO()
    image.save(out, format="PNG")
    if number < 40:  # 留一部分裁剪图供人查看
        (folder / f"crop-{number:03d}-{candidate['a']}-{candidate['b']}.png").write_bytes(out.getvalue())
    who = (
        "这是一张工艺管道及仪表流程图（P&ID）的局部。蓝框 A 和绿框 B 是两个已识别的对象："
        f"A 是 {a.get('cls') or a['kind']}“{a.get('tag') or ''}”，B 是 {b.get('cls') or b['kind']}“{b.get('tag') or ''}”。"
        "A 和 B 本身可以是设备、带位号的阀门或接续符。\n"
    )
    if traced:
        ask = (
            "半透明红色带描出了程序在两个框之间找到的一段线路（框内的部分没有描）。\n"
            "请判断：沿着红色带，是不是有一条工艺管线（输送介质的实线管道）把 A 和 B 直接连起来。\n"
            "判为 no 的情况：红色带下面是虚线信号线、电气线、仪表引出线、图框或分区线、表格线、设备或仪表自身的轮廓；"
            "红色带下面有一段没有线；或者在 A 和 B 之间的红色带上还隔着第三台设备或第三个带位号的阀门。\n"
        )
    else:
        ask = (
            "A 和 B 挨得很近，程序没有描出线路。\n"
            "请判断：A 和 B 之间是不是有一条工艺管线（输送介质的实线管道）把两者直接连起来，中间不隔着第三台设备或第三个带位号的阀门。\n"
            "只是位置相邻、一个画在另一个里面、或者只由虚线信号线和机械传动轴相连的，判为 no。\n"
        )
    prompt = who + ask + '途中经过没有位号的小阀门、异径管、三通不影响，仍判 yes。\n只返回 JSON：{"answer":"yes|no","reason":"一句话"}'
    text = call([dict(type="text", text=prompt), image_part(out.getvalue())], 200)
    try:
        reply = json.loads(text[text.index("{") : text.rindex("}") + 1])
    except ValueError:
        reply = dict(answer="no", reason="回答无法解析：" + text[:60])
    return dict(candidate, answer=reply.get("answer"), reason=reply.get("reason", ""))


def main():
    pdf, raw_file, object_file, out = sys.argv[1:5]
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    raw = json.loads(Path(raw_file).read_text(encoding="utf-8"))
    objects = load_objects(object_file)
    candidates, piping, h, segments, converted = enumerate_candidates(raw, objects)
    source = dict(sha256=raw["sha256"], width=raw["width"], height=raw["height"], recogniser="objects+candidate-links")

    def save(name, links, meta):
        graph = dict(source=source, objects=objects, links=[dict(src=c["a"], dst=c["b"], flow=False) for c in links], meta=meta)
        (folder / name).write_text(json.dumps(graph, ensure_ascii=False, indent=1), encoding="utf-8")

    meta = dict(segments=segments, thick_fills=converted, text_height=round(h, 2), candidates=len(candidates))
    save("graph-candidates.json", candidates, meta)
    if "--no-model" in sys.argv:
        print(json.dumps(meta, ensure_ascii=False))
        return
    page = pymupdf.open(pdf)[0]
    with ThreadPoolExecutor(10) as pool:
        judged = list(pool.map(lambda item: judge(page, item[1], piping, folder, item[0]), enumerate(candidates)))
    (folder / "judgements.json").write_text(
        json.dumps([{k: v for k, v in j.items() if k != "path"} for j in judged], ensure_ascii=False, indent=1), encoding="utf-8"
    )
    accepted = [j for j in judged if j["answer"] == "yes"]
    save("graph.json", accepted, dict(meta, accepted=len(accepted), requests=len(candidates)))
    print(json.dumps(dict(meta, accepted=len(accepted)), ensure_ascii=False))


if __name__ == "__main__":
    main()
