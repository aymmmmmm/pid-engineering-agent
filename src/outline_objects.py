"""无图层矢量图的单笔轮廓校验和局部位号关联。"""

from collections import Counter
from math import dist
import re
from field_geometry import segment
from runtime import center, dimensions, vertices


PREFIX = {
    "pump": "PMP|P|PU",
    "valve": "PRV|MOV|MV|FV|XV|CV|HV|V|SV",
    "meter": "FM|FE|FIT",
    "tank": "TNK|T|TK",
}
INSTRUMENT = (
    r"PI|PIT|PT|PSH|PSL|PE|LI|LIT|LT|LSH|LSL|TI|TT|TSH|TE|FIT|FT|AE|AIT|ZSC|ZSO|SV"
)


def vote(row):
    reads = Counter(t.strip("-") for t in row["reads"] if t.strip("-"))
    if not reads:
        return ""
    t, n = reads.most_common(1)[0]
    return t if n > len(row["reads"]) / 2 else ""


def caption(s, box, kind):
    x, y = center(box)
    w, h = dimensions(box)
    choices = []
    for row in s.raw.get("adaptive", {}).get("localText", []):
        if row["field"] != "frame":
            continue
        a, b = center(row["bbox"])
        if abs(x - a) > w * (1.25 if kind == "valve" else 0.65) or not box[3] < b < box[
            3
        ] + h * (5 if kind == "valve" else 2):
            continue
        m = re.fullmatch("(" + PREFIX[kind] + ")-?([0-9]{2,6}[A-Z]?)", vote(row))
        if m:
            choices.append(("-".join(m.groups()), [row]))
    return choices[0] if len(choices) == 1 else ("", [])


def entity(p, kind, tag="", labels=None, **proof):
    return dict(
        id=p["id"],
        kind=kind,
        name=tag or kind,
        tag=tag,
        bbox=p["bbox"],
        paths=[p["id"]],
        words=[],
        captionIds=[],
        source="程序",
        ports=[],
        form="outline",
        evidence=dict(labels=labels or [], **proof),
    )


def inside(box, xy):
    return box[0] <= xy[0] <= box[2] and box[1] <= xy[1] <= box[3]


def stroke_digits(s, row, wide):
    # 笔画字的 3 顶部是横线接左下斜线。只在宽裁图也读出 3 时消除 3/5 混淆。
    text = vote(row)
    if not wide or not re.fullmatch("[0-9]{3,4}", text) or "5" not in text:
        return text
    x, y, r, b = row["bbox"]
    alt = [t for t in wide["reads"] if len(t) == len(text)]
    chars = sorted(
        (
            p
            for p in s.paths.values()
            if inside(row["bbox"], center(p["bbox"]))
            and 0.45 * (b - y) < dimensions(p["bbox"])[1] < 0.95 * (b - y)
        ),
        key=lambda p: p["bbox"][0],
    )
    if len(chars) != len(text):
        return text
    result = list(text)
    for j, c in enumerate(text):
        if c != "5" or not any(t[j] == "3" for t in alt):
            continue
        vs = segment(chars[j])
        w, h = dimensions(chars[j]["bbox"])
        if (
            len(vs) > 8
            and 0.4 < w / h < 0.9
            and abs(vs[0][1] - vs[1][1]) < 0.05 * h
            and vs[1][0] - vs[0][0] > 0.7 * w
            and vs[1][0] - vs[2][0] > 0.3 * w
            and 0.2 * h < vs[2][1] - vs[1][1] < 0.5 * h
        ):
            result[j] = "3"
    return "".join(result)


