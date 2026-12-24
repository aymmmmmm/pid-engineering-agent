"""从会话历史中整理被拒的调用和被拒的草稿操作。

只读 history.json 已有的内容，不改变模型看到的任何文字，旧会话也可以直接统计。
被拒原因按文字归并：编号、坐标和引号里的名称换成占位符后相同的算同一条判据。
"""

import json
import re
from collections import Counter

ACCEPTED = "试装"
# 归类只看拒绝文字。流程类是调用次序不对，参数类是写法不对，这两类与图上的证据无关。
KINDS = [
    ("内部错误", ("工具内部错误",)),
    ("不可用", ("未启用", "不可用", "未开放", "不提供")),
    (
        "流程",
        ("请先", "先查看", "先保留", "先处理", "已有草稿", "未决草稿", "没有草稿", "已提交")
        + ("无可撤销", "无追踪复查", "尚未", "需要先", "须先", "没有确认模型收到"),
    ),
    (
        "参数",
        ("缺少参数", "参数类型", "缺少 kind", "须为", "每批", "每次", "未知工具")
        + ("编号不存在", "请说明依据", "需要依据", "offset", "使用全页百分比"),
    ),
]
EVIDENCE = "证据"


def reason(text):
    """把一条拒绝文字归并成判据键。"""
    text = re.sub(r"[\"'“”‘’「」][^\"'“”‘’「」]{0,40}[\"'“”‘’「」]", "‹名›", str(text))
    text = re.sub(r"[A-Za-z]+-\d+(?:\.\d+)?", "‹号›", text)
    text = re.sub(r"-?\d+(?:\.\d+)?", "#", text)
    text = re.sub(r"(?:#[,，、 ]*){2,}", "#… ", text)
    return re.sub(r"\s+", " ", text).strip()[:120]


def kind(text):
    for name, marks in KINDS:
        if any(m in str(text) for m in marks):
            return name
    return EVIDENCE


def numbers(value):
    """操作里出现的全部整数编号，用来判断两次操作是否指向同一批原笔或对象。"""
    if type(value) is int:
        return {value}
    if isinstance(value, str) and re.fullmatch(r"[\d,\- ]+", value):
        # 笔号常写成 "3-5,9" 这样的字符串。
        found = set()
        for part in re.split(r"[, ]+", value.strip(", ")):
            lo, _, hi = part.partition("-")
            if lo.isdigit() and (hi.isdigit() or not hi):
                top = int(hi) if hi else int(lo)
                found.update(range(int(lo), min(top, int(lo) + 500) + 1))
        return found
    if isinstance(value, dict):
        return set().union(*(numbers(v) for k, v in value.items() if k != "why"), set())
    if isinstance(value, list):
        return set().union(*map(numbers, value), set())
    return set()


def canonical(args):
    return json.dumps(
        {k: v for k, v in args.items() if k != "why"}, ensure_ascii=False, sort_keys=True
    )


def entries(history):
    """每条被拒记录一行。整次调用被拒和草稿中单项被拒都计入。"""
    rows, seen = [], Counter()
    accepted = []
    for step, record in enumerate(history):
        tool, args, result = record["tool"], record.get("args") or {}, record["result"]
        ops = args.get("ops") if tool == "draft" else None
        ops = ops if isinstance(ops, list) else []
        if isinstance(result, dict) and "rejected" in result:
            same = canonical(args)
            seen[tool, same] += 1
            rows.append(
                dict(
                    step=step,
                    tool=tool,
                    op=None,
                    text=str(result["rejected"]),
                    repeat=seen[tool, same] - 1,
                    targets=sorted(numbers(args)),
                )
            )
            continue
        outcomes = result.get("results", []) if isinstance(result, dict) else []
        for op, outcome in zip(ops, outcomes):
            name = op.get("kind") if isinstance(op, dict) else None
            if outcome == ACCEPTED:
                accepted.append((step, name, numbers(op)))
                continue
            if not isinstance(outcome, str):
                continue
            same = canonical(op) if isinstance(op, dict) else str(op)
            seen["op", same] += 1
            rows.append(
                dict(
                    step=step,
                    tool=tool,
                    op=name,
                    text=outcome,
                    repeat=seen["op", same] - 1,
                    targets=sorted(numbers(op)),
                )
            )
    for row in rows:
        row["reason"] = reason(row["text"])
        row["kind"] = kind(row["text"])
        # 之后有同类操作在重叠的编号上试装成功，说明模型换了做法后被接受。
        row["resolvedLater"] = any(
            step > row["step"] and name == row["op"] and ids & set(row["targets"])
            for step, name, ids in accepted
        )
    return rows


def summary(history):
    rows = entries(history)
    calls = len(history)
    whole = [r for r in rows if r["op"] is None]
    streak = longest = 0
    rejected_steps = {r["step"] for r in whole}
    for step in range(calls):
        streak = streak + 1 if step in rejected_steps else 0
        longest = max(longest, streak)
    table = {}
    for r in rows:
        row = table.setdefault(
            r["reason"],
            dict(reason=r["reason"], kind=r["kind"], count=0, repeats=0, resolved=0)
            | dict(tools=set(), ops=set(), firstStep=r["step"], example=r["text"][:200]),
        )
        row["count"] += 1
        row["repeats"] += r["repeat"] > 0
        row["resolved"] += r["resolvedLater"]
        row["tools"].add(r["tool"])
        if r["op"]:
            row["ops"].add(r["op"])
    reasons = sorted(table.values(), key=lambda r: (-r["count"], r["reason"]))
    for r in reasons:
        r["tools"], r["ops"] = sorted(r["tools"]), sorted(r["ops"])
    by_kind = Counter(r["kind"] for r in rows)
    evidence = [r for r in rows if r["kind"] == EVIDENCE]
    return dict(
        calls=calls,
        rejectedCalls=len(whole),
        rejectedOps=len(rows) - len(whole),
        byKind=dict(sorted(by_kind.items())),
        # 证据类拒绝是校验器对图上内容说不。其中既没有重试成功、又重复提交的，最值得人工核对。
        evidence=dict(
            total=len(evidence),
            resolvedLater=sum(r["resolvedLater"] for r in evidence),
            repeatedUnchanged=sum(r["repeat"] > 0 for r in evidence),
        ),
        repeatedUnchanged=sum(r["repeat"] > 0 for r in rows),
        longestRejectedStreak=longest,
        reasons=reasons,
        entries=rows,
    )
