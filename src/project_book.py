"""按原册页码调查项目。图例和实例都是证据，不直接改动工程图。"""

from collections import Counter
from pathlib import Path
import re
import shutil

import pymupdf as fitz

from commit_raw import require
from legend_rows import citations, read_rows, select_rows, conflicts
from vision import read, save, digest

BOOK_TOOLS = {
    "compare_views",
    "catalog",
    "atlas",
    "plate",
    "patterns",
    "learn",
    "recall",
}
KEYWORDS = re.compile(
    r"LEGEND|SYMBOLOGY|SYMBOLS|ABBREVIATIONS|P\s*&\s*ID|INSTRUMENTATION DIAGRAM|PROCESS & INSTRUMENTATION|图例|符号|仪表流程",
    re.I,
)


def page_id(page):
    matrix = fitz.Matrix(1, 1)
    return digest(page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY).samples)


def attach(root, pdf, page, book=None, sheet=None, prior=None):
    """原册与识别用单页独立保存。禁止挂错工程或串用不同版本的知识。"""
    require(
        bool(book) == (sheet is not None) and (sheet is None or sheet > 0),
        "原册与原册页码须一起提供",
    )
    source = Path(book or pdf)
    target = sheet or page
    with fitz.open(source) as doc, fitz.open(pdf) as sample:
        require(1 <= target <= len(doc) and 1 <= page <= len(sample), "页码超出范围")
        require(book or len(doc) == 1, "单页调查需提供抽取的单页 PDF")
        require(
            page_id(doc[target - 1]) == page_id(sample[page - 1]), "原册与输入页不一致"
        )
        conf = dict(book=digest(source.read_bytes()), target=target, count=len(doc))
    if prior:
        memory = read(prior)
        require(book and memory["book"] == conf["book"], "不能跨图册导入项目知识")
        check_memory(memory, conf)
        # 来源标记必须存在且唯一。目标会话写出的 knowledge.json 已改用
        # learnedWithout 或 validatedOn，须经 transfer.promote 才能再次导入。
        require(
            sum(k in memory for k in ("heldOut", "validation")) == 1
            and not {"learnedWithout", "validatedOn"} & set(memory),
            "项目知识缺少隔离来源。只接受排除目标页的预学习结果或 transfer.promote 的输出",
        )
        require(
            all(
                e["page"] != target and e.get("target") != target
                for row in memory["history"]
                for e in row["evidence"]
            ),
            "项目知识引用了当前目标页，不能作为该页的先验",
        )
        if "validation" in memory:
            from transfer import mask

            require(
                memory["validation"] == target
                and digest(mask(source, target)) == memory["previousBook"]
                and all(
                    e["page"] != target
                    for row in memory["history"]
                    for e in row["evidence"]
                ),
                "验证页或学习来源不符",
            )
        if "heldOut" in memory:
            require(
                memory["heldOut"] == target
                and memory["history"]
                and all(
                    e["page"] != target and e["tool"] == "plate"
                    for r in memory["history"]
                    for e in r["evidence"]
                ),
                "需提供排除此目标页的原始学习结果",
            )
        save(root / "prior.json", memory)
        conf["prior"] = digest((root / "prior.json").read_bytes())
    shutil.copyfile(source, root / "book.pdf")
    save(root / "book.json", conf)


def check_memory(memory, conf):
    versions = Counter()
    for row in memory["history"]:
        name = row["name"]
        versions[name] += 1
        require(
            row["version"] == versions[name] and row["evidence"], "知识版本或来源不完整"
        )
        for ref in row["evidence"]:
            require(1 <= ref["page"] <= conf["count"] and ref["image"], "证据页无效")


def index_book(path):
    """按原生文字和目录检索。没有文字的页仍可按页码打开原图。"""
    rows = []
    with fitz.open(path) as doc:
        bookmarks = {n: t for _, t, n in doc.get_toc()}
        for page in doc:
            n = page.number + 1
            lines = [
                " ".join(line.split())
                for line in page.get_text().splitlines()
                if line.strip()
            ]
            hits = [v[:108] for v in lines if KEYWORDS.search(v)]
            head = " ".join([bookmarks.get(n, ""), *hits[:3], *lines[:2]])
            rows.append(
                dict(
                    page=n,
                    title=head.strip()[:170],
                    text=" ".join(lines),
                    hints=bool(hits),
                )
            )
    return rows


