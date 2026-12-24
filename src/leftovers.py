"""位号驱动识别之后剩下的图形和文字，以及把它们收进图里的两种操作。

程序只收有位号或名称的图形。没有文字的设备、离得太远的名称、仪表的信号线都留在这里，
由会话里的模型看图判断。每一项都带原笔号，收进图时由程序核对几何，模型不能凭空造对象。
"""

from math import dist

from runtime import center, contains, dimensions, distance_to_segment, union
from sheet import number
from tag_objects import THIN, analyse, clusters, gap, straight

KINDS = {
    "pump",
    "compressor",
    "tank",
    "exchanger",
    "valve",
    "motor",
    "filter",
    "equipment",
    "fitting",
}
REACH = 6


def require(ok, message):
    if not ok:
        raise ValueError(message)


def owned(g):
    return {p for o in g["objects"] for p in o["paths"]} | {
        p
        for o in g["objects"]
        for x in o.get("signals", []) + o.get("taps", [])
        for p in x["paths"]
    }


def survey(sheet, g):
    """按固定次序列出没有归属的图形、文字和信号线候选。编号在一次会话内不变。"""
    found = analyse(sheet.raw)
    page, h = found.page, found.page.h
    require(h, "本页没有可读的文字层，无法列出剩余项")
    used = owned(g)
    words = {w for o in g["objects"] for w in o.get("words", [])}
    groups = sorted(
        (x for x in found.groups if x["ports"]), key=lambda x: (x["bbox"][1], x["bbox"][0])
    )
    labels = sorted(found.labels, key=lambda r: (r["bbox"][1], r["bbox"][0]))
    rows = dict(groups=[], labels=[], signals=[])
    for n, x in enumerate(groups, 1):
        if used & set(x["paths"]):
            continue
        near = [
            (round(gap(r["bbox"], x["bbox"]) / h, 1), i)
            for i, r in enumerate(labels, 1)
            if gap(r["bbox"], x["bbox"]) <= REACH * h
        ]
        rows["groups"].append(
            dict(
                group=n,
                bbox=[round(v, 1) for v in x["bbox"]],
                pens=sorted(number(k) for k in x["paths"]),
                ports=[p["point"] for p in x["ports"]],
                sizeInTextHeights=round(max(dimensions(x["bbox"])) / h, 1),
                inline=x["inline"],
                nearLabels=[i for _, i in sorted(near)[:4]],
            )
        )
    for n, r in enumerate(labels, 1):
        if words & set(r["words"]):
            continue
        rows["labels"].append(
            dict(
                label=n,
                text=r["text"],
                bbox=[round(v, 1) for v in r["bbox"]],
                isTag=bool(r["tag"]),
            )
        )
    rows["signals"] = [
        {k: v for k, v in x.items() if k != "atoms"}
        for x in signals(page, found, g)
        if not used & set(x["paths"])
    ]
    rows["unit"] = dict(textHeight=round(h, 2), pipeWidth=page.width)
    return rows, found, groups, labels


def signals(page, found, g):
    """虚线或细于管线的线，一头接仪表圈，另一头接别的对象或管线。"""
    h = page.h
    pipes = {e["id"] for e in found.edges}
    taken = {tuple(k) for o in found.objects for k in o.get("subpaths", [])}
    thin = [
        a
        for a in page.atoms
        if a["key"] not in taken
        and a["id"] not in pipes
        and not a["closed"]
        and not a["painted"]
        and (a["dash"] or 0 < a["width"] < THIN * page.width or not straight(a))
        and a["width"]
    ]
    objects = g["objects"]
    out = []
    chains = sorted(clusters(thin, 0.12 * h), key=lambda c: (c["bbox"][1], c["bbox"][0]))
    for n, chain in enumerate(chains, 1):
        ends = [p for a in chain["atoms"] for p in (a["points"][0], a["points"][-1])]
        touched = []
        for o in objects:
            if any(contains(o["bbox"], *p, 0.3 * h) for p in ends):
                touched.append(o)
        meters = [o for o in touched if o["kind"] == "instrument"]
        if not meters:
            continue
        on_pipe = sorted(
            {
                e["id"]
                for e in found.edges
                for p in ends
                if distance_to_segment(p, e["a"], e["b"]) <= 0.3 * h
            }
        )
        # 上下叠放的仪表圈彼此相接，不算这条线的另一头。
        others = [
            o
            for o in touched
            if o is not meters[0]
            and not (o["kind"] == "instrument" and gap(o["bbox"], meters[0]["bbox"]) <= 0.3 * h)
        ]
        if not others and not on_pipe:
            continue
        out.append(
            dict(
                signal=n,
                instrument=meters[0]["id"],
                instrumentTag=meters[0].get("tag", ""),
                to=[o["id"] for o in others],
                toTags=[o.get("tag") or o.get("name") or o["kind"] for o in others],
                pipes=[number(k) for k in on_pipe],
                paths=chain["paths"],
                pens=sorted(number(k) for k in chain["paths"]),
                dashed=any(a["dash"] for a in chain["atoms"]),
                bbox=[round(v, 1) for v in chain["bbox"]],
            )
        )
    return out


