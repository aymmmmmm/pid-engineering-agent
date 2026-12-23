"""在所选终点逆向查到首个分支，按同一原笔的反向重合检查正向选择。"""

from math import dist
from commit_raw import require
from corridor import axis, network
from ink_view import ink
from navigate import follow, initial, signed
from field_survey import montage
from runtime import union


def terminals(net):
    for k, i, sign, q in net.exits:
        if k not in net.frames:
            continue
        for j, a, b in net.runs:
            if axis(a, b) != i:
                continue
            for x, y in ((a, b), (b, a)):
                if dist(q, x) < net.e and sign * (x[i] - y[i]) > net.e:
                    yield k, initial(net, j, x, y), x


def options(net):
    result = {}
    for k, j, p in terminals(net):
        row = result.setdefault(k, dict(at=list(map(round, p)), reverse=[]))
        if j not in row["reverse"]:
            row["reverse"].append(j)
    return result


def reverse(net, k, choices):
    rows = options(net)
    require(type(k) is int and k in rows, "请选择接续框编号")
    require(
        isinstance(choices, list) and all(type(j) is int for j in choices),
        "choices 填沿途分支选择",
    )
    first = rows[k]["reverse"]
    require(len(first) == 1, "接续框有多个入口，须单独核实")
    path, moves = follow(net, first + choices, reverse=True)
    require(
        any(
            t == k and j == first[0] and dist(p, path[0][2]) < net.e
            for t, j, p in terminals(net)
        ),
        "反查首段未接到终点",
    )
    return path, moves


def trace(ws, args):
    net = network(ink(ws.s))
    k = args["terminal"]
    choices = args.get("choices", [])
    evidence = ws.book.current().get(args.get("basis")) if ws.book else None
    require(
        evidence and evidence["state"] in ("推断", "图例"),
        "请选择已记录且有效的终点或工艺线规则",
    )
    require(
        any(row["target"] == ws.book.conf["target"] for row in evidence["evidence"])
        or any(
            h["tool"] == "plate"
            and h["result"].get("page") == ws.book.conf["target"]
            and h.get("image") in ws.delivered()
            for h in ws.history
        ),
        "先用本页原图核对规则",
    )
    require(
        any(
            k in h["result"].get("terminals", {})
            or str(k) in h["result"].get("terminals", {})
            for h in ws.history
            if h["tool"] in ("patterns", "decide", "mouths")
        ),
        "请先查看已列出的接续框",
    )
    path, moves = reverse(net, k, choices)
    lines = [j for t, j, *_ in path if t == "line"]
    ws.ink_seen.update(lines)
    ws.ink_seen.update(abs(j) for j in moves)
    point = path[-1][-1]
    r = net.m.span * 0.033
    photos = {
        k: dict(box=union(net.m.box[z] for z in net.frames[k])),
        0: dict(box=[point[0] - r, point[1] - r, point[0] + r, point[1] + r]),
    }
    return dict(
        terminal=k,
        basis=evidence["name"],
        version=evidence["version"],
        rule=evidence["rule"],
        choices=choices,
        lines=lines,
        at=point,
        next={j: p[1] for j, p in moves.items()},
        guide="反查仅用于核对。0 为分叉处，choices 每次追加 next 键。现在从泵的 openPorts 选出口用 advance。",
    ), montage(ws.image, ws.s, list(photos), symbols=photos)


def selected(ws):
    if not ws.book:
        return
    for row in reversed(ws.history):
        if row["tool"] != "backtrace" or "terminal" not in row["result"]:
            continue
        r = row["result"]
        current = ws.book.current().get(r["basis"])
        require(
            current
            and current["version"] == r["version"]
            and current["state"] in ("图例", "推断"),
            "终点规则已修订或撤回，请重新反查",
        )
        if current:
            return {k: r[k] for k in ("terminal", "basis", "version", "choices")}
        break


def guide(ws, result):
    """只指示已查过的反向线段，不推测尚未调查的下一段。"""
    try:
        target = selected(ws)
    except ValueError as exc:
        result["conflict"] = str(exc)
        return
    if not target:
        return
    net = network(ink(ws.s))
    path, _ = reverse(net, target["terminal"], target["choices"])
    result["target"] = target
    for step in result["steps"]:
        if "rejected" in step:
            continue
        if step.get("exit"):
            if step["exit"] != target["terminal"]:
                step["conflict"] = "未到所选接续框，更改分支或重新反查"
            continue
        _, moves = follow(net, step["trail"])
        toward = [
            j
            for j, (a, b, _) in moves.items()
            if any(
                t == "line"
                and k == abs(j)
                and dist(q, a) < net.e
                and signed(k, p, q) == -j
                for t, k, p, q in path
            )
        ]
        if toward:
            step["toward"] = toward


def confirm(net, path, target):
    require(
        path[-1][1] == target["terminal"], "终点与反查规则不符，复核走法或重选接续框"
    )
    back, _ = reverse(net, target["terminal"], target["choices"])
    a = [(k, signed(k, x, y)) for t, k, x, y in path if t == "line"]
    b = [(k, -signed(k, x, y)) for t, k, x, y in back if t == "line"]
    require(b == a[::-1][: len(b)], "所选路线与逆查的管段或方向不符，重新选择分支")


def resume(ws, result, graph):
    """只提示已检查的前缀和终点。未提交的选择必须再次对照当前工程图。"""
    from project_book import pending_trials
    from navigate import open_ports

    rows = result["steps"]
    target = result.get("target")
    opened = open_ports(ws.s, graph, ws.ink_seen, ws.failed_routes)
    starts = {p for o in opened.values() for p in o["ports"]}
    history = [
        r
        for h in ws.history
        if h["tool"] == "advance"
        for r in h["result"].get("steps", [])
        if isinstance(r.get("trail"), list)
        and r["trail"]
        and type(r["trail"][0]) is int
    ]
    past = [r for r in history if r.get("exit") and r["trail"][0] in starts]
    trials = pending_trials(ws.s, graph, rows + past)
    result["ready"] = [
        r for r in trials if not target or r["exit"] == target["terminal"]
    ]
    if target:
        suggestions = []
        for h in ws.history + [dict(tool="advance", result=result)]:
            if h["tool"] != "advance" or h["result"].get("target") != target:
                continue
            for r in h["result"]["steps"]:
                for j in r.get("toward", []):
                    seq = r["trail"] + [j]
                    if (
                        seq[0] in starts
                        and seq not in suggestions
                        and not any(v["trail"] == seq and v.get("exit") for v in past)
                    ):
                        suggestions.append(seq)
        if suggestions:
            result["resume"] = suggestions[-8:]
