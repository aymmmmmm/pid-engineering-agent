"""Export the original PDF parsing records to a standalone path inspector."""

import argparse
import json
import math
import re
from collections import Counter
from html import escape
from pathlib import Path

from lxml import etree

from extract_pdf import IDENTITY, NUMBER, TOKENS, extract_pdf, mapped, matrix, multiply


def operations(drawing, transform):
    tokens = iter(TOKENS.findall(drawing))
    arity = {"M": 1, "L": 1, "C": 3, "Z": 0, "z": 0}
    for op in tokens:
        if op not in arity:
            raise ValueError(f"暂不支持 Poppler SVG 路径指令 {op}")
        points = [
            mapped((float(next(tokens)), float(next(tokens))), transform)
            for _ in range(arity[op])
        ]
        yield op.upper(), points


def number(value):
    return format(0 if value == 0 else value, ".4f").rstrip("0").rstrip(".")


def path_details(ops):
    commands, subpaths = [], []
    active = None
    current = None
    for op, points in ops:
        coords = " ".join(number(value) for point in points for value in point)
        commands.append(op + coords)
        if op == "M":
            active = {
                "start": points[0],
                "end": points[0],
                "closed": False,
                "drawCommands": 0,
                "hasLength": False,
                "hasCurve": False,
            }
            subpaths.append(active)
            current = points[0]
            continue
        active["drawCommands"] += 1
        if op == "Z":
            active["closed"] = True
            points = [active["start"]]
        elif op == "C":
            active["hasCurve"] = True
        active["hasLength"] |= any(point != current for point in points)
        current = points[-1]
        active["end"] = current

    drawn = [part for part in subpaths if part["hasLength"]]
    for part in drawn:
        part["closed"] |= part["start"] == part["end"]
    if not drawn:
        shape = "零长度路径"
    elif len(drawn) > 1:
        shape = "复合路径"
    elif drawn[0]["closed"]:
        shape = "闭合路径"
    elif drawn[0]["hasCurve"]:
        shape = "曲线"
    elif drawn[0]["drawCommands"] == 1:
        shape = "单段直线"
    else:
        shape = "折线"
    markers = [part for part in subpaths if part["drawCommands"]] or subpaths
    if drawn:
        markers = drawn
    return shape, " ".join(commands), markers


PRESENTATION = (
    "fill",
    "stroke",
    "stroke-width",
    "stroke-dasharray",
    "stroke-opacity",
    "fill-opacity",
    "opacity",
)
CLIP = re.compile(r"url\(\s*#([^)\s]+)\s*\)")


def white(value):
    """白色遮盖笔在白底图纸上不可见。只认各通道均为满值的写法。"""
    text = (value or "").strip().lower()
    if text in ("white", "#fff", "#ffffff"):
        return True
    found = re.fullmatch(r"rgb\(([^)]*)\)", text)
    if not found:
        return False
    parts = [part.strip() for part in found[1].split(",")]
    if len(parts) != 3:
        return False
    try:
        return all(
            float(part[:-1]) >= 99.9 if part.endswith("%") else float(part) >= 254.5
            for part in parts
        )
    except ValueError:
        return False


def transparent(style, key):
    try:
        return (
            float(style.get(key, 1)) * float(style.get("opacity", 1)) <= 0.004
        )
    except ValueError:
        return False


def meet(a, b):
    if a is None or b is None:
        return a or b
    return [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]


