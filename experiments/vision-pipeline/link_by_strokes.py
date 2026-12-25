"""给定对象外框，用程序从 PDF 笔画里提取的管段网络求工艺管线连接。

管段来自识别程序 tag_objects.analyse：它按线宽和颜色找出管线画法，合并端点，在三通处分段，
并让管线穿过没有位号的沿线小图形。本脚本只做两件事：把管段在对象外框处截断并记下是哪个对象，
再把同一片连通管网碰到的对象两两连起来（与真值的连接定义相同）。仪表不参与连接。

用法：python link_by_strokes.py <raw-paths.json> <对象文件> <输出 graph.json> [外框放宽量，单位为字高] [模型指认的管线画法 JSON]
对象文件可以是看图识别的 graph.json，也可以是真值的 *.truth-v1.json。
"""

import itertools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import tag_objects  # noqa: E402
from tag_objects import analyse  # noqa: E402


def use_model_styles(file):
    """改用模型指认的管线画法，并去掉落在非工艺区里的线条。程序其余步骤不变。"""
    chosen = json.loads(Path(file).read_text(encoding="utf-8"))
    styles = {(s["width"], s["colour"]) for s in chosen["styles"] if s["answer"] in ("pipe", "mixed")}
    boxes = [r["box"] for r in chosen["exclude"]]

    def pipe_styles(page):
        def kept(a):
            x, y = (a["bbox"][0] + a["bbox"][2]) / 2, (a["bbox"][1] + a["bbox"][3]) / 2
            return not any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in boxes)

        page.atoms = [a for a in page.atoms if kept(a)]
        return max((s[0] for s in styles), default=0), styles

    tag_objects.Page.pipe_styles = pipe_styles


def load_objects(file):
    data = json.loads(Path(file).read_text(encoding="utf-8"))
    if "nodes" in data:  # 真值草稿
        kinds = dict(equipment="equipment", instrument="instrument", opc="terminal")
        return [
            dict(id=n["id"], kind=kinds[n["kind"]], tag=n.get("label", ""), name=n.get("label", ""), bbox=n["bbox"])
            for n in data["nodes"]
        ]
    return data["objects"]


def clip(a, b, box):
    """线段落在外框内的参数区间（0 到 1），不相交时返回 None。"""
    t0, t1 = 0.0, 1.0
    for k in (0, 1):
        d = b[k] - a[k]
        low, high = box[k], box[k + 2]
        if abs(d) < 1e-9:
            if not low <= a[k] <= high:
                return None
            continue
        u, v = sorted(((low - a[k]) / d, (high - a[k]) / d))
        t0, t1 = max(t0, u), min(t1, v)
        if t0 > t1:
            return None
    return t0, t1


def inside(box, p):
    return box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]


def area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def link(raw, objects, slack):
    found = analyse(raw)
    h = found.page.h
    edges = [(tuple(e["a"]), tuple(e["b"])) for e in found.edges]
    # 程序自己按位号认出的两管口小件，它没有让管线穿过，这里补上。
    for o in found.objects:
        if o["kind"] not in ("instrument", "terminal") and len(o.get("ports", [])) == 2:
            edges.append(tuple(tuple(p["point"]) for p in o["ports"]))
    tol = slack * h
    piping = [o for o in objects if o["kind"] != "instrument"]
    boxes = {o["id"]: [o["bbox"][0] - tol, o["bbox"][1] - tol, o["bbox"][2] + tol, o["bbox"][3] + tol] for o in piping}
    # 外框里还包着别的对象的（如井里画着泵），管线在它里面照常走，它只认停在框内的管线末端。
    holders = {
        i
        for i in boxes
        if any(j != i and inside(boxes[i], ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)) and area(b) < area(boxes[i]) for j, b in boxes.items())
    }
    solid = {i: b for i, b in boxes.items() if i not in holders}

    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def owner(p):
        hit = [i for i, b in solid.items() if inside(b, p)]
        return min(hit, key=lambda i: area(solid[i])) if hit else None

    degree = {}
    for a, b in edges:
        degree[a] = degree.get(a, 0) + 1
        degree[b] = degree.get(b, 0) + 1
    touched = {}  # 连通管网的代表点 -> 碰到的对象
    direct = set()
    for a, b in edges:
        spans = sorted((*t, i) for i, box in solid.items() if (t := clip(a, b, box)))
        cursor, last = 0.0, None
        pieces = []  # 每段自由管线：(起点参数, 起点处的对象, 终点参数, 终点处的对象)
        for t0, t1, i in spans:
            if t0 > cursor + 1e-9:
                pieces.append((cursor, last, t0, i))
            elif last and last != i:
                direct.add(frozenset((last, i)))
            if t1 > cursor:
                cursor, last = t1, i
        if cursor < 1 - 1e-9:
            pieces.append((cursor, last, 1.0, None))
        for t0, first, t1, second in pieces:
            p = a if t0 == 0 else ("cut", a, b, round(t0, 6))
            q = b if t1 == 1 else ("cut", a, b, round(t1, 6))
            parent[find(p)] = find(q)
            for i in (first, second):
                if i:
                    touched.setdefault(find(p), set()).add(i)
    # 管线末端停在容器框内的，算接到这个容器。
    for p, n in degree.items():
        if n == 1 and p in parent and owner(p) is None:
            hit = [i for i in holders if inside(boxes[i], p)]
            if hit:
                touched.setdefault(find(p), set()).add(min(hit, key=lambda i: area(boxes[i])))
    groups = {}
    for root, ids in touched.items():
        groups.setdefault(find(root), set()).update(ids)
    pairs = set(direct)
    for ids in groups.values():
        pairs.update(frozenset(pair) for pair in itertools.combinations(sorted(ids), 2))
    links = [dict(src=a, dst=b, flow=False) for a, b in (sorted(pair) for pair in pairs)]
    return links, dict(segments=len(edges), text_height=round(h, 2), pipe_width=found.page.width, holders=len(holders))


def main():
    raw = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    objects = load_objects(sys.argv[2])
    slack = float(sys.argv[4]) if len(sys.argv) > 4 else 0.5
    if len(sys.argv) > 5:
        use_model_styles(sys.argv[5])
    links, info = link(raw, objects, slack)
    graph = dict(
        source={k: raw[k] for k in ("sha256", "width", "height")},
        objects=objects,
        links=links,
        meta=dict(info, slack=slack, linker="link_by_strokes"),
    )
    graph["source"]["recogniser"] = "objects+stroke-links"
    Path(sys.argv[3]).parent.mkdir(parents=True, exist_ok=True)
    Path(sys.argv[3]).write_text(json.dumps(graph, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(dict(links=len(links), **graph["meta"]), ensure_ascii=False))


if __name__ == "__main__":
    main()
