"""事后对照。按设备线宽搜索上部未分配轮廓，检查已有几何约束能否区分缺笔。"""

from repair_graph import aux
from runtime import center
from sheet import near_box, number


def scan(s):
    for obj in s.base["objects"]:
        if obj["kind"] != "tank" or len(obj["paths"]) != 1:
            continue
        peer = number(obj["paths"][0])
        box = obj["bbox"]
        width = s.paths[peer]["strokeWidth"]
        body = []
        for i, p in s.unindexed():
            x, y, b, c = p["bbox"]
            if (
                p["strokeWidth"] == width
                and box[0] - 0.5 <= x <= b <= box[2] + 0.5
                and c <= box[1] + 0.5
            ):
                if near_box(center(p["bbox"]), box) < 100:
                    body.append(i)
        a = dict(body=body, peer=peer, words=[], lines=[], kind="part")
        try:
            yield a, aux(s, a)
        except ValueError:
            continue
