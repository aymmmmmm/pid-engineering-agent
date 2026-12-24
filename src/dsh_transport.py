"""在本机适配 DSH Messages 和 dsv41 Chat Completions，保留 MCP 返回的图像。"""

import base64
import gzip
import hashlib
import json
import secrets
import threading
import time
import urllib.error
from http.client import HTTPException
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from vision import NoRedirect, read, save

MODEL = "dsv41"
ATTEMPTS = 3


class Unusable(ValueError):
    """模型有答复但本轮无法执行，可带纠正提示重发。"""


class Transient(Unusable):
    """服务端或网络的暂时故障，原样重发。"""



def content(blocks):
    if isinstance(blocks, str):
        return blocks
    return "\n".join(b["text"] for b in blocks if b["type"] == "text")


def convert(body, tools, remaining):
    """工具结果在 Chat Completions 中分为原始文字和紧随其后的图片消息。"""
    messages = []
    if body.get("system"):
        messages.append(dict(role="system", content=content(body["system"])))
    pictures = []
    for msg in body["messages"]:
        parts = msg["content"]
        if isinstance(parts, str):
            messages.append(dict(role=msg["role"], content=parts))
            continue
        if msg["role"] == "assistant":
            calls = [
                dict(
                    id=b["id"],
                    type="function",
                    function=dict(
                        name=b["name"],
                        arguments=json.dumps(b["input"], ensure_ascii=False),
                    ),
                )
                for b in parts
                if b["type"] == "tool_use"
            ]
            reply = dict(role="assistant", content=content(parts))
            if calls:
                reply["tool_calls"] = calls
            messages.append(reply)
            continue
        for block in parts:
            if block["type"] == "tool_result":
                data = block["content"]
                messages.append(
                    dict(
                        role="tool",
                        tool_call_id=block["tool_use_id"],
                        content=content(data),
                    )
                )
                if isinstance(data, list):
                    for item in data:
                        if item["type"] == "image":
                            src = item["source"]
                            if src["type"] != "base64" or src["media_type"] not in (
                                "image/png",
                                "image/jpeg",
                            ):
                                raise ValueError("不支持的图像来源")
                            pictures.append((len(messages), src))
        if content(parts):
            messages.append(dict(role="user", content=content(parts)))
    # 仅保留最近一张工具视图，早期文字与会话决定仍保留。
    image_hash = None
    if pictures:
        at, src = pictures[-1]
        image_hash = hashlib.sha256(
            base64.b64decode(src["data"], validate=True)
        ).hexdigest()
        url = "data:" + src["media_type"] + ";base64," + src["data"]
        messages.insert(
            at,
            dict(
                role="user", content=[dict(type="image_url", image_url=dict(url=url))]
            ),
        )
    payload = dict(
        model=MODEL,
        messages=messages,
        temperature=0,
        max_tokens=2400,
        stream=False,
        thinking={"type": "disabled"},
        chat_template_kwargs=dict(enable_thinking=False, thinking=False),
    )
    if tools:
        available = {t["name"]: t for t in body.get("tools", []) if t["name"] in tools}
        if set(available) != tools:
            raise ValueError("DSH 未加载全部 P&ID MCP 工具")
        payload["tools"] = [
            dict(
                type="function",
                function=dict(
                    name=k,
                    description=t.get("description", ""),
                    parameters=t["input_schema"],
                ),
            )
            for k, t in available.items()
        ]
        payload["parallel_tool_calls"] = False
        payload["tool_choice"] = "auto"
        messages.append(
            dict(
                role="user",
                content=f"还可请求模型{remaining}次，预留路线复核和提交。直接调用一个工具，依据简写在why中，不另写分析。",
            )
        )
    return payload, image_hash


