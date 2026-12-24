"""统计一批会话目录里被拒的调用和草稿操作，回答哪条判据拒得最多。

    python scripts/rejections.py 会话目录 [会话目录 ...] --out rejections.json

目录可以是单个会话，也可以是含多个会话的上级目录。只读 history.json。
给出 --top 时在终端列出拒绝次数最多的判据。
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rejections import EVIDENCE, summary  # noqa: E402


def sessions(roots):
    for root in roots:
        if (root / "history.json").exists():
            yield root
        else:
            yield from sorted(p.parent for p in root.rglob("history.json"))


def collect(roots):
    runs, merged = [], {}
    totals = Counter()
    for root in sessions(roots):
        history = json.loads((root / "history.json").read_text(encoding="utf-8"))
        s = summary(history)
        runs.append(
            dict(session=str(root), **{k: v for k, v in s.items() if k != "entries"})
        )
        for key in ("calls", "rejectedCalls", "rejectedOps", "repeatedUnchanged"):
            totals[key] += s[key]
        for r in s["reasons"]:
            row = merged.setdefault(
                r["reason"],
                dict(reason=r["reason"], kind=r["kind"], count=0, repeats=0, resolved=0)
                | dict(sessions=0, tools=set(), ops=set(), example=r["example"]),
            )
            for key in ("count", "repeats", "resolved"):
                row[key] += r[key]
            row["sessions"] += 1
            row["tools"].update(r["tools"])
            row["ops"].update(r["ops"])
    reasons = sorted(merged.values(), key=lambda r: (-r["count"], r["reason"]))
    for r in reasons:
        r["tools"], r["ops"] = sorted(r["tools"]), sorted(r["ops"])
    return dict(sessions=len(runs), totals=dict(totals), reasons=reasons, runs=runs)


def main():
    cli = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    cli.add_argument("roots", nargs="+", type=Path)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--top", type=int, default=15)
    args = cli.parse_args()
    report = collect(args.roots)
    if args.out:
        args.out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    t = report["totals"]
    print(
        f"{report['sessions']} 个会话，{t.get('calls', 0)} 次调用，"
        f"整次被拒 {t.get('rejectedCalls', 0)}，草稿单项被拒 {t.get('rejectedOps', 0)}，"
        f"原样重复提交 {t.get('repeatedUnchanged', 0)}"
    )
    for r in report["reasons"][: args.top]:
        mark = "*" if r["kind"] == EVIDENCE else " "
        print(
            f"{mark}{r['count']:4d} 次 {r['sessions']:3d} 个会话 "
            f"重复 {r['repeats']:3d} 后来通过 {r['resolved']:3d}  [{r['kind']}] {r['reason']}"
        )
    print("带 * 的是证据类：校验器对图上的内容说不。")


if __name__ == "__main__":
    main()