def body(s, p, kind):
    box = p["bbox"]
    x, y = center(box)
    w, h = dimensions(box)
    if min(w, h) <= 0 or p["dash"] or p["fill"] != "none":
        return
    vs = segment(p)
    raw = s.raw.get("adaptive", {})
    if kind == "pump":
        if not (
            len(vs) >= 16
            and vs[0] == vs[-1]
            and 1.1 < w / h < 1.5
            and abs(vs[1][0] - box[2]) + dist(vs[2], (box[2], box[1])) < 0.03 * h
            and 0.16 * h < vs[1][1] - vs[2][1] < 0.5 * h
        ):
            return
        axis = [box[0] + h / 2, y]
        if max(abs(dist(pt, axis) - h / 2) for pt in vs[3:]) > 0.04 * h:
            return
        tag, proof = caption(s, box, kind)
        return entity(
            p,
            kind,
            tag,
            proof,
            faces=[[box[0], y], [box[2], (vs[1][1] + vs[2][1]) / 2]],
        )
    if kind == "meter":
        if len(vs) != 5 or vs[0] != vs[-1] or not 1 < w / h < 2:
            return
        if not any(
            t["text"] == "MAG" and inside(box, center(t["bbox"]))
            for t in raw.get("words", [])
        ):
            return
        tag, proof = caption(s, box, kind)
        if tag:
            return entity(p, kind, tag, proof, faces=[[box[0], y], [box[2], y]])
        return
    if kind == "tank" and not (len(vs) > 18 and 1.6 < w / h < 6):
        return
    if kind == "instrument" and not (
        len(vs) > 18
        and vs[0] == vs[-1]
        and 0.94 < w / h < 1.06
        and max(abs(dist(pt, (x, y)) - h / 2) for pt in vs) < 0.04 * h
    ):
        return
    fields = {r["field"]: r for r in raw.get("localText", []) if r["path"] == p["id"]}
    if kind == "tank" and "center" in fields:
        row = fields["center"]
        tag = vote(row)
        if re.fullmatch("(" + PREFIX[kind] + ")-[0-9]{2,6}", tag) and any(
            t["text"] == "TANK" and inside(box, center(t["bbox"])) for t in raw["words"]
        ):
            return entity(p, kind, tag, [row])
    if kind == "instrument" and {"letters", "digits"} <= fields.keys():
        # 圆内横穿直径的盘面显示与现场仪表可能共用位号。
        if any(
            abs(u[1] - y) < 0.025 * h
            and abs(v[1] - y) < 0.025 * h
            and abs(abs(u[0] - v[0]) - w) < 0.04 * w
            and abs((u[0] + v[0]) / 2 - x) < 0.025 * w
            for q in s.paths.values()
            if q["bbox"][0] <= x <= q["bbox"][2]
            and q["bbox"][1] - 0.03 * h <= y <= q["bbox"][3] + 0.03 * h
            for vs in vertices(q)
            for u, v in zip(vs, vs[1:])
        ):
            return
        rows = [fields["letters"], fields["digits"]]
        code = vote(rows[0])
        if "upper" in fields and (
            not re.fullmatch(INSTRUMENT, code)
            or vote(fields["upper"]) == code + "T"
            and re.fullmatch(INSTRUMENT, code + "T")
        ):
            rows[0] = fields["upper"]
            code = vote(rows[0])
        num = stroke_digits(s, rows[1], fields.get("wide"))
        if re.fullmatch(INSTRUMENT, code) and re.fullmatch("[0-9]{3,4}", num):
            return entity(p, kind, code + "-" + num, rows, alternate=fields.get("wide"))


def automatic(s):
    rows = []
    for p in s.paths.values():
        if min(dimensions(p["bbox"])) < 5 * max(s.box) / 1200:
            continue
        for kind in ("pump", "tank", "meter", "instrument"):
            obj = body(s, p, kind)
            if obj:
                rows.append(obj)
                break
    tags = Counter(o["tag"] for o in rows)
    return [o for o in rows if not o["tag"] or tags[o["tag"]] == 1]


