"""离线验证 dsv41 工具请求、模型所见视图与逐步工程图。不启动模型或加载教师资料。"""

import argparse
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from commit_raw import require
from dsh_transport import MODEL
from formal_review import PROTOCOL
from pid_mcp import Workspace, image_tokens
from vision import digest, read, save


def verify_program(root, session):
    from drawing_tools import rebuild_all
    from plant import Drawing
    from program_review import review

    raw = session.s.raw
    drawing = Drawing(
        raw, extended=any(w["text"] == "M" for w in session.s.words.values())
    )
    base = rebuild_all(session.s, drawing.full["objects"])
    final, attempts = review(session.s, base)
    source = {k: raw[k] for k in ("sha256", "page", "width", "height")}
    require(
        read(root / "program.json") == dict(initial=base, attempts=attempts),
        "程序复核记录与原图重算不符",
    )
    require(session.start == dict(final, source=source), "Agent 起点与程序复核结果不符")


def verify(root):
    status = read(root / "dsh.json")
    history = read(root / "history.json")
    calls = read(root / "requests.json")
    if status.get("stepwise"):
        allowed = set(status["availableTools"])
        require(
            "explore" not in allowed and all(r["tool"] in allowed for r in history),
            "逐段调查调用了未开放工具",
        )
        for r in history:
            if r["tool"] == "draft":
                for op, res in zip(r["args"]["ops"], r["result"].get("results", [])):
                    if res == "试装" and op.get("kind") == "journey":
                        require(
                            bool(op.get("trail")) and "choice" not in op,
                            "逐段模式不允许使用自动路线序号",
                        )
    require(
        status["submitted"]
        and not status.get("error")
        and not status["gatewayError"]
        and status["finish"] != "error",
        "DSH 未正常完成",
    )
    require(len(calls) == status["requests"] <= status["budget"], "请求记录不完整")
    last_image = None
    sent = set()
    idx = 0
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in ("raw-paths.json", "source.png", "start.json"):
            shutil.copyfile(root / name, work / name)
        require(status.get("reviewProtocol") in (None, PROTOCOL), "不支持的验收协议")
        if "project" in status:
            require(status["project"] == read(root / "book.json"), "图册输入变化")
            for name in ["book.json", "book.pdf"] + (
                ["prior.json"] if "prior" in status["project"] else []
            ):
                shutil.copyfile(root / name, work / name)
        session = Workspace(
            work,
            strict=status.get("reviewProtocol") == PROTOCOL,
            show_delta=status.get("portEvidence", False),
            legacy=not status.get("runtimeFixes"),
        )
        if session.s.raw.get("independentStart"):
            require(
                not status.get("programReview")
                and not any(
                    session.start.get(k)
                    for k in ("objects", "links", "routes", "delivery")
                ),
                "空图会话包含已有工程结果",
            )
        if status.get("programReview"):
            verify_program(root, session)
        for step, row in enumerate(calls):
            response = read(root / f"reply-{step:02}.json")
            require(
                row["step"] == step
                and row["model"] == response["model"] == MODEL
                and response["usage"] == row["usage"],
                "响应身份、用量或顺序不符",
            )
            require(row["image"] == last_image, "没有发送最近一次工具视图")
            if row["image"]:
                require(
                    image_tokens(row) > 0,
                    "图片无法对应 MCP 视图或未被模型计入",
                )
                sent.add(row["image"])
            actions = response["choices"][0]["message"].get("tool_calls") or []
            require(
                [a["function"]["name"] for a in actions] == row["tools"], "工具请求不符"
            )
            save(work / "requests.json", calls[: step + 1])
            for action in actions:
                record = history[idx]
                fn = action["function"]
                arguments = json.loads(fn["arguments"])
                require(
                    fn["name"] == "mcp__pid__" + record["tool"]
                    and arguments
                    == {k: v for k, v in record["args"].items() if k in arguments}
                    and all(
                        k in arguments
                        or (k == "offset" and v == 0)
                        or (record["tool"] == "zoom" and k == "raw" and v is True)
                        or (
                            record["tool"] == "raw_outlines"
                            and k == "linear_only"
                            and v is False
                        )
                        or (record["tool"] == "trace" and k == "target" and v == "*")
                        or (
                            record["tool"] == "survey" and k == "min_length" and v == 12
                        )
                        for k, v in record["args"].items()
                    ),
                    "模型参数与工具执行不符",
                )
                session.call(record["tool"], record["args"])
                require(
                    record == json.loads(json.dumps(session.history[-1])),
                    f"操作 {idx} 回放不符",
                )
                if record.get("image"):
                    require(
                        digest((root / record["file"]).read_bytes()) == record["image"],
                        "保存图片不符",
                    )
                    last_image = record["image"]
                idx += 1
        session.image.close()
        if "project" in status:
            require(
                read(root / "knowledge.json") == read(work / "knowledge.json"),
                "项目知识与操作回放不符",
            )
        if "heldOut" in status.get("project", {}):
            from project_learning import STUDY_TOOLS

            require(
                set(status["availableTools"]) == STUDY_TOOLS
                and idx == len(history)
                and history[-1]["tool"] == "seal"
                and read(work / "submitted.json") == read(root / "submitted.json"),
                "学习记录不完整",
            )
            hidden = status["project"]["heldOut"]
            require(
                all(
                    ref["page"] != hidden and ref["tool"] == "plate"
                    for item in session.book.memory["history"]
                    for ref in item["evidence"]
                ),
                "引用留出页",
            )
            return dict(
                requests=len(calls),
                actions=idx,
                distinctImages=len(sent),
                rules=len(session.book.current()),
            )
        require(
            idx == len(history) and session.d.finished and not session.missing(),
            "缺少提交或复核范围不全",
        )
        if (root / "engineering.json").exists() or status.get("engineeringIndex"):
            require(
                (work / "engineering.json").read_bytes()
                == (root / "engineering.json").read_bytes(),
                "工程对象和管线索引与回放不符",
            )
        for name in (
            "final.json",
            "submitted.json",
            "report.json",
            "final.svg",
            "final.png",
        ):
            require(
                (work / name).read_bytes() == (root / name).read_bytes(),
                name + " 与回放不符",
            )
    return dict(
        requests=len(calls),
        actions=idx,
        distinctImages=len(sent),
        tokens=sum(c["usage"]["total_tokens"] for c in calls),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    print(verify(p.parse_args().root))
