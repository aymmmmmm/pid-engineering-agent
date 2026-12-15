"""把拒绝操作的原始测距逐管列出，只让模型重提管口。"""

from commit_raw import apply
from engineer import Engineer, dump
from plant import PAGE, paths
from portdesk import receipt, table
from raw_page import Source
from vision import args, read, save


def retry(v, g, event):
    s = v.sheet
    box = event["box"]
    a = event["tries"][-1]["answer"]
    _, cross, measurements = table(s, box)
    lines = []
    for k, form, pts in cross:
        if form != "水平直线":
            continue
        measurements_for_line = []
        for i, entries in measurements:
            if i in a["body"]:
                measurements_for_line.append([i, next(d for j, d in entries if j == k)])
        lines.append(dict(line=k, ends=pts, distances=measurements_for_line))
    prompt = (
        "你提出的阀体 "
        + dump(a)
        + "。接管未通过原图核验。保留你自己选的阀体和文字不动，只复核接管。"
    )
    prompt += "逐管重算至各个竖笔中点的距离[竖笔,PDF距离] " + dump(lines)
    prompt += '。只有与左右端面中点距离不超过0.48的管可以填，M框和阀杆都不是介质端面。单端可以只有一根。请重新选定全部接管。返回 {"lines":[整数管号],"why":"逐管判断"} 或 {"skip":true}。'
    start = len(v.logs)
    ans = v.see(g, box, "被拒管口重测", prompt)
    row = dict(kind="valve", box=box, start=start, tries=[dict(answer=ans)])
    if ans.get("lines") and ans.get("why"):
        action = dict(a, lines=ans["lines"], why=ans["why"])
        try:
            draft = apply(s, g, box, action)
        except ValueError as err:
            row["tries"][0]["error"] = str(err)
        else:
            save(v.root / f"draft-{start}.json", draft)
            d = v.see(draft, box, "复测确认", receipt(s, "valve", action, g, draft))
            row["decision"] = d
            if d.get("decision") == "keep" and d.get("why"):
                row["committed"] = True
                g = draft
    row["end"] = len(v.logs) - 1
    return g, row


def run(opt):
    for folder in sorted((opt.root.parent / "量距").iterdir()):
        events = [
            e
            for e in read(folder / "events.json")
            if e["kind"] == "valve"
            and e["tries"][-1].get("error") == "接管未触及唯一介质端面"
        ]
        if not events:
            continue
        s = Source(folder.name[:4])
        g = read(folder / "final.json")
        v = Engineer(opt, s, folder.name[4:])
        records = []
        for e in events:
            g, r = retry(v, g, e)
            records.append(r)
            save(v.root / f"step-{len(records)}.json", g)
        save(v.root / "events.json", records)
        save(v.root / "final.json", g)
        v.see(
            g,
            PAGE,
            "复测后验收",
            "追踪器得到 "
            + dump(paths(g))
            + '。仅列有向输送的实际端点路线。返回 {"routes":[["起点ID","中间ID","终点ID"]],"remaining":["未解决事项"],"verdict":"通过或待核或不通过"}。',
        )


if __name__ == "__main__":
    run(args())
