"""为一次运行生成离线对照页。相邻目录中的原图和重绘保留在本地。"""

import argparse
import json
from pathlib import Path

LABELS = {
    "record": "登记待核对象",
    "survey": "目视调查",
    "view1": "核对左上区",
    "view2": "核对右上区",
    "view3": "核对左下区",
    "view4": "核对右下区",
    "read": "局部测量",
    "keep": "保留",
    "drop": "放弃",
    "finish": "提交验收",
    "objects": "查看对象",
    "zoom": "局部对照",
    "strokes": "查看原笔",
    "forms": "检索主体",
    "ports": "核对管口",
    "residual": "检查未归属笔画",
    "trace": "追踪管线",
    "audit": "核对缺项",
    "select": "选择修改",
    "draft": "按笔号修改",
    "commit": "保留",
    "discard": "放弃",
    "undo": "撤销",
    "submit": "提交验收",
}


def build(folder):
    def read(f):
        return json.loads((folder / f).read_text())

    calls = read("calls.json")
    history = read("history.json")
    report = read("report.json")
    rows = []
    for i, (call, h) in enumerate(zip(calls, history, strict=True)):
        tool = h["action"].get("tool")
        if i == 0 and "findings" in h["action"]:
            tool = "survey"
        reason = h["result"].get("rejected") if isinstance(h["result"], dict) else None
        rows.append(
            dict(
                label=f"{i + 1} · "
                + LABELS.get(tool, "无效指令")
                + ("（拒绝）" if reason else ""),
                image=f"{i:02}.png",
                visual=call.get("visual", True),
                version=h["version"],
                action=h["action"],
                result=h["result"],
            )
        )
    data = json.dumps(dict(rows=rows, report=report), ensure_ascii=False).replace(
        "<", "\\u003c"
    )
    html = Path(__file__).with_name("review_agent.html").read_text()
    (folder / "index.html").write_text(html.replace("/*DATA*/", data))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    build(p.parse_args().folder)