def describe_svg(svg, geometry):
    by_id = {row["id"]: row for row in geometry}
    records = []
    named = {node.get("id"): node for node in svg.iter() if node.get("id")}
    clips = {}

    def clip_box(name):
        """裁剪区的外接框。无法解析时返回 None，不作裁剪判断。"""
        if name in clips:
            return clips[name]
        clips[name] = None
        node = named.get(name)
        if node is None:
            return None
        base = matrix(node.get("transform"))
        points = []
        try:
            for child in node.iter():
                if not isinstance(child.tag, str) or child is node:
                    continue
                local = etree.QName(child).localname
                m = multiply(base, matrix(child.get("transform")))
                if local == "path":
                    for _, pts in operations(child.get("d") or "", m):
                        points.extend(pts)
                elif local == "rect":
                    x, y, w, h = (
                        float(child.get(k, 0)) for k in ("x", "y", "width", "height")
                    )
                    points.extend(
                        mapped(c, m)
                        for c in ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
                    )
                else:
                    return None
        except (ValueError, StopIteration):
            return None
        if points:
            xs, ys = zip(*points)
            clips[name] = [min(xs), min(ys), max(xs), max(ys)]
        return clips[name]

    def visit(node, parent_transform, inherited, parent_clip=None):
        if not isinstance(node.tag, str):
            return
        transform = multiply(parent_transform, matrix(node.get("transform")))
        style = {
            **inherited,
            # cairo 1.18 起改用独立属性输出线宽和颜色，style 中的同名项优先。
            **{k: node.get(k) for k in PRESENTATION if node.get(k) is not None},
            **dict(
                item.split(":", 1)
                for item in (node.get("style") or "").split(";")
                if ":" in item
            ),
        }
        clip = parent_clip
        found = CLIP.search(node.get("clip-path") or style.get("clip-path") or "")
        if found:
            box = clip_box(found[1])
            if box is not None:
                # clipPath 的坐标在引用它的元素的用户坐标系内。
                corners = [
                    mapped(c, transform)
                    for c in (
                        (box[0], box[1]),
                        (box[2], box[1]),
                        (box[2], box[3]),
                        (box[0], box[3]),
                    )
                ]
                xs, ys = zip(*corners)
                clip = meet(clip, [min(xs), min(ys), max(xs), max(ys)])
        raw = by_id.get(node.get("id"))
        if raw is None:
            for child in node:
                visit(child, transform, style, clip)
            return
        if raw["d"]:
            shape, page_commands, parts = path_details(operations(raw["d"], transform))
        else:
            shape, page_commands, parts = "其他图形", "", []
        a, b, c, d, _, _ = transform
        sx, sy = math.hypot(a, b), math.hypot(c, d)
        uniform = math.isclose(sx, sy) and math.isclose(a * c + b * d, 0, abs_tol=1e-8)
        if not uniform and sx and sy:
            # 出图比例两向略有差别时仍可给出线宽，取面积等效比例。
            skew = abs(a * c + b * d) / (sx * sy)
            if abs(sx - sy) <= 0.05 * max(sx, sy) and skew <= 0.05:
                sx = math.sqrt(abs(a * d - b * c))
                uniform = sx > 0
        raw_width = style.get("stroke-width")
        width = round(float(raw_width) * sx, 4) if raw_width and uniform else None
        pattern = style.get("stroke-dasharray", "")
        dash = (
            [round(float(value) * sx, 4) for value in re.findall(NUMBER, pattern)]
            if uniform
            else []
        )
        stroke = style.get("stroke", "none")
        record = {
            "id": raw["id"],
            "kind": raw["kind"],
            "layer": raw["layer"],
            "shape": shape,
            "bbox": raw["bbox"],
            "commands": page_commands,
            "subpaths": parts,
            "strokeWidth": width,
            "dash": dash,
            "fill": style.get("fill", "none"),
            "stroke": stroke,
            "nativeD": raw["d"],
            "transform": "matrix("
            + " ".join(format(value, ".12g") for value in transform)
            + ")",
            "nativeStyle": raw["style"]
            or ";".join(
                f"{k}:{node.get(k)}" for k in PRESENTATION if node.get(k) is not None
            ),
        }
        # 以下两项只在异常情形出现，正常原笔的记录保持不变。
        if stroke != "none" and (white(stroke) or transparent(style, "stroke-opacity")):
            record["hidden"] = True
        if clip is not None:
            x0, y0, x1, y1 = raw["bbox"]
            if (
                x0 < clip[0] - 0.5
                or y0 < clip[1] - 0.5
                or x1 > clip[2] + 0.5
                or y1 > clip[3] + 0.5
            ):
                record["clip"] = [round(v, 4) for v in clip]
        records.append(record)

    visit(svg, IDENTITY, {})
    if [row["id"] for row in geometry] != [row["id"] for row in records]:
        raise ValueError("画布路径和 PDF 提取记录的编号不一致")
    return records


def export(pdf, page, directory):
    svg, geometry, texts, meta = extract_pdf(pdf, page)
    paths = describe_svg(svg, geometry)
    data = {
        "source": pdf.name,
        "page": page,
        "width": meta["width"],
        "height": meta["height"],
        "units": meta["units"],
        "origin": meta["origin"],
        "sha256": meta["sha256"],
        "paths": paths,
        "texts": texts,
    }
    content = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    values = {
        "__TITLE__": escape(pdf.name),
        "__SVG__": etree.tostring(svg, encoding="unicode"),
        "__DATA__": content.replace("<", "\\u003c"),
    }
    template = (
        Path(__file__).with_name("raw_pdf_viewer.html").read_text(encoding="utf-8")
    )
    rendered = re.sub("|".join(values), lambda match: values[match[0]], template)
    directory.mkdir(parents=True, exist_ok=True)
    for file, result in (("raw-paths.json", content + "\n"), ("viewer.html", rendered)):
        dest = directory / file
        temp = dest.with_suffix(".tmp")
        temp.write_text(result, encoding="utf-8")
        temp.replace(dest)
    print(
        json.dumps(
            {
                "paths": len(paths),
                "texts": len(texts),
                "shapes": dict(Counter(row["shape"] for row in paths)),
            },
            ensure_ascii=False,
        )
    )

    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdf", type=Path)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--page", default=1, type=int)
    opt = cli.parse_args()
    export(opt.pdf, opt.page, opt.out)


if __name__ == "__main__":
    main()