def lookup(rows, target, query, offset):
    require(0 <= offset and len(query) <= 100, "检查检索词和起点")
    found = []
    query = query.strip().upper()
    for row in rows:
        text = row["text"]
        pos = text.upper().find(query)
        if query and pos < 0 and query not in row["title"].upper():
            continue
        info = dict(page=row["page"], title=row["title"] or "无原生文字")
        if query and pos >= 0:
            info["context"] = text[max(0, pos - 38) : pos + 100]
        pid = bool(
            re.search(
                r"P\s*&\s*ID|INSTRUMENTATION DIAGRAM|PROCESS & INSTRUMENTATION|仪表流程",
                row["title"],
                re.I,
            )
        )
        legend = bool(
            re.search(r"LEGEND|SYMBOLS|图例", row["title"], re.I)
            and re.search(
                r"P\s*&\s*ID|INSTRUMENT|VALVE SYMBOLS|仪表", row["title"], re.I
            )
            and not re.search(r"REFER TO|SEE (?:DWG|DRAWING)", row["title"], re.I)
        )
        if legend:
            info["possibleLegend"] = True
        score = (
            6
            if row["page"] == target
            else 5
            if legend
            else int(row["hints"]) + 2 * int(pid)
        )
        found.append((-score, info))
    found.sort(key=lambda r: r[0])
    return dict(
        target=target,
        count=len(rows),
        hits=len(found),
        pages=[v for _, v in found[offset : offset + 22]],
    )


def show_page(path, page, rect):
    require(
        len(rect) == 4
        and 0 <= rect[0] < rect[2] <= 100
        and 0 <= rect[1] < rect[3] <= 100,
        "rect 用四个页面百分数",
    )
    with fitz.open(path) as doc:
        require(1 <= page <= len(doc), "图册页码无效")
        p = doc[page - 1]
        w, h = p.rect.width, p.rect.height
        box = fitz.Rect(
            *(v * (w if i % 2 == 0 else h) / 100 for i, v in enumerate(rect))
        )
        scale = min(10, 1500 / max(box.width, box.height))
        png = p.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=box).tobytes("png")
        words = p.get_text("words", clip=box * p.derotation_matrix)
        text = " ".join(v[4] for v in words)
        ocr = False
        if not text.strip():
            from shutil import which
            import subprocess

            if which("tesseract"):
                try:
                    proc = subprocess.run(
                        ["tesseract", "stdin", "stdout", "--psm", "11"],
                        input=png,
                        capture_output=True,
                        timeout=20,
                    )
                    if proc.returncode == 0:
                        text = proc.stdout.decode(errors="replace").strip()
                        ocr = bool(text)
                except subprocess.TimeoutExpired:
                    pass
        notes = re.findall(
            r".{0,24}(?:REFER TO|LEGEND|TAGS? ASSOCIATED|PREFIX|图例).{0,160}",
            text,
            re.I,
        )
        from PIL import Image, ImageChops
        from io import BytesIO

        rgb = Image.open(BytesIO(png)).convert("RGB")
        r, g, b = rgb.split()
        color = any(
            ImageChops.difference(x, y).getextrema()[1] > 24
            for x, y in ((r, g), (g, b), (r, b))
        )
        page_text = p.get_text() if box != p.rect else text
        legend = bool(
            re.search(
                r"LEGEND|SYMBOLOGY|SYMBOLS|图例|符号", page_text + " " + text, re.I
            )
        )
        return dict(
            page=page,
            rect=rect,
            text=text[:1150],
            notes=notes[:5],
            ocr=ocr,
            originalColor=color,
            legendText=legend,
            detail=box.get_area() <= p.rect.get_area() * 0.16,
            readingAdvice="先按列标题选区域，再用 plate 放大表格局部。逐行对应符号和文字。编号规则必须选局部读出行名与范围。"
            if legend
            else "",
        ), png


