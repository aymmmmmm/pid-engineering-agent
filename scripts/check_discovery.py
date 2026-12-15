"""独立读取冻结抽样、对照工具、整图保护和模型首答，不给在线 Agent 提供答案。"""

import argparse
import sys
from itertools import combinations, product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent import snapshot
from commit_raw import require
from discovery import GOAL, Review
from drawing_tools import Page, rebuild_all
from graph_view import intersects
from pen_review import (
    assemble,
    check_body,
    contact,
    divider,
    endpoints,
    expand,
    occupied,
    runs,
)
from plant import paths, short
from raw_page import by_id
from sheet import number
from vision import digest, read, save


def identity(kind, ends, ids):
    return (kind, tuple(sorted(ends)), tuple(sorted(ids)))


def fact(o):
    ends = o["nodes"] if o["kind"] == "dash" else [o["peer"]]
    return identity(o["kind"], map(short, ends), map(number, o["paths"]))


def enumerate_geometry(s, g):
    """从同一组未占用笔枚举兼容对象、单段和一次折转的组合。"""
    items = by_id(g)
    used = occupied(g)
    free = {k: p for k, p in s.paths.items() if k not in used}
    results = set()
    for name, o in items.items():
        if o["kind"] not in ("instrument", "basin", "tank"):
            continue
        kind = "panel" if o["kind"] == "instrument" else "internal"
        near = [i for i, p in free.items() if intersects(p["bbox"], o["bbox"])]
        for i in near:
            if divider(s, o, free[i]):
                results.add(identity("divider", [name], [i]))
        for a, b in combinations(near, 2):
            try:
                check_body(kind, o, [free[a], free[b]])
                results.add(identity(kind, [name], [a, b]))
            except ValueError:
                pass
    groups = [ids for ids in runs(s) if len(ids) >= 3 and set(ids) <= free.keys()]
    for ids in groups + [a + b for a, b in combinations(groups, 2)]:
        try:
            tips = endpoints([free[i] for i in ids])
        except ValueError:
            continue
        owners = [[k for k, o in items.items() if contact(s, o, z)] for z in tips]
        for a, b in product(*owners):
            if a != b and "instrument" in (items[a]["kind"], items[b]["kind"]):
                results.add(identity("dash", [a, b], ids))
    return results


def compact(f):
    kind, owners, pens = f
    return [kind, list(owners), list(pens)]


def check(root, page, source, run, budget):
    for line in (root / "freeze.sha256").read_text().splitlines():
        sha, path = line.split()
        require(digest((root / path).read_bytes()) == sha, "冻结资料已变化")
    lock = read(root / "lock" / f"{page}.json")
    reference = read(root / "lock/ref.json")
    s = Page(read(source / "raw-paths.json"))
    g = lock["original"]
    require(
        g == read(run / "start.json") == read(source / "final.json"),
        "起始图与锁定版本不一致",
    )
    new = read(run / "final.json")
    require(
        new["source"] == g["source"]
        and new["objects"][: len(g["objects"])] == g["objects"],
        "已有对象、归属、管口或来源改变",
    )
    for k in ["links", "routes", "delivery"]:
        require(new[k] == g[k], "工艺追踪改变")
    require(
        all(new[k] == v for k, v in rebuild_all(s, new["objects"]).items()),
        "无法复算最终图",
    )
    calls = read(run / "calls.json")
    history = read(run / "history.json")
    require(
        len(calls) == len(history)
        and all(r["action"] == c["answer"] for r, c in zip(history, calls)),
        "原答不一致",
    )
    report = read(run / "report.json")
    session = Review(s, g, GOAL)
    for i, (call, action) in enumerate(zip(calls, history)):
        require(
            call["step"] == i
            and action["box"] == session.box
            and action["before"] == snapshot(session.current),
            "操作前状态不符",
        )
        require(
            call["visual"] or (not session.pending and not session.draft and i > 0),
            "缺少分区或草稿视图",
        )
        session.prompt(budget - i)
        try:
            session.last = session.act(call["answer"])
        except (KeyError, ValueError, TypeError, IndexError) as e:
            session.last = dict(rejected=str(e))
        require(
            session.last == action["result"]
            and action["after"] == snapshot(session.current)
            and action["formal"] == snapshot(session.g),
            "操作重放不符",
        )
        require(not session.submission or i == len(calls) - 1, "提交后仍有调用")
    require(
        session.g["objects"] == new["objects"]
        and session.submission == report["model"]
        and report["reviews"] == {str(k): v for k, v in session.reviews.items()}
        and session.trace == report["trace"]
        and session.open_items == report["proposed"],
        "复查或正式图不符",
    )
    hits = set()
    for row in calls[0]["answer"].get("findings", []):
        info = row.get("kind", "") + row.get("shape", "")
        for kind, terms in [
            ("dash", ["虚线"]),
            ("panel", ["方框", "方形外框"]),
            ("internal", ["隔板", "挡板"]),
        ]:
            if any(t in info for t in terms):
                hits.add((kind, tuple(sorted(row["ends"]))))
    prior = {k for a in lock["proposals"].values() for k in a.get("body", [])}
    auto = enumerate_geometry(s, g)
    truth = {identity(k, ends, expand(ids)) for k, ends, ids in reference[page]}
    predictions = set()
    for obj in new["objects"][len(g["objects"]) :]:
        f = fact(obj)
        require(f not in predictions, "重复新增")
        predictions.add(f)
        require(
            assemble(
                s,
                g,
                dict(
                    kind=f[0],
                    ends=[short(n) for n in obj.get("nodes", [obj.get("peer")])],
                    pens=",".join(map(str, f[2])),
                ),
                s.paths.keys(),
            )["objects"][-1]
            == obj,
            "原笔与新增对象不一致",
        )
    outside = {f for f in predictions & truth if not prior.intersection(f[2])}
    identified = {f for f in truth if f[:2] in hits}
    for pid, a, b, _ in reference["negative"]:
        if pid == page:
            require(
                not any({a, b} == set(f[1]) for f in predictions)
                and not any(a in route and b in route for route in paths(new)),
                "反例误接",
            )
    groups = dict(
        registered=truth,
        blindEndpoints=identified,
        geometry=auto,
        geometryUnknown=auto - truth,
        retained=predictions,
        unregistered=predictions - truth,
        outsidePrior=outside,
        blindRetained=identified & outside,
        assisted=outside - identified,
        unique=(identified & outside) - auto,
        missing=truth - predictions,
    )
    return dict(
        counts={k: len(v) for k, v in groups.items()},
        routes=paths(new),
        cases={k: [compact(f) for f in sorted(v)] for k, v in groups.items()},
        decisions=len(calls),
        firstCount=len(calls[0]["answer"].get("findings", [])),
        negatives=[
            x
            for x in reference["negative"]
            if x[0] == page
            and any(
                set(y.get("ends", [])) == set(x[1:3])
                for y in calls[0]["answer"].get("findings", [])
            )
        ],
        tokens=sum(r["tokens"] for r in calls),
        rejected=[
            r
            for entry in history
            if entry["action"].get("tool") == "draft"
            and isinstance(entry["result"], list)
            for r in entry["result"]
            if r[1].startswith("拒绝")
        ],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "page", "source", "run"):
        p.add_argument(key, type=str if key == "page" else Path)
    p.add_argument("--budget", type=int, default=24)
    args = p.parse_args()
    report = check(**vars(args))
    save(args.run / "score.json", report)
    print(report["counts"])
