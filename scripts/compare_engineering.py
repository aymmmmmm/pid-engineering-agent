"""比较同页独立程序输出与 DSH 正式图。可选原图参考在运行结束后读取。"""

import argparse
from pathlib import Path

from teacher_check import load, short


def route_key(row):
    return tuple(map(short, row["order"])), tuple(
        int(x.split("-")[-1]) for x in row["paths"]
    )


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
        linksUnchanged=all(
            start[k] == final[k] for k in ("links", "instrumentLinks", "auxiliaryLinks")
        ),
        fullPathsUnchanged=start["delivery"] == final["delivery"],
    )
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
