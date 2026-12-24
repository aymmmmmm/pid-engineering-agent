"""逐页生成转换结果的指纹表，并比较两张表，用于改动前后的回归。

    python scripts/fingerprint.py run 图纸目录 --out before.tsv
    python scripts/fingerprint.py run 图纸目录 --out after.tsv --src 另一份代码的 src 目录
    python scripts/fingerprint.py diff before.tsv after.tsv

run 对每个 PDF 的每一页按所选模式转换，一页一行。diff 在任何一行不同时返回 1。
图纸只读，转换结果写入临时目录后丢弃，表中只留计数和摘要。
"""

import argparse
import contextlib
import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

MODES = {
    "default": {},
    "program": dict(with_program=True),
    "adaptive": dict(adaptive=True),
    "topology": dict(topology=True),
}
COLUMNS = [
    "sha256",
    "file",
    "page",
    "mode",
    "objects",
    "links",
    "routes",
    "delivery",
    "kinds",
    "objectsDigest",
    "linksDigest",
    "deliveryDigest",
    "graphDigest",
    "error",
]
COUNTS = ["objects", "links", "routes", "delivery"]


def digest(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def fingerprint(graph):
    """计数用于看量，四个摘要用于定位变化落在对象、连接、路线还是其他字段。"""
    kinds = Counter(o.get("kind", "") for o in graph["objects"])
    body = {k: v for k, v in graph.items() if k != "source"}
    return dict(
        objects=len(graph["objects"]),
        links=len(graph["links"]),
        routes=len(graph.get("routes", [])),
        delivery=len(graph["delivery"]),
        kinds=" ".join(f"{k}:{n}" for k, n in sorted(kinds.items())),
        objectsDigest=digest(
            sorted(
                (o["id"], o.get("kind"), o.get("tag"), o.get("name"), o.get("bbox"))
                for o in graph["objects"]
            )
        ),
        linksDigest=digest(
            sorted((x["src"], x["dst"], x["paths"]) for x in graph["links"])
        ),
        deliveryDigest=digest(
            sorted((x["order"], x["paths"]) for x in graph["delivery"])
        ),
        graphDigest=digest(body),
    )


def pages(pdf):
    import pymupdf

    with pymupdf.open(pdf) as doc:
        return doc.page_count


def revision(src):
    done = subprocess.run(
        ["git", "-C", str(src), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
    )
    return done.stdout.strip() or "unknown"


def run(args):
    src = (args.src or Path(__file__).resolve().parents[1] / "src").resolve()
    sys.path.insert(0, str(src))
    from convert import convert

    files = []
    for item in args.inputs:
        files.extend(sorted(item.rglob("*.pdf")) if item.is_dir() else [item])
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for pdf in files:
            sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
            for page in range(1, pages(pdf) + 1):
                for mode in args.mode:
                    row = dict(sha256=sha[:16], file=pdf.name, page=page, mode=mode)
                    out = Path(folder) / f"{sha[:16]}-{page}-{mode}"
                    try:
                        with contextlib.redirect_stdout(io.StringIO()):
                            graph = convert(pdf, page, out, **MODES[mode])
                        row.update(fingerprint(graph))
                    except Exception as error:  # 单页失败记入表中，不中断整批
                        row["error"] = f"{type(error).__name__}: {error}"[:200]
                    rows.append(row)
    total = dict(sha256="TOTAL", file=f"{len(files)} files", mode=revision(src))
    total.update({k: sum(r.get(k) or 0 for r in rows) for k in COUNTS})
    total["error"] = str(sum(bool(r.get("error")) for r in rows))
    with open(args.out, "w", newline="", encoding="utf-8") as handle:
        table = csv.DictWriter(handle, COLUMNS, delimiter="\t", restval="")
        table.writeheader()
        table.writerows(rows + [total])
    print(json.dumps({k: total[k] for k in ["file", "mode", *COUNTS, "error"]}))
    return 0


def read(file):
    with open(file, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    return {(r["sha256"], r["page"], r["mode"]): r for r in rows if r["sha256"] != "TOTAL"}


def diff(args):
    before, after = read(args.before), read(args.after)
    changed = 0
    for key in sorted(set(before) | set(after)):
        a, b = before.get(key), after.get(key)
        name = f"{(a or b)['file']} 第 {key[1]} 页 {key[2]}"
        if a is None or b is None:
            changed += 1
            print(f"{name}: 只在{'后' if a is None else '前'}一张表中")
            continue
        fields = [k for k in COLUMNS[4:] if a[k] != b[k]]
        if not fields:
            continue
        changed += 1
        shown = [f"{k} {a[k]}→{b[k]}" for k in fields if k in COUNTS + ["error"]]
        others = [k for k in fields if k not in COUNTS + ["error"]]
        print(f"{name}: " + "，".join(shown + ["变化 " + " ".join(others)] * bool(others)))
    print(f"共 {len(set(before) | set(after))} 行，{changed} 行不同")
    return 1 if changed else 0


def main():
    cli = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = cli.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run", help="生成指纹表")
    one.add_argument("inputs", nargs="+", type=Path, help="PDF 文件或目录")
    one.add_argument("--out", type=Path, required=True)
    one.add_argument("--mode", action="append", choices=list(MODES))
    one.add_argument("--src", type=Path, help="被测代码的 src 目录，默认为本仓库")
    two = sub.add_parser("diff", help="比较两张指纹表")
    two.add_argument("before", type=Path)
    two.add_argument("after", type=Path)
    args = cli.parse_args()
    if args.command == "run":
        args.mode = args.mode or ["default"]
        return run(args)
    return diff(args)


if __name__ == "__main__":
    sys.exit(main())
