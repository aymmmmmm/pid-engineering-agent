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
    if kind == "glyphSpan":
        evidence = tuple(
            sorted(
                (short(a), int(t.split("-")[-1]))
                for a, t in zip(o["anchors"], o["touch"])
            )
        )
        words = tuple(sorted(int(w.split("-")[-1]) for w in o["words"]))
        return kind, evidence, pens, words, o["topology"], o["process"]
    if kind == "directionMark":
        return kind, short(o["peer"]), pens, o["tip"], o["fill"]
    if "nodes" in o:
        return kind, tuple(sorted(map(short, o["nodes"]))), pens
    if kind == "instrumentLead":
        return kind, tuple(sorted((short(o["instrument"]), short(o["peer"])))), pens
    return kind, short(o["peer"]) if o.get("peer") else "", pens


def expected(ref):
    for a, b, pens, words, left, right in ref.get("spans", []):
        yield (
            "glyphSpan",
            tuple(sorted([(a, left), (b, right)])),
            ids(pens),
            ids(words),
            "unverified",
            False,
        )
    for owner, spec, tip, fill in ref.get("marks", []):
        yield "directionMark", owner, ids(spec), tip, fill
    for owner, pen in ref.get("divider", {}).items():
        yield "divider", owner, (pen,)
    for kind, owner, spec in ref.get("parts", []):
        yield kind, owner, ids(spec)
    for kind, a, b, spec in ref.get("links", []):
        yield kind, tuple(sorted([a, b])), ids(spec)


def raw_proposals(history, initial, resumed=None):
    """回放已校验的动作，只保留最后还在正式图中的自主试改。"""
    blocked = set()

    def exclude(values):
        for form in values["forms"]:
            blocked.update(form[4])
        for op in values["choices"].values():
            blocked.update(ids(op["pens"]) if "pens" in op else op["body"])

    exclude(initial)
    if resumed is not None:
        exclude(resumed)
    raw = set()
    grouped = set()
    prior_measure = False
    revisions = [{}]
    pending = {}
    for step, row in enumerate(history):
        name, args, result = row["tool"], row["args"], row["result"]
        if isinstance(result, dict) and "rejected" in result:
            continue
        if name in ("survey", "revisit") or (name == "zoom" and args.get("raw")):
            raw.update(map(int, result["pens"]))
        elif name in ("inspect", "zoom"):
            for spec in result["pens"]:
                grouped.update(ids(spec))
        elif name == "measure":
            prior_measure = True
            exclude(result)
        elif name in ("draft", "try_measured") and result["draft"]:
            pending = {}
            if name == "draft":
                for op, outcome in zip(args["ops"], result["results"]):
                    if outcome != "试装" or op["kind"] != "glyphSpan":
                        continue
                    pens = ids(op["pens"])
                    ends = tuple(sorted(op["ends"]))
                    isolated = (
                        not prior_measure
                        and set(pens) <= raw
                        and grouped.isdisjoint(pens)
                    )
                    pending[(ends, pens)] = dict(
                        step=step, beforeMeasure=not prior_measure, ungrouped=isolated
                    )
        elif name == "decide":
            if args["choice"] == "commit":
                revisions.append({**revisions[-1], **pending})
            elif args["choice"] == "undo":
                revisions.pop()
            pending = {}
    return {key: v for key, v in revisions[-1].items() if blocked.isdisjoint(key[1])}


def verify_handoff(previous, root):
    for name in ("raw-paths.json", "source.png", "start.json"):
        prior = "final.json" if name == "start.json" else name
        if (previous / prior).read_bytes() != (root / name).read_bytes():
            raise ValueError(f"续跑来源不符 {name}")


def initial_graph(root):
    start = load(root / "start.json")
    if load(root / "dsh.json").get("programReview"):
        return dict(load(root / "program.json")["initial"], source=start["source"])
    return start


def measure_start(root, original=None):
    from pid_mcp import Workspace

    desk = Workspace(root)
    try:
        if original is not None:
            from drawing_tools import Desk

            desk.d = Desk(desk.s, original)
        values, _ = desk.action("measure", dict(why="离线复算初始候选"))
        return json.loads(json.dumps(values))
    finally:
        desk.image.close()


