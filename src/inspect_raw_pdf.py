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


def describe_svg(svg, geometry):
    by_id = {row["id"]: row for row in geometry}
    records = []

    def visit(node, parent_transform, inherited):
        if not isinstance(node.tag, str):
            return
        transform = multiply(parent_transform, matrix(node.get("transform")))
        style = {
            **inherited,
            **dict(
                item.split(":", 1)
                for item in (node.get("style") or "").split(";")
                if ":" in item
            ),
        }
        raw = by_id.get(node.get("id"))
        if raw is None:
            for child in node:
                visit(child, transform, style)
            return
        if raw["d"]:
            shape, page_commands, parts = path_details(operations(raw["d"], transform))
        else:
            shape, page_commands, parts = "其他图形", "", []
        a, b, c, d, _, _ = transform
        sx, sy = math.hypot(a, b), math.hypot(c, d)
        uniform = math.isclose(sx, sy) and math.isclose(a * c + b * d, 0, abs_tol=1e-8)
        raw_width = style.get("stroke-width")
        width = round(float(raw_width) * sx, 4) if raw_width and uniform else None
        pattern = style.get("stroke-dasharray", "")
        dash = (
            [round(float(value) * sx, 4) for value in re.findall(NUMBER, pattern)]
            if uniform
            else []
        )
        records.append(
            {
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
                "stroke": style.get("stroke", "none"),
                "nativeD": raw["d"],
                "transform": "matrix("
                + " ".join(format(value, ".12g") for value in transform)
                + ")",
                "nativeStyle": raw["style"],
            }
        )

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
