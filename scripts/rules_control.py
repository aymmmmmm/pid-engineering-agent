"""同工具无模型对照。按唯一标签、唯一可达接续框及唯一几何类别依次尝试，不读参考与模型输出。"""

import sys, json
from pathlib import Path
from PIL import Image
from drawing_tools import Page, rebuild_all
from process_walk import survey, inspect, branch, form, apply

root = Path(sys.argv[1])
n = sys.argv[2]
source = root / f"program-{n}"


def read(p):
    return json.loads(p.read_text())


s = Page(read(source / "raw-paths.json"))
import subprocess

out = root / f"rules-program-{n}"
out.mkdir(exist_ok=True)
subprocess.run(
    [
        "pdftocairo",
        "-png",
        "-r",
        "216",
        "-singlefile",
        "-f",
        "1",
        "-l",
        "1",
        str(root / f"p{n}.pdf"),
        str(out / "source"),
    ],
    check=True,
)
image = Image.open(out / "source.png")
g = rebuild_all(s, read(source / "graph.json")["objects"])
before = set(o["id"] for o in g["objects"])
from ink_control import run
from line_map import board, show
from mapped_route import apply as connect, fitting
from collections import deque

log = []
g = run(s, g, log)
from journey_control import run as follow_symbols

g = follow_symbols(s, g, log)
seen = set()
try:
    info, _ = show(s, image, seen)
except ValueError as e:
    log.append(dict(error=str(e)))
    info = dict(blocks={})
for k in info["blocks"]:
    m = board(s)
    queue = deque([([k], [])])
    accepted = []
    count = 0
    while queue and count < 10000:
        count += 1
        lines, via = queue.popleft()
        i = lines[-1]
        if i in info["frames"]:
            op = dict(kind="connect", lines=lines, via=via, tag=info["blocks"][k][0])
            try:
                candidate = connect(s, g, op, seen)
                accepted.append((op, candidate))
            except ValueError as e:
                log.append(dict(attempt=op, error=str(e)))
            continue
        for j, (a, b, t, pens) in m.joins[i].items():
            if j in lines or j not in seen:
                continue
            choice = (
                fitting(m, a, b, pens)
                if t == "faces"
                else {"bars": "joint", "break": "bridge", "X": "merge", "touch": None}[
                    t
                ]
            )
            queue.append((lines + [j], via + ([choice] if choice else [])))
    if len(accepted) == 1 and not queue:
        op, g = accepted[0]
        log.append(op)
    else:
        log.append(
            dict(start=k, possible=[o for o, _ in accepted], truncated=bool(queue))
        )
t = survey(s)
seen = set()
for k in inspect(s, image, 0, seen)[0]["roots"]:
    try:
        info, _ = inspect(s, image, k, seen)
        if len(info["text"]) != 1:
            raise ValueError("位号不唯一")
        opts = dict(info["exits"])
        for pen, arms in info["junction"].items():
            for side in arms:
                data, _ = branch(s, image, k, pen, side, seen)
                opts.update(data["exits"])
        op = dict(kind="equip", root=k, parts=info["parts"], tag=info["text"][0])
        if len(opts) == 1:
            op.update(
                kind="discharge",
                exit=next(iter(opts)),
                order=[r["item"] for r in info["stops"]],
                types=[
                    form(t.shapes[r["item"]], r["axis"], t.eps) for r in info["stops"]
                ],
            )
        g = apply(s, g, op, seen)
        log.append(op)
    except (ValueError, KeyError) as e:
        log.append(dict(root=k, error=str(e)))
from field_survey import atlas, identify
import re

items, _ = atlas(s)
actions = []
for k, row in items.items():
    labels = row["labels"]
    tagged = [q for q in labels if "rows" in q]
    if len(row["ends"]) == 1 and any(
        re.match(r"^(TO|FROM)\b", q["text"], re.I) for q in labels
    ):
        op = dict(item=k, type="terminal")
    elif len(tagged) == 1 and row["curves"]:
        op = dict(item=k, type="instrument", tag=tagged[0]["text"])
    elif (
        row["closed"]
        and row["curves"]
        and abs(row["box"][2] - row["box"][0] - (row["box"][3] - row["box"][1]))
        <= 0.02 * (row["box"][3] - row["box"][1])
    ):
        op = dict(item=k, type="instrument")
    else:
        continue
    try:
        obj = identify(s, g, op, items)
        g = rebuild_all(s, g["objects"] + [obj])
        actions.append((op, "accepted"))
    except ValueError as e:
        actions.append((op, str(e)))
log.extend(actions)
assert rebuild_all(s, g["objects"]) == g
g["executor"] = "同工具脚本"
(out / "graph.json").write_text(json.dumps(g, ensure_ascii=False, indent=2))
(out / "actions.json").write_text(json.dumps(log, ensure_ascii=False, indent=2))
print(
    root,
    n,
    len(log),
    len(set(o["id"] for o in g["objects"]) - before),
    len(g["links"]),
    len(g["delivery"]),
)
