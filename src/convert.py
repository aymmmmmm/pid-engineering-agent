"""单页矢量 PDF 转为可追溯的工程对象、管线和脱离底图的重绘。"""

import argparse
import json
from pathlib import Path

from graph_view import commands
from inspect_raw_pdf import export
from plant import Drawing


def convert(
    pdf,
    page,
    directory,
    profile="auto",
    with_program=False,
    adaptive=False,
    ocr=False,
    topology=False,
):
    adaptive = adaptive or topology
    if ocr and not adaptive:
        raise ValueError("--ocr 需要 --adaptive")
    if adaptive:
        from adaptive_input import extract

        raw = extract(pdf, page, directory, ocr, topology)
    else:
        raw = export(pdf, page, directory)
    extended = profile == "actuator" or (
        profile == "auto"
        and any(w["source"] == "PDF text" and w["text"] == "M" for w in raw["texts"])
    )
    drawing = Drawing(raw, extended)
    graph = drawing.full
    scale = None
    if not graph["objects"] and not (with_program or adaptive):
        # 原比例没有任何对象时，按本页线宽换算比例重试。每个候选只换比例，不改判据。
        from page_scale import factors, restore, scaled

        for k in factors(raw):
            trial = Drawing(scaled(raw, k), extended).full
            if trial["objects"]:
                graph, scale = restore(trial, k), k
                break
    recogniser = None
    if not graph["objects"] and not (with_program or adaptive):
        # 本项目的符号画法都认不出时，从位号文字出发还原。
        from tag_objects import build

        tagged = build(raw)
        if tagged:
            graph, scale, recogniser = tagged, None, "tag"
            # 管段写回原笔文件，会话据此重算连接。
            raw["tagged"] = dict(lines=graph.pop("lines"))
            (directory / "raw-paths.json").write_text(
                json.dumps(raw, ensure_ascii=False) + "\n", encoding="utf-8"
            )
    if with_program or adaptive:
        from drawing_tools import Page
        from program_review import prepare
        from engineering import engineering_index
        from vision import save

        sheet = Page(raw)
        graph = prepare(sheet, graph, directory)
        save(directory / "engineering.json", engineering_index(sheet, graph))
    graph["source"] = {
        key: raw[key]
        for key in ("source", "page", "sha256", "width", "height", "units", "origin")
    }
    if scale:
        graph["source"]["scale"] = round(scale, 4)
    if recogniser:
        graph["source"]["recogniser"] = recogniser
    graph["profile"] = "actuator" if extended else "standard"
    graph["review"] = "待核" if raw["paths"] else "扫描页缺少矢量原笔，无法还原"
    (directory / "graph.json").write_text(
        json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    width, height = raw["width"], raw["height"]
    body = commands(sheet if adaptive else drawing, graph, [0, 0, width, height])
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
    parser.add_argument(
        "--with-program", action="store_true", help="复核阀口和附属构件，导出管线索引"
    )
    parser.add_argument(
        "--adaptive",
        action="store_true",
        help="按页识别设备轮廓，核查管口，包含程序复核",
    )
    parser.add_argument(
        "--ocr", action="store_true", help="使用本地 Tesseract 补读英文标注"
    )
    parser.add_argument(
        "--topology",
        action="store_true",
        help="含自适应识别，按管口、分支和箭头追踪页内路线",
    )
    args = parser.parse_args()
    args.adaptive = args.adaptive or args.topology
    if args.ocr and not args.adaptive:
        parser.error("--ocr 需要 --adaptive")
    if args.page < 1:
        parser.error("页码从 1 开始")
    graph = convert(
        args.pdf,
        args.page,
        args.out,
        args.profile,
        args.with_program,
        args.adaptive,
        args.ocr,
        args.topology,
    )
    print(json.dumps({k: len(graph[k]) for k in ("objects", "links", "delivery")}))


if __name__ == "__main__":
    main()
