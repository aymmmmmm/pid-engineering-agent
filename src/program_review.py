"""不用模型，从同一版对象执行一次管口校正与几何候选试装，隔离输出以便对照。"""

import argparse
from pathlib import Path

from commit_raw import require
from drawing_tools import Page, edit, rebuild_all
from engineering import engineering_index, simulate_ports
from geometry_options import options
from graph_view import commands
from pen_review import assemble, expand
from vision import read, save
from span_solver import span_options


def review(s, g):
    stage = g
    attempts = []
    for key, face in s.ports(g).items():
        if not face["conflict"]:
            continue
        item = dict(kind="ports", id=key)
        try:
            stage = simulate_ports(s, stage, [key], "原笔校正")
            item["kept"] = True
        except ValueError as exc:
            item.update(kept=False, reason=str(exc))
        attempts.append(item)
    spans = list(span_options(s, stage))
    reserved = {i for op in spans for i in expand(op["pens"])}
    for op in [*options(s, stage, s.residual(stage)), *spans]:
        item = dict(op)
        try:
            if op["kind"] == "dash":
                require(
                    reserved.isdisjoint(expand(op["pens"])),
                    "间隙有圆圈字形，不能推断为仪表直连",
                )
            if "pens" in op:
                trial = assemble(s, stage, op, set(expand(op["pens"])))
            else:
                trial = edit(s, stage, [op], "几何候选")
            require(trial["objects"] != stage["objects"], "没有变化")
            trial["objects"][-1]["source"] = "程序"
            candidate = rebuild_all(s, trial["objects"])
            require(
                all(candidate[k] == stage[k] for k in ("delivery", "links", "routes")),
                "附属构件改变工艺连接",
            )
            stage = candidate
            item["kept"] = True
        except ValueError as exc:
            item.update(kept=False, reason=str(exc))
        attempts.append(item)
    if hasattr(s, "recognition"):
        from adaptive_lines import merge

        stage = rebuild_all(s, merge(s, stage, attempts))
        if s.raw["adaptive"].get("parts"):
            from part_graph import program_parts

            expanded = program_parts(s, stage)
            if len(expanded) > len(stage["objects"]):
                attempts.extend(
                    dict(kind=o["kind"], id=o["id"], kept=True)
                    for o in expanded[len(stage["objects"]) :]
                )
                stage = rebuild_all(s, expanded)
        from diagram_taps import annotate

        objects, additions = annotate(s, stage)
        if additions or objects != stage["objects"]:
            attempts.extend(
                dict(kind=o["kind"], id=o["id"], kept=True) for o in additions
            )
            stage = rebuild_all(s, objects + additions)
    return stage, attempts


def prepare(s, g, out):
    initial = rebuild_all(s, g["objects"])
    final, attempts = review(s, initial)
    if hasattr(s, "recognition"):
        save(out / "recognition.json", s.recognition)
    save(out / "program.json", dict(initial=initial, attempts=attempts))
    return final


def run(root, out):
    raw = read(root / "raw-paths.json")
    s = Page(raw)
    start = read(root / "start.json")
    require(
        all(
            start["source"][k] == raw[k] for k in ("sha256", "width", "height", "page")
        ),
        "起点与原图不符",
    )
    initial = rebuild_all(s, start["objects"])
    require(all(start[k] == v for k, v in initial.items()), "起点与重算不符")
    g, attempts = review(s, initial)
    out.mkdir(exist_ok=False, parents=True)
    save(out / "start.json", start)
    save(out / "attempts.json", attempts)
    save(out / "final.json", dict(g, source=start["source"], review="待核"))
    save(out / "engineering.json", engineering_index(s, g))
    body = commands(s, g, s.box)
    (out / "final.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s.box[2]} {s.box[3]}">{body}</svg>'
    )
    print(
        dict(
            attempts=len(attempts),
            kept=sum(a["kept"] for a in attempts),
            routes=len(g["delivery"]),
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="只读取 raw-paths.json 和 start.json")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.root, args.out)