def adopt(sheet, g, op):
    """把一个没有归属的图形收为对象。名称取自列出的文字，或由模型说明这是无名设备。"""
    rows, found, groups, labels = survey(sheet, g)
    n = op.get("group")
    listed = {r["group"] for r in rows["groups"]}
    require(type(n) is int and n in listed, "group 须为 leftovers 列出的图形编号")
    x = groups[n - 1]
    kind = op.get("as")
    require(kind in KINDS, "as 须为 " + "、".join(sorted(KINDS)) + " 之一")
    h = found.page.h
    small = max(dimensions(x["bbox"])) <= REACH * h
    if kind in ("valve", "fitting", "filter"):
        require(len(x["ports"]) == 2 and small, "阀和管件须是恰有两个管口的小图形")
    if kind in ("pump", "compressor"):
        require(len(x["ports"]) >= 2, "泵和压缩机至少要有进出两个管口")
    tag = name = ""
    words = []
    if "label" in op:
        k = op["label"]
        free = {r["label"] for r in rows["labels"]}
        require(type(k) is int and k in free, "label 须为 leftovers 列出的文字编号")
        r = labels[k - 1]
        away = gap(r["bbox"], x["bbox"]) / h
        require(
            away <= REACH,
            f"文字离图形 {away:.1f} 个字高，超过 {REACH} 个字高，不能认作它的名称",
        )
        tag, name = (r["text"], "") if r["tag"] else ("", r["text"])
        words = r["words"]
        basis = "邻近文字"
    else:
        require(op.get("unnamed") is True, "给出 label，或用 unnamed: true 说明图上没有它的文字")
        basis = "图上无文字"
    ids = {o["id"] for o in g["objects"]}
    key = next((k for k in x["paths"] if k not in ids), None)
    require(key is not None, "这个图形的原笔都已是对象")
    made = dict(
        id=key,
        kind=kind,
        form="tagged",
        tag=tag,
        name=name,
        bbox=x["bbox"],
        paths=x["paths"],
        subpaths=x["subpaths"],
        words=words,
        ports=x["ports"],
        source="会话",
        nameBasis=basis,
        kindBasis="模型判断",
    )
    return g["objects"] + [made]


def signal(sheet, g, op):
    """把一条列出的信号线记到仪表上。两端由程序量得，模型只确认它是信号线。"""
    rows, *_ = survey(sheet, g)
    table = {r["signal"]: r for r in rows["signals"]}
    n = op.get("item")
    require(type(n) is int and n in table, "item 须为 leftovers 列出的信号线编号")
    r = table[n]
    objects = []
    if r["to"]:
        target = op.get("to", r["to"][0] if len(r["to"]) == 1 else None)
        require(
            target in r["to"],
            "这条线接到 " + "、".join(r["to"]) + "，请用 to 指明其中一个",
        )
        field, entry = "signals", dict(to=target, paths=r["paths"], dashed=r["dashed"])
    else:
        # 另一头只落在管线上：记为这块仪表在该管段上的测点。
        require(len(r["pipes"]) == 1, "这条线落在多段管线上，无法确定测点")
        field, entry = "taps", dict(pipe=r["pipes"][0], paths=r["paths"])
    for o in g["objects"]:
        if o["id"] == r["instrument"]:
            o = dict(o, **{field: o.get(field, []) + [entry]})
        objects.append(o)
    return objects