class Book:
    def __init__(self, root):
        self.root = root
        self.conf = read(root / "book.json")
        self.path = root / "book.pdf"
        require(digest(self.path.read_bytes()) == self.conf["book"], "原册摘要不符")
        self.index = None
        self.tables = {}
        self.memory = dict(
            book=self.conf.get("sourceBook", self.conf["book"]), history=[]
        )
        self.imported = {}
        if "heldOut" in self.conf:
            self.memory.update(
                heldOut=self.conf["heldOut"], studyBook=self.conf["book"]
            )
        if "prior" in self.conf:
            prior = root / "prior.json"
            require(
                digest(prior.read_bytes()) == self.conf["prior"], "项目知识来源已变更"
            )
            self.memory = read(prior)
            if "heldOut" in self.memory:
                self.memory["learnedWithout"] = self.memory.pop("heldOut")
            require(self.memory["book"] == self.conf["book"], "项目不符")
            check_memory(self.memory, self.conf)
            if "validation" in self.memory:
                self.memory["validatedOn"] = self.memory.pop("validation")
            self.imported = {k: r["version"] for k, r in self.current().items()}
        self.write()

    def write(self):
        save(self.root / "knowledge.json", self.memory)

    def current(self):
        return {r["name"]: r for r in self.memory["history"]}

    def recall(self):
        return [
            dict(
                name=r["name"],
                version=r["version"],
                rule=r["rule"],
                state=r["state"],
                **({"rows": r["rows"]} if r.get("rows") else {}),
                pages=sorted({e["page"] for e in r["evidence"]}),
            )
            for r in self.current().values()
        ]

    def learn(self, changes, history, delivered):
        from project_learning import validate_rule

        require(not self.conf.get("readOnly"), "复用组的知识只读")
        current = self.current()
        viewed = {
            i: h
            for i, h in enumerate(history, 1)
            if h.get("image")
            and h["image"] in delivered
            and h["tool"]
            in (
                "plate",
                "patterns",
                "gallery",
                "zoom",
                "advance",
                "backtrace",
                "inspect",
                "read_area",
                "dissect",
                "overview",
            )
        }
        hint = "只能引用已送达的图像 step：" + str(list(viewed)[-12:])
        require(1 <= len(changes) <= 8, "每批一至八项")
        additions = []
        for change in changes:
            require(
                isinstance(change, dict)
                and all(
                    isinstance(change.get(k), str) for k in ("name", "state", "rule")
                )
                and isinstance(change.get("steps"), list),
                "知识需填写 name,rule,state,steps",
            )
            name, rule = change["name"].strip(), change["rule"].strip()
            state = change["state"]
            require(
                0 < len(name) <= 50
                and 0 < len(rule) <= 512
                and state in ("图例", "推断", "待核", "撤回"),
                "名称限50字，规则限512字，状态用图例、推断、待核或撤回",
            )
            old = current.get(name)
            if "revises" in change:
                name = change["revises"]
                require(
                    isinstance(name, str) and name in current, "请用要修订的规则原名"
                )
                old = current[name]
            require(
                not old or (old["rule"], old["state"]) != (rule, state),
                "同名知识已有相同内容",
            )
            refs = []
            originals = []
            for step in change["steps"]:
                require(type(step) == int and 1 <= step <= len(history), hint)
                event = history[step - 1]
                if event["tool"] == "compare_views" and event.get("image") in delivered:
                    originals.extend(v["step"] for v in event["result"]["sources"])
                else:
                    originals.append(step)
            for step in dict.fromkeys(originals):
                require(type(step) == int and step in viewed, hint)
                h = viewed[step]
                refs.append(
                    dict(
                        page=h["result"].get("page", self.conf["target"]),
                        step=step,
                        tool=h["tool"],
                        image=h["image"],
                        rect=h["args"].get("rect"),
                        target=self.conf["target"],
                    )
                )
            require(1 <= len(refs) <= 8, "每条规则须有一至八份图面证据")
            require(
                state != "图例" or any(r["tool"] == "plate" for r in refs),
                "图例须引用原页",
            )
            require(
                not old
                or state == "撤回"
                or any(
                    e["image"] not in {a["image"] for a in old["evidence"]}
                    for e in refs
                ),
                "修订须提供新的图面证据",
            )
            require(state != "撤回" or old, "只能撤回已有结论")
            validate_rule(rule, state, refs, viewed)
            item = dict(
                name=name,
                state=state,
                rule=rule,
                version=old["version"] + 1 if old else 1,
                evidence=refs,
            )
            rows = citations(refs, viewed, rule, state)
            if rows:
                item["rows"] = rows
            if old:
                item["previous"] = old["version"]
                item["replacesImported"] = old["version"] <= self.imported.get(name, 0)
            current[name] = item
            additions.append(item)
        self.memory["history"].extend(additions)
        self.write()
        return dict(
            saved=[[r["name"], r["version"]] for r in additions], current=self.recall()
        )

    def invoke(self, workspace, name, args):
        n = self.conf["target"]
        hidden = self.conf.get("heldOut")
        if name == "compare_views":
            from project_learning import compare_views

            return compare_views(workspace, args["steps"])
        if name == "atlas":
            from project_learning import atlas

            return atlas(self.path, args["start"], hidden)
        if name == "catalog":
            if self.index is None:
                self.index = [r for r in index_book(self.path) if r["page"] != hidden]
            return dict(
                lookup(self.index, n, args["query"], args["offset"]),
                knowledge=self.recall(),
                totalPages=self.conf["count"],
                excluded=hidden,
                nearbyAtlas=max(1, (hidden or n) - 6),
                readOnly=self.conf.get("readOnly", False),
            ), None
        if name == "learn":
            from project_learning import affected

            changes = args["changes"]
            require(
                isinstance(changes, list) and 1 <= len(changes) <= 8, "每次一至八条知识"
            )
            delivered = workspace.delivered()
            saved = []
            issues = []
            for i, change in enumerate(changes, 1):
                try:
                    row = self.learn([change], workspace.history, delivered)
                    saved.extend(row["saved"])
                except (ValueError, TypeError, KeyError) as exc:
                    issues.append(dict(index=i, error=str(exc)))
            require(saved, "逐项检查未通过 " + str(issues)[:800])
            report = dict(saved=saved, unsaved=issues, current=self.recall())
            report["recheck"] = affected(workspace.history, report["saved"])
            return report, None
        if name == "recall":
            return dict(current=self.recall()), None
        if name == "plate":
            require(args["page"] != hidden, "留出页不可查阅")
            page = args["page"]
            info, pic = show_page(self.path, page, args["rect"])
            if info["legendText"]:
                if page not in self.tables:
                    with fitz.open(self.path) as doc:
                        self.tables[page] = read_rows(doc[page - 1])
                prior = [r for r in self.current().values() if r["state"] == "图例"]
                table = select_rows(self.tables[page], args["rect"], prior)
                info["conflicts"] = [
                    dict(name=r["name"], check=message)
                    for r in prior
                    for message in conflicts(table["rows"], r["rule"])
                ][:10]
                info["table"] = table
        else:
            from sketch import patterns

            info, pic = patterns(
                workspace.s, workspace.image, workspace.ink_seen, args["offset"]
            )
            info["page"] = n
        info["step"] = len(workspace.history) + 1
        return info, pic


