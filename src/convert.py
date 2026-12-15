"""单页矢量 PDF 转为可追溯的工程对象、管线和脱离底图的重绘。"""

import argparse
import json
from pathlib import Path

from graph_view import commands
from inspect_raw_pdf import export
from plant import Drawing


def convert(pdf, page, directory, profile="auto"):
    raw = export(pdf, page, directory)
    extended = profile == "actuator" or (
        profile == "auto"
        and any(w["source"] == "PDF text" and w["text"] == "M" for w in raw["texts"])
    )
    drawing = Drawing(raw, extended)
    graph = drawing.full
    graph["source"] = {
        key: raw[key]
        for key in ("source", "page", "sha256", "width", "height", "units", "origin")
    }
    graph["profile"] = "actuator" if extended else "standard"
    graph["review"] = "待核"
    (directory / "graph.json").write_text(
        json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    width, height = raw["width"], raw["height"]
    body = commands(drawing, graph, [0, 0, width, height])
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">{body}</svg>'
    (directory / "reconstructed.svg").write_text(svg, encoding="utf-8")
    return graph


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--profile", choices=["auto", "standard", "actuator"], default="auto"
    )
    args = parser.parse_args()
    if args.page < 1:
        parser.error("页码从 1 开始")
    graph = convert(args.pdf, args.page, args.out, args.profile)
    print(json.dumps({k: len(graph[k]) for k in ("objects", "links", "delivery")}))


if __name__ == "__main__":
    main()