def events(reply, model):
    choice = reply["choices"][0]
    if reply["model"] != model:
        raise ValueError("模型不符")
    if choice["finish_reason"] == "length":
        raise Unusable("模型输出达到长度上限，本轮未执行工具")
    msg = choice["message"]
    usage = reply.get("usage") or {}
    start = dict(
        id="msg_" + secrets.token_hex(8),
        type="message",
        role="assistant",
        model=model,
        content=[],
        stop_reason=None,
        usage=dict(input_tokens=usage.get("prompt_tokens", 0), output_tokens=0),
    )
    yield "message_start", dict(message=start)
    index = 0
    if msg.get("content"):
        yield (
            "content_block_start",
            dict(index=index, content_block=dict(type="text", text="")),
        )
        yield (
            "content_block_delta",
            dict(index=index, delta=dict(type="text_delta", text=msg["content"])),
        )
        yield "content_block_stop", dict(index=index)
        index += 1
    calls = msg.get("tool_calls") or []
    for c in calls:
        f = c["function"]
        args = f["arguments"]
        try:
            parsed = json.loads(args)
        except (TypeError, ValueError) as exc:
            raise Unusable("工具参数不是合法 JSON") from exc
        if not isinstance(parsed, dict):
            raise Unusable("工具参数必须为对象")
        yield (
            "content_block_start",
            dict(
                index=index,
                content_block=dict(
                    type="tool_use", id=c["id"], name=f["name"], input={}
                ),
            ),
        )
        yield (
            "content_block_delta",
            dict(index=index, delta=dict(type="input_json_delta", partial_json=args)),
        )
        yield "content_block_stop", dict(index=index)
        index += 1
    yield (
        "message_delta",
        dict(
            delta=dict(
                stop_reason="tool_use" if calls else "end_turn", stop_sequence=None
            ),
            usage=dict(output_tokens=usage.get("completion_tokens", 0)),
        ),
    )
    yield "message_stop", {}


def repeated_call(history):
    """同一版重复读图、连续翻页或试改均失败时，暂停对应工具一轮。"""
    if len(history) < 2:
        return None
    prev, last = history[-2:]
    name = last["tool"]
    if name == prev["tool"] == "learn" and all(
        r["result"].get("rejected") for r in (prev, last)
    ):
        return "mcp__pid__learn"
    if (
        name == prev["tool"] == "advance"
        and prev["version"] == last["version"]
        and all(
            (
                any(t.get("previousExits") for t in r["result"].get("steps", []))
                or bool(r["result"].get("steps"))
                and all(
                    t.get("rejected") or t.get("blocked") for t in r["result"]["steps"]
                )
            )
            for r in (prev, last)
        )
    ):
        return "mcp__pid__advance"
    if (
        name == "draft"
        and prev["tool"] == name
        and prev["version"] == last["version"]
        and not any(r["result"].get("draft") for r in (prev, last))
    ):
        return "mcp__pid__draft"
    if (
        name
        not in {
            "ink_view",
            "ink_sight",
            "zoom",
            "survey",
            "inspect",
            "revisit",
            "field_scan",
            "walk_line",
        }
        or prev["tool"] != name
        or prev["version"] != last["version"]
    ):
        return None

    # 翻页时参数不同，连续读完整个密集分区仍可能挤掉修改与验收所需的上下文。
    def window(row):
        rect = row["args"].get("rect")
        return (
            row["args"].get("zone"),
            tuple(rect) if isinstance(rect, list) else None,
        )

    # 没有 zone 的工具按 rect 判断是否同一窗口，查看不同位置不算重复翻页。
    if (
        name in ("survey", "field_scan", "zoom", "ink_view", "gallery")
        and len(history) >= 3
        and window(last) != (None, None)
        and all(
            row["tool"] == name
            and row["version"] == last["version"]
            and window(row) == window(last)
            for row in history[-3:]
        )
    ):
        return "mcp__pid__" + name

    def viewport(row):
        return {k: v for k, v in row["args"].items() if k not in ("why", "raw")}

    if viewport(prev) == viewport(last):
        return "mcp__pid__" + name


