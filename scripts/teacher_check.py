"""研发离线对照。输入教师登记和已结束的运行目录，输出到指定文件。"""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path


def load(path):
    return json.loads(path.read_bytes())


def short(key):
    return ("A" if key.startswith("aux-") else "E") + str(int(key.split("-")[-1]))


def ids(spec):
    result = []
    for part in spec.split(","):
        pair = part.split("-")
        result.extend(range(int(pair[0]), int(pair[-1]) + 1))
    return tuple(sorted(result))


def fact(o):
    kind = o["kind"]
    pens = tuple(sorted(int(k.split("-")[-1]) for k in o["paths"]))
    if kind == "directionMark":
        return kind, short(o["peer"]), pens, o["tip"], o["fill"]
    if "nodes" in o:
        return kind, tuple(sorted(map(short, o["nodes"]))), pens
    if kind == "instrumentLead":
        return kind, tuple(sorted((short(o["instrument"]), short(o["peer"])))), pens
    return kind, short(o["peer"]) if o.get("peer") else "", pens


def expected(ref):
    for owner, spec, tip, fill in ref.get("marks", []):
        yield "directionMark", owner, ids(spec), tip, fill
    for owner, pen in ref.get("divider", {}).items():
        yield "divider", owner, (pen,)
    for kind, owner, spec in ref.get("parts", []):
        yield kind, owner, ids(spec)
    for kind, a, b, spec in ref.get("links", []):
        yield kind, tuple(sorted([a, b])), ids(spec)


def score(root, reference):
    status = load(root / "dsh.json")
    start = load(root / "start.json")
    g = load(root / "final.json")
    (ref,) = [
        r for r in load(reference).values() if r["sha256"] == g["source"]["sha256"]
    ]
    if g["source"] != start["source"]:
        raise ValueError("起点与交付图来源不同")
    base = {short(o["id"]): o for o in start["objects"]}
    final = {short(o["id"]): o for o in g["objects"]}
    if len(final) != len(g["objects"]):
        raise ValueError("对象编号重复")
    changes = [k for k, v in base.items() if final.get(k) != v]
    additions = {k: fact(o) for k, o in final.items() if k not in base}
    truth = set(expected(ref))
    hits = truth.intersection(additions.values())
    routes = [list(map(short, r["order"])) for r in g["delivery"]]
    bad_ports = [
        k
        for k, ports in ref.get("ports", {}).items()
        if k not in final
        or sorted(int(p["source"].split("-")[-1]) for p in final[k]["ports"])
        != sorted(ports)
    ]
    forbidden = [
        pair
        for pair in ref.get("forbid", [])
        if any(set(pair) <= set(r) for r in routes)
        or any(
            {short(e["src"]), short(e["dst"])} == set(pair)
            for e in g["instrumentLinks"] + g["links"]
        )
    ]
    extra = {k: v for k, v in additions.items() if v not in truth}
    wrong = [k for k, v in extra.items() if any(set(v[2]) & set(e[2]) for e in truth)]
    return dict(
        referenceSha256=hashlib.sha256(reference.read_bytes()).hexdigest(),
        submitted=status["submitted"],
        finish=status.get("finish"),
        runtimeError=status.get("gatewayError") or status.get("error"),
        sample=len(truth),
        verified=len(hits),
        kinds=Counter(sorted(x[0] for x in hits)),
        matches={k: v for k, v in additions.items() if v in hits},
        missed=sorted(truth - hits, key=str),
        conflicts=wrong,
        unregistered={k: v for k, v in extra.items() if k not in wrong},
        changed=changes,
        badPorts=bad_ports,
        forbidden=forbidden,
        routes=routes,
        routeMatch=sorted(routes) == sorted(ref["routes"]),
        pathPreserved=all(start[k] == g[k] for k in ("delivery", "routes", "links")),
        unknown=ref.get("unknown", []),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("reference", type=Path)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    result = score(args.root, args.reference)
    with args.out.open("x") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print({k: v for k, v in result.items() if k not in ("matches", "missed")})