def ungrouped(s, box, used):
    def coords(b):
        return [round(v, 1) for v in b]

    pens = {}
    for k, p in s.paths.items():
        b = p["bbox"]
        if (
            k in used
            or p["fill"] != "none"
            or not inside(box, center(b))
            or min(dimensions(b)) < 5 * max(s.box) / 1200
        ):
            continue
        vs = segment(p)
        if len(vs) >= 4:
            pens[str(k)] = coords(b) + [len(vs)]
    texts = [
        coords(r["bbox"]) + ["/".join(dict.fromkeys(filter(None, r["reads"])))]
        for r in s.raw.get("adaptive", {}).get("localText", [])
        if r["field"] not in ("wide", "upper")
        and inside(box, center(r["bbox"]))
        and any(r["reads"])
    ]
    if s.raw.get("adaptive", {}).get("assemblies") and s.words:
        for k, p in s.paths.items():
            b = p["bbox"]
            if (
                k in used
                or p["fill"] != "none"
                or not inside(box, center(b))
                or min(dimensions(b)) < max(s.box) * 0.004
            ):
                continue
            if p["commands"].count("L") >= 3 or p["commands"].count("C") >= 2:
                pens[str(k)] = coords(b) + [len(segment(p)), p.get("layer") or ""]
        texts.extend(
            coords(t["bbox"]) + [t["text"]]
            for t in s.words.values()
            if inside(box, center(t["bbox"]))
            and re.fullmatch(
                r"(?:P|PMP|PU|T|TK|TNK)-?\d+[A-Z]?|RESERVOIR|TANK|PUMP|\(FUTURE\)",
                t["text"],
            )
        )
    if s.raw.get("adaptive", {}).get("composite"):
        from composite import column, rectangle

        scale = max(s.box) / 1200
        for k, p in s.paths.items():
            b = p["bbox"]
            w, h = dimensions(b)
            if (
                k in used
                or p["fill"] != "none"
                or p["dash"]
                or not inside(box, center(b))
                or max(w, h) < 4 * scale
            ):
                continue
            shape = None
            if column(p):
                shape = "Ⅱ"
            elif rectangle(p) and min(w, h) > scale:
                shape = "□"
            elif p["commands"].count("C") == 4 and abs(w - h) < 0.1 * w:
                shape = "○"
            elif len(segment(p)) >= 10 and h < 0.8 * w and w > 9 * scale:
                shape = "弧"
            elif len(segment(p)) == 4 and min(w, h) > 2 * scale:
                shape = "折"
            elif len(segment(p)) == 2 and h < scale * 0.1 and w < 12 * scale:
                shape = "—"
            if shape:
                pens[str(k)] = coords(b) + [len(segment(p)), shape]
        for q in s.raw["adaptive"].get("arcText", []):
            if inside(box, center(q["bbox"])) and vote(q):
                texts.append(coords(q["bbox"]) + [vote(q)])
        for q in s.raw["adaptive"].get("labelRuns", []):
            if inside(box, center(q["bbox"])) and re.fullmatch(
                r"[A-Z]+-?\d+[A-Z]?", vote(q)
            ):
                texts.append(coords(q["bbox"]) + [vote(q)])
        texts.extend(
            coords(t["bbox"]) + [t["text"]]
            for t in s.words.values()
            if inside(box, center(t["bbox"]))
            and re.fullmatch(r"\d+[A-Z]+-?\d+[A-Z]?", t["text"])
        )
    return dict(pens=pens, texts=texts, box=box)


def create(s, g, op, seen, used):
    spec = str(op["pens"])
    multi = s.raw.get("adaptive", {}).get("assemblies", False)
    # 已保存的单笔会话按当时的工具约束重放。
    if not multi and not re.fullmatch("[0-9]{1,7}", spec):
        raise ValueError("需要单个轮廓笔号")
    composite = s.raw.get("adaptive", {}).get("composite")
    if composite and not re.fullmatch(r"[0-9]{1,7}(,[0-9]{1,7}){0,15}", spec):
        raise ValueError("请逐一列出 1 至 16 个原笔号，用英文逗号分隔")
    if not composite and not re.fullmatch(r"[0-9]{1,7}(,[0-9]{1,7})?", spec):
        raise ValueError("需要单个轮廓笔号或独立的泵筒、泵头两笔")
    keys = list(map(int, spec.split(",")))
    if len(set(keys)) != len(keys) or not set(keys) <= seen or used.intersection(keys):
        if not multi:
            raise ValueError("需要已查看且未占用的一笔")
        raise ValueError("需要已查看且未占用的不同原笔")
    k = keys[0]
    kind = op["type"]
    if kind not in ("pump", "tank", "meter", "instrument"):
        raise ValueError("类型不支持")
    obj = None
    if len(keys) > 2:
        from composite import compose

        if kind != "pump":
            raise ValueError("多段组合仅支持泵")
        obj = compose(s, [s.paths[i] for i in keys])
    elif composite and kind == "instrument" and len(keys) == 2:
        from composite import arc_instrument

        fields = {
            (q["path"], q["field"]): q for q in s.raw["adaptive"].get("arcText", [])
        }
        obj = arc_instrument([s.paths[i] for i in keys], fields)
    elif len(keys) == 2:
        from native_assembly import casing, runs

        if kind != "pump":
            raise ValueError("两笔组合只支持立式泵")
        obj = casing(s, s.paths[k], s.paths[keys[1]], list(runs(s)))
        if composite and not obj:
            from composite import compose

            obj = compose(s, [s.paths[i] for i in keys])
    else:
        obj = body(s, s.paths[k], kind)
        if composite and not obj and kind == "instrument":
            from composite import instrument

            obj = instrument(s, s.paths[k])
        if multi and not obj and kind == "tank" and getattr(s, "words", {}):
            from native_assembly import reservoir

            obj = reservoir(s, s.paths[k])
    if obj and len(keys) == 2:
        from sheet import number

        if any(number(pid) in used for pid in obj["paths"]):
            raise ValueError("附属轮廓已占用")
    if not obj:
        raise ValueError("轮廓或文字证据不足")
    if op.get("tag") and op["tag"] != obj["tag"]:
        raise ValueError("位号与原文不符")
    if obj["tag"] and any(o.get("tag") == obj["tag"] for o in g["objects"]):
        raise ValueError("重复位号")
    return dict(obj, source="Agent")