class Gateway:
    def __init__(self, root, url, names, budget, seconds):
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            raise ValueError("需要完整模型服务地址")
        self.url = url
        self.root = root
        self.key = secrets.token_hex(32)
        self.tools = {"mcp__pid__" + n for n in names}
        self.budget = budget
        self.deadline = time.monotonic() + seconds
        self.log = []
        self.retries = []
        self.pause = 2.0
        self.error = None
        self.lock = threading.Lock()

    def closing(self):
        """提交已保存后的收尾答复在本机生成，不占请求次数，也不受上限影响。"""
        reply = dict(
            model=MODEL,
            choices=[
                dict(
                    finish_reason="stop",
                    message=dict(
                        role="assistant",
                        content="工程图提交已保存，未核实内容按提交记录保留待核。",
                    ),
                )
            ],
        )
        return list(events(reply, MODEL))

    def ask(self, raw, timeout):
        req = urllib.request.Request(
            self.url, data=raw, headers={"Content-Type": "application/json"}
        )
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        )
        with opener.open(req, timeout=timeout) as r:
            return json.load(r)

    def forward(self, body):
        if (self.root / "submitted.json").exists():
            return self.closing()
        left = self.budget - len(self.log)
        timeout = self.deadline - time.monotonic()
        if left <= 0 or timeout <= 0:
            raise RuntimeError("模型请求次数或用时已达上限")
        tools = self.tools.copy()
        state = self.root / "state.json"
        history = read(self.root / "history.json") if state.exists() else []
        reading = "mcp__pid__seal" in self.tools
        if tools and state.exists() and not reading:
            check = read(state)
            zones = check["zonesToInspect"]
            pending = check["pendingDraft"]
            trace = check["traceRequired"]
            measure = check["measureRequired"]
            reserve = len(zones) + int(trace) + int(measure) + int(pending) + 2
            if pending:
                # 保留草稿会使全部分区、追踪和测量失效，按最坏情况预留，保证还能提交。
                reserve = 4 + 1 + int("measureRequired" in check) + 1 + 2
            repeated = repeated_call(history)
            if repeated and left > reserve + 2:
                tools = tools - {repeated}
            study = "mcp__pid__catalog" in self.tools
            if study and left > reserve + 3 and history and not pending:
                last = history[-1]
                if (
                    last["tool"] == "advance"
                    and last["result"].get("ready")
                    and "mcp__pid__draft" in tools
                ):
                    tools &= {
                        "mcp__pid__draft",
                        "mcp__pid__dissect",
                        "mcp__pid__backtrace",
                        "mcp__pid__learn",
                    }
            if left <= (reserve + 2 if study else 9):
                tools = tools - {
                    "mcp__pid__draft",
                    "mcp__pid__try_measured",
                    "mcp__pid__simulate_change",
                }
                if not pending:
                    tools = tools - {"mcp__pid__decide"}
            if left <= reserve + (1 if study else 4):
                required = (
                    {"decide"}
                    if pending
                    else ({"inspect"} if zones else set())
                    | ({"trace"} if trace else set())
                    | ({"measure"} if measure else set())
                )
                tools = {"mcp__pid__" + name for name in (required or {"submit"})}
        if tools and history and "mcp__pid__catalog" in tools:
            if len(history) >= 2 and all(
                t["tool"] == "learn" and t["result"].get("rejected")
                for t in history[-2:]
            ):
                tools.discard("mcp__pid__learn")
            # 重复读同一范围时，保留对照、回查和其他取证工具。
            for name in ("plate", "atlas", "zoom"):
                recent = [t for t in history[-6:] if t["tool"] == name]
                keys = [
                    (
                        h.get("args", {}).get("page"),
                        h.get("args", {}).get("start"),
                        tuple(h.get("args", {}).get("rect", [])),
                    )
                    for h in recent
                ]
                if len(recent) >= 4 or (len(keys) > 1 and len(set(keys)) < len(keys)):
                    tools.discard("mcp__pid__" + name)
        if reading and tools:
            saved = read(self.root / "knowledge.json")["history"]
            if not saved:
                tools.discard("mcp__pid__seal")
                if left <= 9 and (left <= 3 or "mcp__pid__learn" in tools):
                    tools = {"mcp__pid__learn"}
            elif left <= 3:
                tools = {"mcp__pid__seal"}
        if not history and "mcp__pid__catalog" in tools:
            tools = {"mcp__pid__catalog"}
        payload, image = convert(body, tools, left)
        if (self.root / "submitted.json").exists():
            payload["messages"].append(
                dict(
                    role="user",
                    content="工程图提交已保存。工具已关闭。只返回一句非空中文说明提交状态和待核内容。",
                )
            )
        expected = next(
            (row["image"] for row in reversed(history) if row.get("image")), None
        )
        if image != expected:
            raise ValueError("DSH 传来的视图与最近一次 MCP 视图不一致，已停止发送")
        if tools and reading:
            payload["messages"][-1]["content"] = (
                f"仅学习，剩余 {left} 次。当前目标是不同工艺页上可复用的泵与管路。图像是主要证据，不必等文字层。直接调用一个工具。看图后及时 learn，每项 rule 限120字，steps 只能选 plate，图例无正式原文时改推断。留两次请求 seal 和结束。无文字目录优先用 atlas 从 nearbyAtlas 看附近页。"
            )
        if tools and state.exists() and not reading:
            payload["messages"][-1]["content"] += (
                f" 提交前需复核整区{zones}，草稿待处理={pending}，需重新追踪={trace}，需重新测量={measure}。未归属圆圈数 {check['freeMarks']}，含义待查。"
            )
            if (
                history
                and history[-1]["tool"] == "submit"
                and history[-1]["result"]
                .get("rejected", "")
                .startswith("证据不足，不能通过")
            ):
                payload["messages"][-1]["content"] += (
                    " 上次整页通过被拒。acceptedScope 仅针对已检查的构件，不能代表整页。请检查 sheet 和 limits，仍有未核实内容时按待核提交，保留核实过的 reviews、routes 和 openEnds。"
                )
            if (
                history
                and isinstance(history[-1]["result"], dict)
                and history[-1]["result"].get("corrections")
                and not pending
                and "mcp__pid__draft" in tools
            ):
                payload["messages"][-1]["content"] += (
                    " 泵体不完整请用 dissect 查笔并重组，若有 expand 请核对扩展组。试装未保留。先按 corrections 核对对象类别、部件、位号和管口，若有 trail 应用 correct 修正 types（含 bridge），泵体规则无当前实例时改用已阅完整原笔或 expand，能纠正时立即提交不同的 draft。不要重复同一组笔。"
                )
                if any(
                    op.get("kind") == "ink"
                    for op in history[-1]["args"].get("ops", [])
                    if isinstance(op, dict)
                ):
                    payload["messages"][-1]["content"] += (
                        " 泵体有误时按 textArea 原文中心附近形状与出管重新选笔，用 ink_sight 查看新直笔。若只能确定泵，可 draft kind=ink_body，item 泵壳整数，tag 位号，out 外接直管整数。核对 corrections.sections，最后一个 bodies 必须是末段直线上有文字与箭头的长出口框，不能在三通停下。末段 perpendicular 中查转弯直笔。每个方向只留一根实际管笔，缺转向则在平行轴之间插入垂直轴。立即改 draft。"
                    )
                if history[-1]["result"].get("retry"):
                    payload["messages"][-1]["content"] += (
                        " 路线保留。对照 retry 中每个 stops 编号与局部图，只改错误部件。立刻 draft ops=[{kind:correct,item:原泵号,types:全部修正类别数组}]，不要重选走法或切换工具。"
                    )
                if history[-1]["result"].get("review"):
                    payload["messages"][-1]["content"] += (
                        " 已重发所选部件局部原图和百分比中心。检查报错的部件。先逐项看 results，立即改正所有被拒的类别再试 journey。矩形表体可为 meter，平行线接头 coupling，波纹接头 expansion_joint，bridge 必须零笔。"
                    )
                if "connect" in str(history[-1]["args"].get("ops", [])):
                    payload["messages"][-1]["content"] += (
                        " 已选管笔若连续且首尾正确，保留 lines 原顺序，调用 inspect_route 复查此前选择的管笔和间隔数量，再按 count 修正 via，禁止重复错误。"
                    )
            if (
                history
                and history[-1]["tool"] == "field_scan"
                and "mcp__pid__draft" in tools
                and not pending
            ):
                payload["messages"][-1]["content"] += (
                    " 最近一张是原图拼图，蓝框上方整数对应 item。按可见图形和文字自行分类。证据充足就直接 draft，批量 identify。证据不足沿 ends 调 walk_line 或查局部，不要反复翻页。"
                )
            if (
                history
                and history[-1]["tool"] == "walk_line"
                and "mcp__pid__draft" in tools
                and not pending
            ):
                payload["messages"][-1]["content"] += (
                    " 顶部是原管触及的局部，先看 closeups 蓝框本身，不把框外仪表算入。若发现未建主体直接 identify。若已核实泵出口与阀或完整出入口，试装 branch 或 route。只选已建对象的 E 编号。"
                )
            if (
                history
                and history[-1]["tool"] == "catalog"
                and "mcp__pid__plate" in tools
            ):
                data = history[-1]["result"]
                suggested = [
                    p["page"]
                    for p in data.get("pages", [])
                    if p.get("possibleLegend") and p["page"] != data.get("target")
                ]
                payload["messages"][-1]["content"] += (
                    " 按目录选取同专业图例，再对照目标页。疑似专业图例页码："
                    + str(suggested)
                    + "。无文字目录可用 atlas 从 nearbyAtlas 看相邻页。若无图例，只能记录推断或待核。"
                )
            if history and "mcp__pid__draft" in tools and not pending:
                observed = history[-1]
                data = observed["result"]
                if (
                    observed["tool"] == "patterns"
                    and data.get("crossCheck")
                    and "mcp__pid__learn" in tools
                ):
                    payload["messages"][-1]["content"] += (
                        " 对照 crossCheck 核验旧规则和两个实际位号。若不适用，请 learn 用原名或 revises 限定旧规则范围，steps 引用本页证据。"
                    )
                if observed["tool"] == "learn" and (
                    data.get("unsaved") or data.get("rejected")
                ):
                    payload["messages"][-1]["content"] += (
                        " 已保存项无需重复。请放大有争议的原文，无法核实的条目标待核。不要原样重试，继续调查其他实例和原笔。"
                    )
                if observed["tool"] == "patterns":
                    payload["messages"][-1]["content"] += (
                        " closed=false 时不能直接当泵。结合附近 PUMP 说明、原图、closed=true、external 中的弯管和实际管口区分泵壳与长圆管号框。若规则有冲突且可写，用 learn 引用 patterns 的 step 修订。根据实际泵口与位号判断全部同类设备，之后批量 draft。"
                    )
                if (
                    observed["tool"] == "learn"
                    and data.get("saved")
                    and not any(t["tool"] == "draft" for t in history)
                ):
                    payload["messages"][-1]["content"] += (
                        " 用 draft 批量试装每台已核实的泵，每项填 kind=symbol,type=pump,basis=刚引用 patterns 的泵体规则名,item=对应整数。仅当 text 里有清晰对应的位号时才填 tag，其余先不填 tag，按知识取笔无需抄写 pens。若未引用则按 patterns 的 expand 填 expand:true。"
                        if any(t["tool"] == "patterns" for t in history)
                        else " 接下来 patterns 对照工艺图的重复部件，再按同名规则修订。"
                    )
                if observed["tool"] == "overview" and "textPercent" in data:
                    payload["messages"][-1]["content"] += (
                        " 先根据图签、图例、标题、工艺区、流向和信号区判断画法，调用 gallery 查看实际工艺区或全图。"
                    )
                if observed["tool"] == "gallery":
                    payload["messages"][-1]["content"] += (
                        " 先核对 text 含 PUMP 加数字或设备位号的多笔组，检查外接管和同形组。多个不同泵号同时出现时要拆分。检查同册类似工艺与图例。证据充分后批量 draft ops=[{kind:symbol,item:整数,type:pump},...]，expand 为 true 的组必须填 expand:true，text 有单独对应的泵编号就照抄 tag，其他先不填。仅凭文字和形似不能建泵，须有工艺管口。优先用完整设备编码而非简称。区分仪表、外切电机和图框信号。成功后 commit，再用 advance。"
                    )
                if observed["tool"] == "explore" and data.get("walks"):
                    payload["messages"][-1]["content"] += (
                        " 根据原图比较路线，优先选择通向对应下游的出口，注意非工艺支路。对所有能够走到出口的泵立刻批量 draft kind=journey,item=泵号整数,choice=所选序号,types=按 stops 逐项判读，不包括 exit。留白跨线 bridge，斜挡板和菱形均为 valve，异径 reducer，矩形波纹接头 expansion_joint，平行线接头 coupling，环形密封 seal，流量计 meter。没有可用选择时从 ports 选有符号的管笔号用 navigate。"
                    )
                if (
                    observed["tool"] == "decide"
                    and observed["args"].get("choice") == "commit"
                ):
                    payload["messages"][-1]["content"] += (
                        (
                            " 按图在 terminals 键中选择下游接续框。先 backtrace(terminal=框编号,basis=终点规则名,choices=[]) 核对，再正追。"
                            if data.get("terminals") and data.get("openPorts")
                            else ""
                        )
                        + " 若 openPorts 非空，先对照 at、to 坐标确认进出口。负号表示向上或向左，必须保留。只能从相应 item 的 ports 键中选有符号起始笔号，禁止猜测。根据第一笔的图层和方向选择工艺出口，批量 advance(trails=[[有符号出口笔号],[另一个出口笔号]])。首笔用单元素数组，不要把 lines 或 stops 中的笔号当作分支。每次只追加 next 的一个键，同号直行也保留。 有未解决的 corrections 先 correct。已追通可根据 gallery.text 附近原文再 draft kind=symbol，同 item 和 tag 补录有证据的位号。"
                    )
                if observed["tool"] == "backtrace":
                    payload["messages"][-1]["content"] += (
                        " 现在按 openPorts 从泵的外管正追，按原图选排出口，重点看 recovered 标出的遗漏弯管，批量 advance。"
                    )
                if observed["tool"] in ("advance", "navigate"):
                    if any(
                        t.get("rejected") or t.get("blocked")
                        for t in data.get("steps", [data])
                    ):
                        payload["messages"][-1]["content"] += (
                            " 断点需核对 frontier 和局部原图。用 mouths 查有符号泵口。禁止重复失败数组，先调查其他起点或从 lastValid 的 next 只选一个键。"
                        )

                    payload["messages"][-1]["content"] += (
                        " 仅在返回字段明确含有 resume 时使用完整数组重新 advance，表示原笔与反向路线已相遇，优先核对。已有 exit 的试装，断路检查最近分支或按 openPorts 更改起点。其余未完路线从 next 选真实去向，每次只追加一个键，批量 advance。优先沿主工艺流经计量仪表而非旁通，区分不同用途出口。到 exit 后批量 draft kind=journey,item=原泵编号,trail=已走数组,types=按 stops 顺序。标明 pipeFitting=true 且属于无独立位号的法兰、套管或软接请填 fitting，表体含 FE 填 meter。按局部原图逐项判读，斜板和双三角 valve，异径 reducer，流量计 meter。"
                    )
                if observed["tool"] == "advance" and data.get("ready"):
                    payload["messages"][-1]["content"] += (
                        " 先试装 ready，保存后再处理其余路线。ready 仅来自已走到的出口。原样复制 ready.trail，不要用 lines 替代，不要追加出口号。逐条核对，用 draft 试装符合图面的 journey，每个 bridge 包括管号框均占一位，填 bridge。空 stops 必须填 types=[]，多台泵分别处理。"
                    )
                if observed["tool"] == "ink_view":
                    payload["messages"][-1]["content"] += (
                        " 选泵出口和末端的棕色管笔编号，调用 ink_sight 同时核对各方向，直接看直线上有哪些阀。优先有位号的泵，避开控制区。"
                    )
                if observed["tool"] == "ink_sight" and data.get("sections"):
                    payload["messages"][-1]["content"] += (
                        " 立即按 sections 试装 draft kind=ink。bodies 仅填泵、沿线阀和异径管、带箭头文字出口框的蓝号（位于末段而非三通）。types 只填中间件，端面不等宽为 reducer，等宽为 valve。axes 每个行进方向一根棕号。两平行管之间要插入垂直管，选 perpendicular 或其他已见棕号。不要把三通和支路附件当阀。tag 按原文字。"
                    )
                if (
                    observed["tool"] == "line_map"
                    and data.get("blocks")
                    and data.get("frames")
                ):
                    payload["messages"][-1]["content"] += (
                        " 从 blocks 键到 frames 键自行按 pairs 双向查找，核对箭头。立即调用 inspect_route，lines 填自主选出的全程管笔整数数组。"
                    )
                if observed["tool"] == "inspect_route" and "count" in data:
                    payload["messages"][-1]["content"] += (
                        f" 所选路线有 {data['count']} 个间隔或交点。现在 draft，kind=connect，tag 和 lines 保持，via 严格填 {data['count']} 个判读值，逐项按 review 和拼图判别，禁止多填。"
                    )
                if observed["tool"] == "process_walk" and "root" in data:
                    if data["junction"]:
                        hint = "到分支先用 take_branch 在本起点选择主管原笔和方向。用实见接续框编号，不能把主管当出口。"
                    elif not data["exits"]:
                        hint = "尚未通到出口。如能核实泵，请立即 draft 用 kind=equip 补齐已见管口和位号。只需 root、parts 全部整数和 tag。不要填 exit，不要用 build 重建已占用泵壳。"
                    else:
                        hint = "逐项核对真实主体后用 discharge 试接到出口。"
                    payload["messages"][-1]["content"] += " " + hint
                if observed["tool"] == "take_branch" and data.get("exits"):
                    payload["messages"][-1]["content"] += (
                        " 核实沿途类别后立即试装 discharge，exit 用接续框整数。其他起点也要分别核查。"
                    )
            if history and "mcp__pid__walk_line" in tools and not pending:
                recent = next(
                    (
                        h
                        for h in reversed(history)
                        if h["tool"] == "decide"
                        and isinstance(h["result"], dict)
                        and h["result"].get("unexplored")
                    ),
                    None,
                )
                if (
                    recent
                    and not any(
                        h["tool"] == "walk_line" and h["version"] == recent["version"]
                        for h in history
                    )
                    and recent["version"] == history[-1]["version"]
                ):
                    payload["messages"][-1]["content"] += (
                        " 你刚建成的实体还有未调查管口 "
                        + str(list(recent["result"]["unexplored"].items())[:6])
                        + "，优先自行选一根外管 walk_line。检查误选，未接通的实体若类别错误可用 draft 的 revise 改判。"
                    )
            if (
                history
                and study
                and "mcp__pid__submit" in tools
                and isinstance(history[-1]["result"], dict)
            ):
                record = history[-1]["result"].get("recorded")
                if record is not None:
                    payload["messages"][-1]["content"] += (
                        " 当前图复算结果："
                        + json.dumps(record, ensure_ascii=False)
                        + "。核对后仅按本版记录填 routes 和 openEnds，不得把调查用管笔报为已交付路线。提交失败应先按反馈修正，不要重复。"
                    )
            if repeated and repeated not in tools:
                payload["messages"][-1]["content"] += (
                    " 连续查询或试改重复，本轮请改用其他工具。可以局部放大，或核对候选和正式版。"
                )
            if study:
                message = payload["messages"][-1]
                if "mcp__pid__learn" not in tools:
                    message["content"] += " 复用知识只读，直接结合原图选笔。"
                elif (
                    history and not pending and isinstance(history[-1]["result"], dict)
                ):
                    last = history[-1]
                    if last["result"].get("recheck"):
                        message["content"] += (
                            " 请复查 recheck 旧版关联的对象及其他同类对象。"
                        )
                    if last["result"].get("corrections") or last["tool"] == "dissect":
                        message["content"] += (
                            " 对照已存规则。若原图和假设矛盾，用 plate 或 dissect 获取新证据，learn 同名修订或撤回，再重试。不要重复拒绝的原笔组合。"
                        )
        if (
            tools
            and history
            and "mcp__pid__catalog" in tools
            and (self.root / "book.json").exists()
        ):
            from project_learning import learning_notes

            payload["messages"][-1]["content"] += learning_notes(
                history, read(self.root / "book.json")
            )
        step = len(self.log)
        for attempt in range(1, ATTEMPTS + 1):
            timeout = self.deadline - time.monotonic()
            if timeout <= 0:
                raise RuntimeError("模型请求次数或用时已达上限")
            raw = json.dumps(payload, ensure_ascii=False).encode()
            try:
                try:
                    reply = self.ask(raw, timeout)
                except urllib.error.HTTPError as exc:
                    # 4xx 多为请求本身有误，重发无益。
                    if exc.code < 500 and exc.code not in (408, 429):
                        raise
                    raise Transient(f"模型服务暂时不可用 HTTP {exc.code}") from exc
                except (OSError, HTTPException, json.JSONDecodeError) as exc:
                    # URLError、超时与连接中断都属 OSError。
                    raise Transient(
                        f"模型服务连接失败 {type(exc).__name__}"
                    ) from exc
                chunks = list(events(reply, MODEL))
                calls = reply["choices"][0]["message"].get("tool_calls") or []
                names = [c["function"]["name"] for c in calls]
                if not set(names) <= tools or len(names) > 1:
                    raise Unusable("模型返回未授权工具或并发调用")
                if tools and not names and attempt < ATTEMPTS:
                    raise Unusable("尚未提交，本轮没有调用工具")
                break
            except Unusable as exc:
                self.retries.append(
                    dict(step=step, attempt=attempt, reason=str(exc)[:160])
                )
                save(self.root / "retries.json", self.retries)
                if attempt == ATTEMPTS:
                    raise
                # 服务端或网络故障原样重发，答复不可用时附纠正说明。
                transient = isinstance(exc, Transient)
                if transient:
                    wait = min(self.pause * attempt, self.deadline - time.monotonic())
                    time.sleep(max(0, wait))
                else:
                    note = (
                        f" 上次答复未执行：{exc}。只调用一个已提供的工具，"
                        "参数用合法 JSON 对象，why 不超过 40 字，不写其他文字。"
                    )
                    last = payload["messages"][-1]
                    if isinstance(last.get("content"), str) and not last[
                        "content"
                    ].endswith(note):
                        last["content"] += note
        # 只有得到可执行答复的请求才计入次数和记录。
        entry = dict(step=step, image=image, request=hashlib.sha256(raw).hexdigest())
        self.log.append(entry)
        save(self.root / f"reply-{step:02}.json", reply)
        entry.update(tools=names, model=reply["model"], usage=reply.get("usage"))
        save(self.root / "requests.json", self.log)
        print(entry["step"], names, "image" if image else "text", flush=True)
        return chunks

    def __enter__(self):
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                if urlsplit(self.path).path != "/v1/messages" or not (
                    self.headers.get("x-api-key") == gateway.key
                    or self.headers.get("Authorization") == "Bearer " + gateway.key
                ):
                    self.send_error(403)
                    return
                try:
                    data = self.rfile.read(int(self.headers["Content-Length"]))
                    if data.startswith(b"\x1f\x8b"):
                        data = gzip.decompress(data)
                    with gateway.lock:
                        chunks = gateway.forward(json.loads(data))
                except Exception as exc:
                    gateway.error = f"{type(exc).__name__}: {str(exc)[:160]}"
                    self.send_error(400)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for kind, fields in chunks:
                    line = json.dumps(dict(type=kind, **fields), ensure_ascii=False)
                    self.wfile.write(f"event: {kind}\ndata: {line}\n\n".encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
