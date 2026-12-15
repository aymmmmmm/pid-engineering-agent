"""判定阶段才读原图登记。按实际笔号、原始端点和方向核验，不调用装配器或程序候选库。"""

import sys
from math import dist
from pathlib import Path

from plant import paths, short
from raw_page import CASES, Source, by_id
from sheet import number, points
from vision import read, save


def signs(g):
    return [
        [short(o["peer"]), sorted(map(number, o["paths"])), o["tip"], o["fill"]]
        for o in g["objects"]
        if o["kind"] == "directionMark"
    ]


def leads(g):
    return [
        [short(e["src"]), short(e["dst"]), number(e["paths"][0])]
        for e in g.get("instrumentLinks", [])
        if len(e["paths"]) == 1 and not e["process"]
    ]


def line_contains(s, k, t):
    a, b = points(s.paths[k])
    return abs(dist(t, a) + dist(t, b) - dist(a, b)) < 0.01 and all(
        min(a[j], b[j]) - 0.02 <= t[j] <= max(a[j], b[j]) + 0.02 for j in (0, 1)
    )


def measured_ports(s, obj):
    # 独立核对保存的接点，两边的阀体端面必须确有原线端。只按实际 PDF 端点判断。
    x, y, b, c = obj["bbox"]
    faces = [(x, (y + c) / 2), (b, (y + c) / 2)]
    ids = []
    for p in obj["ports"]:
        k = number(p["source"])
        if (
            min(dist(t, p["point"]) for t in points(s.paths[k])) > 0.02
            or min(dist(t, p["point"]) for t in faces) > 0.02
        ):
            return None
        ids.append(k)
    return sorted(ids)


def verify_valve(s, o, row):
    k, body, word, lines = row
    if not o or o["kind"] != "valve" or sorted(map(number, o["paths"])) != body:
        return False
    if list(map(number, o["words"])) != [word] or measured_ports(s, o) != lines:
        return False
    x, y, b, c = o["bbox"]
    return (
        all(
            any(
                max(
                    dist(p, q)
                    for p, q in zip(sorted(points(s.paths[i])), [(u, y), (u, c)])
                )
                < 0.02
                for i in body
                if len(points(s.paths[i])) == 2
            )
            for u in (x, b)
        )
        and o["actuator"] in [s.paths[i]["bbox"] for i in body]
        and s.words[word]["text"] == "M"
    )


def inlet(s, o, ref):
    if not o:
        return False
    body, words, line = ref
    if (
        o.get("role") != "in"
        or list(map(number, o["paths"])) != [body]
        or sorted(map(number, o["captionIds"])) != words
    ):
        return False
    if len(o["ports"]) != 1 or number(o["ports"][0]["source"]) != line:
        return False
    return dist(o["ports"][0]["point"], max(points(s.paths[body]))) < 0.02 and o[
        "name"
    ] == " ".join(s.words[i]["text"] for i in words)


def valid_path(s, r, ref, objs):
    order, strokes = ref
    if (
        not r["directed"]
        or list(map(short, r["order"])) != order
        or list(map(number, r["paths"])) != strokes
    ):
        return False
    a, v, b = [objs[k] for k in order]
    first, second = r["points"]
    left, right = sorted(p["point"] for p in v["ports"])
    expected = [a["ports"][0]["point"], left, right, b["ports"][0]["point"]]
    if [first[0], first[-1], second[0], second[-1]] != expected or b.get(
        "role"
    ) != "out":
        return False
    segments = [(p, q) for part in r["points"] for p, q in zip(part, part[1:])]
    return len(segments) == len(strokes) and all(
        line_contains(s, k, p) and line_contains(s, k, q) and dist(p, q) > 0.5
        for (p, q), k in zip(segments, strokes)
    )


def inspect(s, g, initial, ref):
    obj = by_id(g)
    old = by_id(initial)
    unchanged = [k for k, v in old.items() if obj.get(k) == v]
    marker = signs(g)
    wire = leads(g)
    good_marks = [m for m in marker if m in ref["triangles"]]
    good_wires = [m for m in wire if m in ref["wires"]]
    assert len(set(m[0] for m in good_marks)) == len(good_marks)
    assert len(set(m[0] for m in good_wires)) == len(good_wires)
    result = dict(
        markers=good_marks,
        wires=good_wires,
        wrongMarkers=[m for m in marker if m not in good_marks],
        wrongWires=[m for m in wire if m not in good_wires],
        changed=sorted(set(old) - set(unchanged)),
        total=len(g["objects"]),
        drawn=paths(g),
    )
    if s.name == "P401":
        assert g["delivery"] == initial["delivery"] and g["links"] == initial["links"]
        result.update(routes=paths(g), wrongRoutes=[])
        return result
    valves = [r[0] for r in ref["valves"] if verify_valve(s, obj.get(r[0]), r)]
    entry = inlet(s, obj.get("E1"), ref["terminal"])
    good = [
        order
        for order, strokes in ref["routes"]
        if entry
        and order[1] in valves
        and any(valid_path(s, r, [order, strokes], obj) for r in g["delivery"])
    ]
    result.update(
        inlet=entry,
        valves=valves,
        routes=good,
        wrongRoutes=[r for r in paths(g) if r not in good],
        invalidPorts=[
            k
            for k, o in obj.items()
            if o["kind"] == "valve" and measured_ports(s, o) is None
        ],
    )
    return result


def run(root, output, stages):
    ref = read(output / "参考.json")
    allcases = {}
    requests = {}
    uses = 0
    for case in CASES:
        s = Source(case[:4])
        initial = s.start(case)
        record = {"起点": inspect(s, initial, initial, ref)}
        g = initial
        for stage in ["初查", *stages]:
            folder = root / stage / case
            if not folder.exists():
                continue
            calls = read(folder / "calls.json")
            for i, c in enumerate(calls):
                h = c["request"]
                stored = read(output / "响应" / (h + ".json"))
                assert (
                    stored["model"] == "dsv41"
                    and stored["usage"]["total_tokens"] == c["tokens"]
                )
                requests[h] = c["tokens"]
                uses += 1
                assert (folder / f"{i:02d}.png").is_file()
            if stage == "初查":
                record[stage] = calls[0]["answer"]
                continue
            actions = read(folder / "events.json")
            for j, e in enumerate(actions, 1):
                after = read(folder / f"step-{j}.json")
                if e.get("committed"):
                    assert after == read(folder / f"draft-{e['start']}.json")
                    assert e["decision"]["decision"] == "keep"
                else:
                    assert after == g
                g = after
            assert read(folder / "final.json") == g
            summary = inspect(s, g, initial, ref)
            reported = calls[-1]["answer"].get("routes", [])
            summary.update(
                calls=len(calls),
                kept=sum(bool(e.get("committed")) for e in actions),
                withdrawn=sum(
                    "decision" in e and not e.get("committed") for e in actions
                ),
                parseErrors=sum("error" in c for c in calls),
                claim=reported,
                unproved=[r for r in reported if r not in summary["routes"]],
            )
            record[stage] = summary
            print(
                case,
                stage,
                len(summary["markers"]),
                len(summary["wires"]),
                summary.get("valves"),
                "入口",
                summary.get("inlet"),
                "路线",
                len(summary["routes"]),
                "虚报",
                len(summary["unproved"]),
                "变更",
                summary["changed"],
                "保留",
                summary["kept"],
                "撤回",
                summary["withdrawn"],
            )
        allcases[case] = record
    allcases["请求"] = dict(
        calls=uses, unique=len(requests), tokens=sum(requests.values())
    )
    print(allcases["请求"])
    save(root / "核验.json", allcases)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:])
