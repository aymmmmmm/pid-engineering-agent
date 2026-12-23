"""从同册隔离验证页，核实原页来源后才允许将前两阶段的记录交给验证页。"""

from pathlib import Path
import argparse
import pymupdf as fitz
from commit_raw import require
from vision import digest, read, save


def mask(source, n):
    with fitz.open(source) as doc, fitz.open() as target:
        require(1 <= n <= len(doc) and len(doc) > 2, "需要至少三页的项目图册")
        for i, (lo, hi) in enumerate([(0, n - 2), (n, len(doc) - 1)]):
            if lo <= hi:
                target.insert_pdf(doc, from_page=lo, to_page=hi, links=False)
            if i == 0:
                target.new_page()
        return target.tobytes(garbage=3, no_new_id=True)


def promote(source, n, session):
    """只交付知识版本和证据索引，不导入已识别的对象及走法。"""
    fingerprint = digest(mask(source, n))
    memory = read(session / "knowledge.json")
    config = read(session / "book.json")
    status = read(session / "dsh.json")
    require(
        config == status["project"]
        and status["finish"] == "completed"
        and status["submitted"]
        and not status.get("gatewayError"),
        "来源会话未正常结束",
    )
    require(
        memory["book"] == fingerprint
        and memory["history"]
        and config.get("sourceBook", config["book"]) == fingerprint,
        "来源必须是同一原册留出验证页后的运行",
    )
    require(
        config["target"] != n
        and all(
            e["page"] != n and e["target"] != n
            for r in memory["history"]
            for e in r["evidence"]
        ),
        "记录涉及验证页",
    )
    require(
        digest((session / "book.pdf").read_bytes()) == config["book"], "来源图册有变更"
    )
    if "prior" in config:
        prior = read(session / "prior.json")
        require(
            digest((session / "prior.json").read_bytes()) == config["prior"]
            and prior["book"] == fingerprint
            and prior["history"] == memory["history"][: len(prior["history"])],
            "继承记录不一致",
        )
    return dict(
        book=digest(source.read_bytes()),
        history=memory["history"],
        validation=n,
        previousBook=fingerprint,
        previousKnowledge=digest((session / "knowledge.json").read_bytes()),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("page", type=int)
    parser.add_argument("output", type=Path)
    parser.add_argument("--from-session", type=Path)
    args = parser.parse_args()
    require(not args.output.exists(), "输出文件已存在")
    if args.from_session:
        save(args.output, promote(args.source, args.page, args.from_session))
    else:
        args.output.write_bytes(mask(args.source, args.page))
