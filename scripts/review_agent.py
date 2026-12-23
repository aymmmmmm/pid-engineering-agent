"""为一次运行生成离线对照页。相邻目录中的原图和重绘保留在本地。"""

import argparse
import json
from pathlib import Path

LABELS = {
    "compare_views": "对照原图实例",
    "atlas": "浏览图册缩略图",
    "seal": "完成图册学习",
    "catalog": "检索图册",
    "plate": "查阅图册原页",
    "patterns": "比较重复结构",
    "learn": "记录或修订项目画法",
    "recall": "查阅已记录的画法",
    "advance": "核对不同管口的分支与沿途部件",
    "divide": "拆分单条原笔并查看线段与曲线",
    "dissect": "核对原笔分组、接点与同形符号",
    "navigate": "沿管笔核对分支和出口",
    "inspect_route": "核对自主选择的路线原图",
    "gallery": "核对重复轮廓和原笔",
    "explore": "核对从已建主体到出口的走法",
    "ink_sight": "核对指定直线上的轮廓与交点",
    "ink_view": "按原图选择轮廓和转向笔",
    "line_map": "查阅管笔、间隔与箭头",
    "take_branch": "选择主管方向并核对端点",
    "process_walk": "核实泵口、原管和沿线中断",
    "field_scan": "对照同页原图符号和外接线",
    "walk_line": "沿原笔查看端点与分支",
    "part_map": "核对闭合轮廓、接点和位号",
    "read_area": "查阅局部原笔与已接管段",
    "audit_labels": "核对同文标注归属",
    "inspect_object": "核对对象与管口",
    "inspect_junction": "核对管线分支",
    "trace_pipeline": "查阅管线和端点",
    "simulate_change": "试改阀口并比较上下游",
    "overview": "全页对照",
    "raw_outlines": "独立读取轮廓与局部文字",
    "measure": "测量及列出可核对的修改",
    "inspect": "分区核对",
    "try_measured": "按测量编号试改",
    "decide": "处理修改",
    "record": "登记待核对象",
    "survey": "目视调查",
    "revisit": "复查未归属圆圈字形",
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
    "mouths": "查看候选管口和相接原笔",
    "backtrace": "按项目知识从接续框逆向核对",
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

    history = read("history.json")
    report = read("report.json")
    rows = []
    if (folder / "dsh.json").exists():
        report["stop"] = "submitted" if report["submitted"] else "unfinished"
        if "heldOut" in read("dsh.json").get("project", {}):
            report["learning"] = (
                read("submitted.json") if (folder / "submitted.json").exists() else {}
            )
        sent = {row["image"] for row in read("requests.json") if row["image"]}
        image = "final.png"
        for i, h in enumerate(history):
            tool = h["tool"]
            action = h["args"]
            image = h.get("file", image)
            rejected = isinstance(h["result"], dict) and "rejected" in h["result"]
            label = LABELS.get(action.get("choice"), LABELS[tool])
            if "zone" in action:
                label += " " + action["zone"]
            if rejected:
                label += "（拒绝）"
            caption = (
                (
                    "工具返回图像，已发送给模型"
                    if h.get("image") in sent
                    else "工具返回图像，未确认送达"
                )
                if "file" in h
                else (
                    "本次返回文字，显示最近一次工具视图"
                    if image != "final.png"
                    else "本次返回文字，显示最终图"
                )
            )
            rows.append(
                dict(
                    label=f"{i + 1} · {label}",
                    image=image,
                    caption=caption,
                    action=action,
                    result=h["result"],
                    version=h["version"],
                )
            )
    else:
        calls = read("calls.json")
        for i, (call, h) in enumerate(zip(calls, history, strict=True)):
            tool = h["action"].get("tool")
            if i == 0 and "findings" in h["action"]:
                tool = "survey"
            reason = (
                h["result"].get("rejected") if isinstance(h["result"], dict) else None
            )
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
    network = (
        read("engineering.json") if (folder / "engineering.json").exists() else None
    )
    data = json.dumps(
        dict(rows=rows, report=report, network=network), ensure_ascii=False
    ).replace("<", "\\u003c")
    html = Path(__file__).with_name("review_agent.html").read_text()
    (folder / "index.html").write_text(html.replace("/*DATA*/", data))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    build(p.parse_args().folder)
