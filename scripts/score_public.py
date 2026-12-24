"""把 graph.json 与公开真值比较，报告节点和连接的精确率、召回率，以及文字层能读到的标签占比。

真值采用 DiagEx-Repro 的 graph.truth.json：节点带类别、标签和像素外框，连接带起止节点。
真值像素等于页面显示坐标乘渲染比例，比例为 300/72 与 6000 除以页面长边两者中较小的一个。
真值没有管口，连接按无向比较。方向一致率只作补充读数。
真值的连接折线是标注时手画的，与原笔可相差十个点，不能用来核对线的位置。
"""

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

KINDS = {"terminal": "opc", "instrument": "instrument"}
OVERLAP = 0.3


def key(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def render_scale(width, height):
    return min(300 / 72, 6000 / max(width, height))


def load_truth(file, width, height):
    data = json.loads(Path(file).read_text(encoding="utf-8"))
    s = render_scale(width, height)
    nodes = {}
    for n in data["nodes"]:
        if n["kind"] not in ("equipment", "instrument", "opc"):
            continue
        b = n["bbox_global"]
        box = [b["x"] / s, b["y"] / s, (b["x"] + b["w"]) / s, (b["y"] + b["h"]) / s]
        nodes[n["id"]] = dict(id=n["id"], kind=n["kind"], label=n["label"], bbox=box)
    edges = []
    for e in data["edges"]:
        a, b = e["from_node"], e["to_node"]
        if a in nodes and b in nodes and a != b:
            line = [[x / s, y / s] for x, y in e.get("polyline_global") or []]
            edges.append(dict(src=a, dst=b, type=e["line_type"], points=line))
    return nodes, edges


def overlap(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    both = w * h
    return both / (
        (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - both
    )


def center(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def size(t, o):
    return max(
        max(b[2] - b[0], b[3] - b[1]) for b in (t["bbox"], o["bbox"])
    )


def match(truth, objects):
    """同类别一对一匹配。标签相同优先，其次按外框重叠从大到小。"""
    pairs = []
    for t in truth.values():
        for o in objects:
            if KINDS.get(o["kind"], "equipment") != t["kind"]:
                continue
            same = bool(key(t["label"])) and key(t["label"]) in (
                key(o.get("tag")),
                key(o.get("name")),
            )
            share = overlap(t["bbox"], o["bbox"])
            if t["kind"] == "opc" and not same and share < OVERLAP:
                # 真值的接续符外框是标注时手画的，常偏出实际图形。名称是标签中的一个词，
                # 或中心相距不超过较大外框长边的 1.5 倍时也算同一个，按距离取最近的。
                (x, y), (u, v) = center(t["bbox"]), center(o["bbox"])
                away = ((x - u) ** 2 + (y - v) ** 2) ** 0.5
                word = key(o.get("name")) in map(key, t["label"].split())
                if word and away < 6 * size(t, o) or away <= 1.5 * size(t, o):
                    pairs.append((2 - word, away, t["id"], o["id"]))
                continue
            if same or share >= OVERLAP:
                pairs.append((not same, -share, t["id"], o["id"]))
    found, used = {}, set()
    for _, _, t, o in sorted(pairs):
        if t not in found and o not in used:
            found[t] = o
            used.add(o)
    return found


def ratio(hit, total):
    return round(hit / total, 3) if total else None


def contracted(graph, kept):
    """只保留已匹配对象，沿连接跨过未匹配的中间对象，得到无向对象对。"""
    near = defaultdict(set)
    for link in graph["links"]:
        near[link["src"]].add(link["dst"])
        near[link["dst"]].add(link["src"])
    pairs = set()
    for start in kept:
        seen, todo = {start}, [start]
        while todo:
            for other in near[todo.pop()]:
                if other in seen:
                    continue
                seen.add(other)
                if other in kept:
                    pairs.add(frozenset((start, other)))
                else:
                    todo.append(other)
    return pairs


def labels(truth, raw):
    """标签各段都能在文字层原位读到的真值节点占比。只统计带数字的标签，接续符的标签是标注者自拟的，不计。"""
    hit = total = 0
    for t in truth.values():
        if not re.search(r"\d", t["label"]) or t["kind"] == "opc":
            continue
        total += 1
        x, y, u, v = t["bbox"]
        m = max(u - x, v - y)
        words = [
            w["text"]
            for w in raw["texts"]
            if x - m <= (w["bbox"][0] + w["bbox"][2]) / 2 <= u + m
            and y - m <= (w["bbox"][1] + w["bbox"][3]) / 2 <= v + m
        ]
        text = key("".join(words))
        hit += all(key(part) in text for part in re.split(r"[\s-]+", t["label"]))
    return dict(tagged=total, readable=hit, share=ratio(hit, total))


def score(graph, truth, edges, raw=None):
    found = match(truth, graph["objects"])
    back = {o: t for t, o in found.items()}
    result = dict(nodes={}, edges={})
    for kind in ("equipment", "instrument", "opc"):
        want = [t for t in truth.values() if t["kind"] == kind]
        got = [o for o in graph["objects"] if KINDS.get(o["kind"], "equipment") == kind]
        hit = sum(t["id"] in found for t in want)
        result["nodes"][kind] = dict(
            truth=len(want),
            predicted=len(got),
            matched=hit,
            recall=ratio(hit, len(want)),
            precision=ratio(hit, len(got)),
        )
    want = {frozenset((e["src"], e["dst"])) for e in edges}
    got = {
        frozenset(back[o] for o in pair) for pair in contracted(graph, set(back))
    }
    hit = len(want & got)
    result["edges"] = dict(
        truth=len(want),
        predicted=len(got),
        matched=hit,
        recall=ratio(hit, len(want)),
        precision=ratio(hit, len(got)),
        f1=ratio(2 * hit, len(want) + len(got)),
    )
    # 方向只比较两端都已匹配且程序给出流向的直接连接。
    order = {(e["src"], e["dst"]) for e in edges}
    same = turned = 0
    for link in graph["links"]:
        if link.get("flow") and link["src"] in back and link["dst"] in back:
            pair = (back[link["src"]], back[link["dst"]])
            same += pair in order
            turned += pair[::-1] in order and pair not in order
    result["direction"] = dict(
        compared=same + turned, agree=same, share=ratio(same, same + turned)
    )
    if raw:
        result["extraction"] = dict(
            paths=len(raw["paths"]),
            words=len(raw["texts"]),
            labels=labels(truth, raw),
        )
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("graph", type=Path, help="convert.py 输出的 graph.json")
    cli.add_argument("truth", type=Path, help="graph.truth.json")
    cli.add_argument("--raw", type=Path, help="同目录的 raw-paths.json，用于提取层读数")
    args = cli.parse_args()
    graph = json.loads(args.graph.read_text(encoding="utf-8"))
    source = graph["source"]
    truth, edges = load_truth(args.truth, source["width"], source["height"])
    raw = json.loads(args.raw.read_text(encoding="utf-8")) if args.raw else None
    result = score(graph, truth, edges, raw)
    result["source"] = dict(sha256=source["sha256"], scale=source.get("scale"))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
