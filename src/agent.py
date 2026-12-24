"""每次由模型选择一项操作。只接受白名单指令，不执行图纸中的文字命令。"""

import argparse
import json
import os
import subprocess
from pathlib import Path

from PIL import Image

from decision import Notebook
from drawing_tools import Desk, Page
from graph_view import commands, frame
from inspect_raw_pdf import export
from plant import Drawing, inventory, paths
from vision import Vision, digest, read, save


def dump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


class Client(Vision):
    def __init__(self, root, cache, live):
        self.root, self.cache, self.live = root, cache, live
        self.logs = []
        self.cache.mkdir(parents=True, exist_ok=True)

    def next(self, picture, prompt, step, visual):
        self.image = picture
        self.size = picture.size
        return self.ask(prompt, step=step, visual=visual)


def snapshot(g):
    return digest(dump(g).encode())


def run(desk, original, client, root, budget, goal):
    history = []
    observation = {"objects": inventory(desk.g, desk.s.box), "routes": paths(desk.g)}
    save(root / "start.json", desk.g)
    book = Notebook(goal)
    book.last = observation
    for i in range(budget):
        g = desk.current
        overlay = {"body": desk.overlay} if desk.overlay else None
        picture = frame(original, desk.s, g, desk.box, True, overlay)
        visual = not history or history[-1]["action"].get("tool") in {
            "zoom",
            "select",
            "draft",
            "residual",
            "commit",
            "undo",
            "discard",
        }
        a = client.next(picture, book.prompt(desk, budget - i), i, visual)
        try:
            observation = book.act(desk, a)
        except (KeyError, ValueError, TypeError, IndexError) as exc:
            observation = {"rejected": str(exc)}
            book.reject(a, str(exc))
        if desk.current is not g:
            save(root / f"step-{i}.json", desk.current)
        history.append(
            dict(
                action=a,
                result=observation,
                version=desk.version,
                before=snapshot(g),
                after=snapshot(desk.current),
            )
        )
        save(root / "history.json", history)
        if desk.finished:
            break
    report = dict(
        stop="submitted" if desk.finished else "budget",
        steps=len(history),
        version=desk.version,
        pendingDraft=desk.draft is not None,
        model=desk.submission,
        independent=desk.audit(),
        delivery=paths(desk.g),
    )
    save(root / "report.json", report)
    source = {
        k: desk.s.raw[k]
        for k in ("sha256", "page", "width", "height")
        if k in desk.s.raw
    }
    save(
        root / "final.json",
        dict(desk.g, source=source, review=report["independent"]["sheet"]),
    )
    _, _, w, h = desk.s.box
    svg = commands(desk.s, desk.g, desk.s.box)
    (root / "final.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">{svg}</svg>'
    )
    frame(original, desk.s, desk.g, desk.s.box, True).save(root / "final.png")
    return report


def prepare_page(
    pdf,
    page,
    root,
    start=None,
    *,
    adaptive=False,
    ocr=False,
    topology=False,
    empty=False,
):
    if adaptive or topology:
        from adaptive_input import extract

        raw = extract(pdf, page, root, ocr, topology)
        if not raw["paths"]:
            raise ValueError("扫描页没有可编辑的矢量原笔")
    else:
        raw = export(pdf, page, root)
    if empty:
        if start:
            raise ValueError("空图模式不能加载已有工程图")
        raw["independentStart"] = True
        save(root / "raw-paths.json", raw)
    s = Page(raw)
    if empty:
        g = {"objects": []}
    elif start:
        g = read(start)
        if any(
            g.get("source", {}).get(k) != raw[k]
            for k in ("sha256", "page", "width", "height")
        ):
            raise ValueError("工程图来源与PDF不符")
    else:
        g = Drawing(raw, extended=any(w["text"] == "M" for w in s.words.values())).full
    if not (adaptive or topology or empty) and (
        not g["objects"] or g.get("source", {}).get("recogniser") == "tag"
    ):
        # 本项目的符号画法都认不出时，从位号文字出发还原，管段随原笔保存供会话重算。
        from tag_objects import build

        tagged = build(raw)
        if tagged:
            raw["tagged"] = dict(lines=tagged.pop("lines"))
            save(root / "raw-paths.json", raw)
            s = Page(raw)
            if not start:
                g = tagged
    source_ids = {p["id"] for p in s.paths.values()}
    for obj in g["objects"]:
        if any(key not in source_ids for key in obj["paths"]):
            raise ValueError("起始图包含原图中不存在的笔号")
    desk = Desk(s, g)
    subprocess.run(
        [
            "pdftocairo",
            "-png",
            "-r",
            "216",
            "-singlefile",
            "-f",
            str(page),
            "-l",
            str(page),
            str(pdf),
            str(root / "source"),
        ],
        check=True,
    )
    return s, desk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--start", type=Path)
    parser.add_argument("--budget", type=int, default=24)
    parser.add_argument(
        "--goal",
        default="逐对象和管口对照原图，检查并修复整页工程对象与管线追踪，给出证据及待核项。",
    )
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--timeout", type=int, default=480)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if args.page < 1 or args.budget < 1:
        parser.error("页码和调用上限必须为正")
    if args.live and not os.environ.get("PID_MODEL_URL"):
        parser.error("实跑需要指定 PID_MODEL_URL")
    if not args.live and not args.cache:
        parser.error("请指定离线 --cache 或显式使用 --live")
    if args.live and (args.cache or args.timeout < 1):
        parser.error("DSH 实跑不能使用历史缓存，超时须为正数")
    root = args.out
    root.mkdir(exist_ok=False, parents=True)
    s, desk = prepare_page(args.pdf, args.page, root, args.start)
    if args.live:
        from run_dsh import start_session

        return start_session(root, s, desk.g, args.goal, args.budget, args.timeout)
    client = Client(root, args.cache, False)
    with Image.open(root / "source.png") as original:
        print(
            dump(run(desk, original, client, root, args.budget, args.goal)), flush=True
        )


if __name__ == "__main__":
    main()
