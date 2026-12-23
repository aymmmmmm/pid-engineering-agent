"""运行单页 DSH 工程图 Agent，仅启用本地 P&ID MCP。"""

import argparse
import os
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

from agent import prepare_page
from dsh_transport import MODEL, Gateway
from formal_review import PROTOCOL
from pid_mcp import TOOLS, Workspace
from vision import digest, read, save

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent / "skills/pid-review/SKILL.md"


def start_session(out, s, g, goal, budget, timeout, stepwise=False):
    out = out.resolve()
    source = {k: s.raw[k] for k in ("sha256", "page", "width", "height")}
    save(out / "start.json", dict(g, source=source))
    w = Workspace(out)
    w.export()
    w.image.close()
    return run(out, goal, os.environ["PID_MODEL_URL"], budget, timeout, stepwise)


def config(out):
    return [
        dict(
            id="llm-deepseek",
            config=dict(
                models=[
                    dict(
                        id=MODEL,
                        name=MODEL,
                        # 密集图 36 轮可能在提交前就累积超过 6.5 万输入 token。
                        contextWindow=262144,
                        maxTokens=2400,
                        inputModalities=["text", "image"],
                    )
                ]
            ),
        ),
        *[
            dict(id=name, disabled=True)
            for name in (
                "persistent-bash",
                "persistent-pwsh",
                "tool-fs",
                "tool-working-directory",
                "mcp-resources",
            )
        ],
        dict(id="session-log-deepseek", config=dict(enabled=False)),
        dict(
            insert=[
                dict(
                    id="mcp-pid",
                    name="@deepseek-ai/dsh-mcp-client",
                    config=dict(
                        serverName="pid",
                        transport="stdio",
                        command=sys.executable,
                        args=[str(HERE / "pid_mcp.py"), str(out)],
                        startupTimeoutMs=30000,
                        toolCallTimeoutMs=90000,
                        failOnStartupError=True,
                        reconnect=dict(enabled=False),
                    ),
                )
            ]
        ),
    ]


