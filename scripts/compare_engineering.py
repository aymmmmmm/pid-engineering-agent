"""比较同页独立程序输出与 DSH 正式图。可选原图参考在运行结束后读取。"""

import argparse
from pathlib import Path

from teacher_check import ids, load, short


def route_key(row):
    return tuple(map(short, row["order"])), tuple(
        int(x.split("-")[-1]) for x in row["paths"]
    )


def retained_edits(history):
    """统计实际保留的选笔操作。证据来自工具记录，正确性另按原图核对。"""
    raw = set()
    prior = set()
    versions = [[]]
    pending = []
    for step, row in enumerate(history, 1):
        if (
            step > 1
            and isinstance(history[step - 2]["result"], dict)
            and history[step - 2]["result"].get("corrections")
        ):
            prior.add("corrections")
        tool, args, result = row["tool"], row["args"], row["result"]
        if tool in (
            "measure",
            "audit_labels",
            "inspect",
            "try_measured",
            "part_map",
            "field_scan",
            "inspect_route",
            "gallery",
            "dissect",
            "navigate",
            "explore",
            "ink_sight",
            "ink_view",
            "line_map",
            "take_branch",
            "process_walk",
            "walk_line",
        ) or (tool == "zoom" and not args.get("raw")):
            prior.add(tool)
        if not isinstance(result, dict) or "rejected" in result:
            continue
        if tool in ("read_area", "survey", "revisit", "raw_outlines") or (
            tool == "zoom" and args.get("raw")
        ):
            raw.update(map(int, result["pens"]))
        elif tool in ("draft", "try_measured", "simulate_change") and result.get(
            "draft"
        ):
            pending = []
            if tool != "draft":
                continue
            for op, outcome in zip(args["ops"], result["results"], strict=True):
                if outcome != "试装" or op["kind"] not in (
                    "tap",
                    "motor",
                    "splice",
                    "create",
                    "build",
                    "identify",
                    "revise",
                    "route",
                    "branch",
                    "equip",
                    "discharge",
                    "connect",
                    "ink",
                    "ink_body",
                    "symbol",
                    "regroup",
                    "journey",
                ):
                    continue
                pens = (
                    set(ids(str(op["pens"])))
                    if op["kind"]
                    not in (
                        "identify",
                        "revise",
                        "route",
                        "branch",
                        "equip",
                        "discharge",
                        "connect",
                        "ink",
                        "ink_body",
                        "symbol",
                        "regroup",
                        "journey",
                    )
                    else set()
                )
                if op["kind"] == "symbol":
                    pens.update(op.get("pens", []))
                if op["kind"] == "ink_body":
                    pens.update([op["item"], op["out"]])
                if op["kind"] == "ink":
                    pens.update(op["axes"] + op["bodies"])
                if op["kind"] == "connect":
                    pens.update(op["lines"])
                if op["kind"] == "build":
                    for group in op.get("parts", {}).values():
                        pens.update(ids(str(group)))
                    pens.update(op[k] for k in ("in", "out") if type(op.get(k)) == int)
                pending.append(
                    dict(
                        step=step,
                        operation=op,
                        readAsRaw=bool(pens) and set(pens) <= raw,
                        priorHints=sorted(prior),
                    )
                )
        elif tool == "decide":
            if args["choice"] == "commit":
                versions.append(versions[-1] + pending)
            elif args["choice"] == "undo":
                versions.pop()
            pending = []
    return versions[-1]


def compare(program, session, reference=None):
    graph = load(program / "graph.json")
    start = load(session / "start.json")
    final = load(session / "final.json")
    keys = ("sha256", "page", "width", "height")
    if (
        any(graph["source"][k] != start["source"][k] for k in keys)
        or start["source"] != final["source"]
    ):
        raise ValueError("输入来源不一致")
    if any(graph.get(k) != v for k, v in start.items() if k != "source"):
        raise ValueError("独立程序交付图与 DSH 起点不一致")
    if load(program / "program.json") != load(session / "program.json"):
        raise ValueError("程序初始对象或操作记录不同")
    before, after = [{short(o["id"]): o for o in g["objects"]} for g in (start, final)]
    old, new = [sorted(map(route_key, g["delivery"])) for g in (start, final)]
    result = dict(
        added=sorted(after.keys() - before.keys()),
        removed=sorted(before.keys() - after.keys()),
        modified=sorted(
            k for k in before.keys() & after.keys() if before[k] != after[k]
        ),
        originalRoutes=old,
        finalRoutes=new,
        processLinksUnchanged=start["links"] == final["links"],
        auxiliaryLinksUnchanged=start["auxiliaryLinks"] == final["auxiliaryLinks"],
        measurementBranchesUnchanged=start.get("measurementBranches", [])
        == final.get("measurementBranches", []),
        linksUnchanged=all(
            start.get(k, []) == final.get(k, [])
            for k in (
                "links",
                "instrumentLinks",
                "auxiliaryLinks",
                "measurementBranches",
            )
        ),
        fullPathsUnchanged=start["delivery"] == final["delivery"],
    )
    if (session / "history.json").exists():
        result["retainedEdits"] = retained_edits(load(session / "history.json"))
    for label, folder, legs in (("program", program, old), ("agent", session, new)):
        idx = load(folder / "engineering.json")
        if (
            sorted((tuple(r["order"]), tuple(r["pens"])) for r in idx["delivery"])
            != legs
        ):
            raise ValueError("管线索引与工程图不一致")
        if reference:
            expect = sorted((tuple(o), tuple(p)) for o, p in reference["legs"])
            contacts = sorted(
                [a["valve"], a["outlet"], a["pen"], a["offsetY"]]
                for a in idx["actuatorContacts"]
            )
            result[label] = dict(
                routes=legs == expect,
                junctions=sorted(j["at"] for j in idx["junctions"])
                == sorted(reference["junctions"]),
                contacts=contacts == sorted(reference["blocked"])
                and all(not a["process"] for a in idx["actuatorContacts"]),
                openEnds=idx["openEnds"],
                portConflicts=idx["portConflicts"],
            )
    return result


if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", type=Path)
    parser.add_argument("session", type=Path)
    parser.add_argument(
        "--reference", type=Path, help="图号到分支、接触和路线的离线参考"
    )
    parser.add_argument("--sheet", help="离线参考中的图号")
    args = parser.parse_args()
    if bool(args.reference) != bool(args.sheet):
        parser.error("请同时提供参考文件和图号")
    ref = load(args.reference)[args.sheet] if args.reference else None
    print(
        json.dumps(
            compare(args.program, args.session, ref), ensure_ascii=False, indent=2
        )
    )