def pending_trials(s, graph, steps):
    """把已到达的路径对应回唯一的主体。走法、方向和最终保留均由模型选择。"""
    from navigate import open_ports

    ports = open_ports(s, graph, set(), {})
    ready = []
    for step in steps:
        for row in [step] if step.get("exit") else step.get("previousExits", []):
            starts = [k for k, obj in ports.items() if row["trail"][0] in obj["ports"]]
            if len(starts) == 1:
                item = dict(
                    item=starts[0],
                    trail=row["trail"],
                    exit=row["exit"],
                    stops=row["stops"],
                )
                if not row["stops"]:
                    item["types"] = []
                if item not in ready:
                    ready.append(item)
    return ready


def label_index(rows, target):
    """脚本只在当前对象已有多个可用位号时用其他页的原文消歧。"""
    support = {}
    for row in rows:
        if row["page"] == target:
            continue
        for word in re.findall(r"\b[A-Z0-9]+(?:[-_][A-Z0-9]+)+\b", row["text"].upper()):
            if any(ch.isdigit() for ch in word):
                support.setdefault(word, set()).add(row["page"])
    return {k: sorted(v) for k, v in sorted(support.items())}


def apply_example(book, history, op):
    """只用模型指定的有效规则和当前页已阅实例还原笔组。旧页笔号不能复用。"""
    name = op.get("basis")
    require(
        isinstance(name, str) and name in book.current(), "basis 须为项目知识中的规则名"
    )
    rule = book.current()[name]
    require(rule["state"] in ("推断", "图例"), "已撤回或待核的规则不能用于试装")
    require(
        op["kind"] == "symbol" and type(op.get("item")) == int,
        "按规则试装需要 symbol 和当前页 item",
    )
    refs = list(reversed(rule["evidence"]))
    if rule["version"] <= getattr(book, "imported", {}).get(name, 0):
        # 迁移的只有文字判断。原笔必须重新取自模型已阅的目标页。
        refs = [
            dict(target=book.conf["target"], tool="patterns", image=h["image"], step=i)
            for i, h in reversed(list(enumerate(history, 1)))
            if h["tool"] == "patterns" and h.get("image")
        ]
    for ref in refs:
        if ref["target"] != book.conf["target"] or ref["tool"] != "patterns":
            continue
        if not 1 <= ref["step"] <= len(history):
            continue
        observed = history[ref["step"] - 1]
        if observed["tool"] != "patterns" or observed.get("image") != ref["image"]:
            continue
        items = observed["result"]["items"]
        item = op["item"]
        row = items.get(item) or items.get(str(item))
        if not row:
            continue
        require(
            "pens" not in op or op["pens"] == row["pens"],
            "手选原笔与引用实例不同，请单独试装或先更新知识",
        )
        return dict(op, pens=list(row["pens"])), dict(
            name=name,
            version=rule["version"],
            step=ref["step"],
            item=item,
            ports=row["ports"],
            pens=row["pens"],
        )
    raise ValueError(
        "该规则未引用本页这一实例，先对照 patterns 并更新规则，或自行选择原笔"
    )