def run(out, goal, url, budget, timeout, stepwise=False):
    from deepseek_harness import DeepSeekHarness

    skill = SKILL.read_text()
    prompt = goal + "\n" + skill.split("---", 2)[-1].strip()
    log = dict(
        reviewProtocol=PROTOCOL,
        engineeringIndex=True,
        portEvidence=True,
        programReview=(out / "program.json").exists(),
        sdk=version("deepseek-harness-sdk"),
        runtime=version("deepseek-harness-runtime-bin"),
        mcp=version("mcp"),
        model=MODEL,
        skill=SKILL.parent.name,
        skillSha256=digest(skill.encode()),
        goal=goal,
        budget=budget,
    )
    available = TOOLS
    if stepwise:
        available = TOOLS.intersection(
            {
                "advance",
                "mouths",
                "navigate",
                "overview",
                "gallery",
                "dissect",
                "divide",
                "draft",
                "decide",
                "inspect",
                "measure",
                "trace",
                "submit",
                "zoom",
                "ink_view",
                "read_area",
                "inspect_object",
            }
        )
        prompt = (
            goal
            + "\n"
            + skill.split("---", 2)[-1].split("<!-- full-toolset -->")[0].strip()
        )
        prompt += """
逐段调查时不提供完整路线。用 mouths 查询任意已有对象或已读轮廓的外接管。失败时选 backtrack 的完整数组替换走法，previousExits 是已抵达的出口。分支选择只追加 next 的键，优先沿工艺主管到有去向文字的接续框，勿将标注引线当出口。按每个 stops 中的顺序和数量判读，两个紧贴阀分别填 valve，矩形表体内有 M 填 meter。exit 非空后用 journey。
只使用图中设备旁 localLabels 或 text 已核实的位号，不要拼写说明文字。试装部分通过先决定保存或放弃，失败的保留原 trail 再 correct。连续失败时必须换方法。选择重组时换成保留的主体笔号。若泵壳不闭合，按局部原图用 divide 拆分原笔或 ink_view 核实泵号、外接管后用 ink_body。切勿重复同一试装。提交前要完成分区 inspect、trace、measure。
"""
    log.update(stepwise=stepwise, availableTools=sorted(available))
    gw = Gateway(out, url, available, budget, timeout)
    try:
        with tempfile.TemporaryDirectory(prefix="pid-dsh-") as work, gw:
            base = Path(work)
            cwd = base / "empty"
            cwd.mkdir()
            patch = base / "patch.json"
            save(patch, config(out))
            with DeepSeekHarness(
                dsh_home=str(base / "home"),
                cwd=str(cwd),
                runtime_cwd=str(cwd),
                profile="sdk-minimal",
                patches=(str(patch),),
                provider="deepseek-official",
                base_url=gw.base,
                api_key=gw.key,
                model=MODEL,
                max_tokens=2400,
                initialize_timeout_seconds=45,
                request_timeout_seconds=timeout,
            ) as harness:
                result = harness.start_session().run(prompt)
                log["finish"] = result.finish_reason
    except Exception as exc:
        log["error"] = type(exc).__name__
        raise
    finally:
        log.update(
            gatewayError=gw.error,
            requests=len(gw.log),
            submitted=(out / "submitted.json").exists(),
        )
        save(out / "dsh.json", log)
        print(log, flush=True)
    if not log["submitted"] or gw.error or log.get("finish") == "error":
        raise RuntimeError("DSH 未完成有效提交或模型调用失败，详见 dsh.json")
    return read(out / "report.json")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("pdf", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--empty", action="store_true", help="从零对象、零连接开始独立选笔")
    p.add_argument("--start", type=Path, help="从同一 PDF 的正式图继续独立复查")
    p.add_argument("--page", type=int, default=1)
    p.add_argument(
        "--goal",
        default="自主核查工程对象、分支、错接与漏接，修复有原图依据的错误，保留证据不足的端点。独立调查时用未分组的原笔自行发现并修复缺失，之后再核对工具候选，验收整页。",
    )
    p.add_argument("--budget", type=int, default=24)
    p.add_argument("--timeout", type=int, default=480)
    p.add_argument(
        "--stepwise", action="store_true", help="只提供逐段调查工具，不提供整条路线搜索"
    )
    p.add_argument("--live", action="store_true")
    p.add_argument(
        "--with-program",
        action="store_true",
        help="先做可复算的几何复核，再由 DSH 独立审查",
    )
    p.add_argument(
        "--adaptive",
        action="store_true",
        help="按页识别设备轮廓，核查管口，包含程序复核",
    )
    p.add_argument("--ocr", action="store_true", help="使用本地 Tesseract 补读英文标注")
    p.add_argument(
        "--topology",
        action="store_true",
        help="含自适应识别，按管口、分支和箭头追踪页内路线",
    )
    args = p.parse_args()
    args.adaptive = args.adaptive or args.topology
    if args.ocr and not args.adaptive:
        p.error("--ocr 需要 --adaptive")
    if (
        min(args.page, args.timeout, args.budget) < 1
        or not args.live
        or not os.getenv("PID_MODEL_URL")
    ):
        p.error("页码、轮数和超时须为正，需显式 --live 并配置已授权的 PID_MODEL_URL")
    if args.empty and (args.start or args.with_program):
        p.error("--empty 不能与已有工程图或程序复核并用")
    if args.start and args.with_program:
        p.error("从正式图复查时不能重新执行程序复核")
    out = args.out.resolve()
    out.mkdir(exist_ok=False, parents=True)
    s, desk = prepare_page(
        args.pdf.resolve(strict=True),
        args.page,
        out,
        start=args.start,
        adaptive=args.adaptive,
        ocr=args.ocr,
        topology=args.topology,
        empty=args.empty,
    )
    g = desk.g
    if not args.empty and not args.start and (args.with_program or args.adaptive):
        from program_review import prepare

        g = prepare(s, g, out)
    start_session(out, s, g, args.goal, args.budget, args.timeout, args.stepwise)


if __name__ == "__main__":
    main()