def check_report(submission, graph):
    """独立从正式图重建预期清单，检查提交中是否有遗漏、多报或端点错配。"""
    objects = {o["id"]: o for o in graph["objects"]}
    actual = {}
    for o in objects.values():
        if o["kind"] != "glyphSpan":
            continue
        name = short(o["id"])
        actual[name] = dict(
            id=name,
            ends=list(map(short, o["anchors"])),
            tags=[objects[key].get("tag", "") for key in o["anchors"]],
            topology=o["topology"],
            **{
                field: [int(i.split("-")[-1]) for i in o[source]]
                for field, source in (
                    ("pens", "paths"),
                    ("words", "words"),
                    ("touch", "touch"),
                )
            },
        )
    reported = submission["formal"]["spans"]
    if len(reported) != len(actual) or {s["id"]: s for s in reported} != actual:
        raise ValueError("提交的圆圈段清单与正式对象不符")
    represented = {s for entries in submission["reviews"].values() for s in entries}
    if represented != {":".join([k, *o["ends"]]) for k, o in actual.items()}:
        raise ValueError("逐区意见与正式段及端点不符")
    routes = [list(map(short, r["order"])) for r in graph["delivery"]]
    terminals = {r["order"][-1] for r in graph["delivery"]}
    gaps = [
        short(k)
        for k, o in objects.items()
        if (o.get("role") == "out" and k not in terminals)
        or (o["kind"] in ("valve", "meter") and len(o["ports"]) != 2)
    ]
    if sorted(submission["openEnds"]) != sorted(gaps) or sorted(
        submission["routes"]
    ) != sorted(routes):
        raise ValueError("提交的未贯通端点或路线与正式图不符")


def check_spans(root, ref, g, additions, hits, previous=None):
    from verify_dsh import verify

    first = previous or root
    inherited = set()
    continuation = {}
    resumed = None
    if previous:
        verify_handoff(previous, root)
        continuation["previousReplay"] = verify(previous)
        inherited = {short(o["id"]) for o in load(root / "start.json")["objects"]}
        resumed = measure_start(root)

    initial_bytes = (first / "start.json").read_bytes()
    original = None
    if load(first / "dsh.json").get("programReview"):
        original = initial_graph(first)
        initial_bytes = (
            json.dumps(original, ensure_ascii=False, indent=2) + "\n"
        ).encode()
        program_objects = load(first / "start.json")["objects"]
        inherited.update(short(o["id"]) for o in program_objects)
        base_ids = {o["id"] for o in original["objects"]}
        program_facts = {fact(o) for o in program_objects if o["id"] not in base_ids}
        expected_facts = set(expected(ref))
        before = program_facts & expected_facts
        continuation["programVerified"] = len(before)
        continuation["agentGained"] = len(hits - before)
        continuation["agentLost"] = len(before - hits)
    if hashlib.sha256(initial_bytes).hexdigest() != ref["initialHash"]:
        raise ValueError("起始工程图与冻结版本不同")
    replay = verify(root)
    if load(root / "dsh.json").get("reviewProtocol"):
        check_report(load(root / "submitted.json"), g)
    if measure_start(first, original) != ref["initialChoices"]:
        raise ValueError("初始候选与冻结记录不符")
    history = load(root / "history.json")
    proposals = raw_proposals(history, ref["initialChoices"], resumed)
    edges = g["links"] + g["instrumentLinks"] + g["auxiliaryLinks"]
    outside = {}
    for k, f in additions.items():
        if f[0] != "glyphSpan" or f not in hits:
            continue
        pair = tuple(a for a, _ in f[1])
        if any(
            {short(e["src"]), short(e["dst"])} == set(pair)
            or k in [short(e["src"]), short(e["dst"])]
            or not set(f[2]).isdisjoint(int(v.split("-")[-1]) for v in e["paths"])
            for e in edges
        ):
            raise ValueError("几何段被用作直接连接")
        if k not in inherited and (pair, f[2]) in proposals:
            outside[k] = proposals[pair, f[2]]
    return dict(
        **continuation,
        replay=replay,
        outsideChoices=outside,
        rawOnly=sum(v["ungrouped"] for v in outside.values()),
    )


def score(root, reference, previous=None):
    status = load(root / "dsh.json")
    start = initial_graph(previous or root)
    g = load(root / "final.json")
    (ref,) = [
        r for r in load(reference).values() if r["sha256"] == g["source"]["sha256"]
    ]
    if previous and not ref.get("spans"):
        raise ValueError("续跑核验需要冻结起始图、候选和几何段")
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
        **(
            check_spans(root, ref, g, additions, hits, previous)
            if ref.get("spans")
            else {}
        ),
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
    p.add_argument(
        "--previous",
        type=Path,
        help="从该会话的正式图续跑，累计核对工程结果，候选外新增只计算本次",
    )
    args = p.parse_args()
    result = score(args.root, args.reference, args.previous)
    with args.out.open("x") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print({k: v for k, v in result.items() if k not in ("matches", "missed")})
