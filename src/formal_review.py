"""从当前正式图核对验收意见，试改记录不能替代正式对象。"""

from commit_raw import require
from graph_view import intersects
from pen_review import free_text, survey, verify_span
from plant import short
from raw_page import by_id
from runtime import union
from sheet import number

PROTOCOL = "formal-review-v1"


def free_marks(s, g, box):
    return [
        w
        for w in free_text(s, g)
        if w["text"] in ("o", "O", "○", "◯") and intersects(w["bbox"], box)
    ]


def revisit(s, g, zone):
    """只用未归属字形确定视窗，保留窗口内的原笔，不生成对象或配对。"""
    marks = free_marks(s, g, zone)
    require(marks, "本区没有未归属圆圈字形，其他差异可用 survey 查看")
    x, y, r, t = union(w["bbox"] for w in marks)
    box = [max(0, x - 75), max(0, y - 90), min(s.box[2], r + 75), min(s.box[3], t + 90)]
    data = survey(s, g, box, 0, 0)
    # 按空间位置呈现原始图元，不按文件中的绘制顺序推断归属。
    data["pens"] = dict(sorted(data["pens"].items(), key=lambda item: item[1][:2]))
    data["marks"] = len(marks)
    return data


def span_facts(s, g):
    objects = by_id(g)
    facts = []
    for k, obj in objects.items():
        if obj["kind"] != "glyphSpan":
            continue
        ends = [short(a) for a in obj["anchors"]]
        owners = [objects[a] for a in ends]
        pens = [s.paths[number(p)] for p in obj["paths"]]
        # 释放当前段的字形供重算，其他对象占用的文字不能复用。
        others = dict(g, objects=[v for v in g["objects"] if v is not obj])
        proof = verify_span(s, others, owners, pens)
        require(
            all(obj.get(field) == value for field, value in proof.items())
            and obj.get("process") is False
            and not obj["ports"],
            "几何段与原笔核验不符 " + k,
        )
        facts.append(
            dict(
                id=k,
                ends=ends,
                tags=[o.get("tag", "") for o in owners],
                pens=list(map(number, obj["paths"])),
                touch=list(map(number, obj["touch"])),
                words=list(map(number, obj["words"])),
                topology=obj["topology"],
            )
        )
    return facts


def evidence(s, g, zones):
    objs = by_id(g)
    spans = span_facts(s, g)
    checks = {}
    for zone, box in zones.items():
        checks[zone] = dict(
            objects=[k for k, o in objs.items() if intersects(o["bbox"], box)],
            spans=[
                ":".join([f["id"], *f["ends"]])
                for f in spans
                if intersects(objs[f["id"]]["bbox"], box)
            ],
            freeMarks=len(free_marks(s, g, box)),
        )
    return dict(zones=checks, spans=spans)


def confirm(d, zones, args):
    require(not d.draft, "请先处理草稿")
    require(
        {"forms", "ports", "residual"} <= d.checks,
        "当前正式版缺少 measure，请复查主体、管口和残留笔",
    )
    require("trace" in d.checks, "请先调用 trace 核对本版端点及路线")
    proof = evidence(d.s, d.g, zones)
    claims = args["reviews"]
    require(set(claims) == set(zones), "按四区列出正式几何段，无则填空数组")
    for zone, info in proof["zones"].items():
        expected = sorted(info["spans"])
        require(
            isinstance(claims[zone], list) and sorted(claims[zone]) == expected,
            f"{zone} 所报几何段与正式图不符，本版为 {expected}。如有遗漏请复查后再提交",
        )
    audit = d.audit()
    require(
        sorted(args["openEnds"]) == sorted(audit["checks"]["openEnds"]),
        "未贯通端点与正式图不符，请核对 trace",
    )
    checks = audit["checks"]
    pending = audit["limits"] + [f"{k} {v}" for k, v in checks.items() if v]
    if not pending and args["verdict"] != "通过":
        pending = ["模型要求继续核对"]
    return dict(
        tool="submit",
        why=f"核对正式版 {d.version} 的 {len(proof['spans'])} 组圆圈段、{len(args['routes'])} 条路线和 {len(args['openEnds'])} 个未贯通端点",
        reviews=claims,
        routes=args["routes"],
        verdict=args["verdict"],
        openEnds=args["openEnds"],
        remaining=pending,
        formal=proof,
    )
