"""离线展开每一次模型请求和写入结果，不依赖服务。"""

import json
import sys
from pathlib import Path


def read(f):
    return json.loads(f.read_text())


def export(root, name, graph, verdict, summary, previous, ref):
    # 只在所有模型调用结束后，与此前现图的对象逐个对照。
    old = read(previous / "起点" / (name[:4] + "保护.json"))["objects"]
    ids = {x["id"] for x in graph["objects"]}
    gaps = {}
    for obj in old:
        if obj["id"] not in ids:
            gaps.setdefault(obj["kind"], []).append(obj["id"])
    pending = ["全页信号网络尚未核完"]
    if gaps:
        pending.append(
            "与已有现图相比缺少"
            + "、".join(
                f"{len(v)} 个" + {"instrument": "仪表", "power": "供电组件"}.get(k, k)
                for k, v in gaps.items()
            )
        )
    marks = name.startswith("P401")
    if not marks:
        remaining = [x for x in ref["wires"] if x not in summary["wires"]]
        if remaining:
            pending.append(f"尚缺 {len(remaining)} 条仪表短线")
    status = dict(
        sheet="待核",
        modelVerdict=verdict,
        remaining=pending,
        missingObjects=gaps,
        routeCheck="保留原路线" if marks else "核对原图端点与折线",
        result=summary,
    )
    dest = root / "交付" / (name + ".json")
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(
        json.dumps(dict(**graph, acceptance=status), ensure_ascii=False, indent=2)
        + "\n"
    )
    return dict(
        graph=str(dest.relative_to(root)),
        notice=f"整页待核。{'。'.join(pending)}。模型末次意见为“{verdict}”。",
    )


def build(root, evidence):
    report = read(root / "核验.json")
    payload = {}
    ref = read(evidence / "参考.json")
    for name, record in report.items():
        if name == "请求":
            continue
        rows = []
        metrics = []
        result = None
        for step, summary in record.items():
            folder = root / step / name
            if "routes" in summary:
                metrics.append(
                    [
                        step,
                        len(summary["markers"]),
                        len(summary["wires"]),
                        len(summary.get("valves", [])),
                        len(summary["routes"]),
                        len(summary["wrongRoutes"]),
                        len(summary.get("unproved", [])),
                    ]
                )
            if not (folder / "calls.json").exists():
                continue
            if (folder / "final.json").exists():
                verdict = read(folder / "calls.json")[-1]["answer"].get(
                    "verdict", "未给出"
                )
                result = (read(folder / "final.json"), verdict, summary)
            events = (
                read(folder / "events.json")
                if (folder / "events.json").exists()
                else []
            )
            for j, c in enumerate(read(folder / "calls.json")):
                event = next((e for e in events if e["start"] <= j <= e["end"]), None)
                info = ""
                if event:
                    info = "本次操作已写入" if event.get("committed") else "未改动"
                    if event.get("decision") and not event.get("committed"):
                        info = "模型撤回"
                src = str((folder / f"{j:02d}.png").relative_to(root))
                rows.append(
                    dict(
                        title=step + " · " + c["stage"],
                        src=src,
                        status=info,
                        answer=c["answer"],
                        prompt=c["prompt"],
                    )
                )
        release = export(
            root, name, *result, evidence.parent / "整页工程复查-20261215", ref
        )
        payload[name] = dict(rows=rows, metrics=metrics, **release)
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    (root / "index.html").write_text(
        Path(__file__).with_name("review.html").read_text().replace("/*DATA*/", data)
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]), Path(sys.argv[-1]))
