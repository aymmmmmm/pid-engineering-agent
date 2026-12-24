"""Extract the drawing and positioned labels from a local vector PDF page.

Poppler supplies the editable SVG. PyMuPDF supplies SHX annotation text,
ordinary PDF words and the CAD layer of each native drawing. All exported
coordinates use page points, with the origin at the top left of the SVG.
"""

import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from lxml import etree

NUMBER = r"[-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?"
TOKENS = re.compile(r"[a-zA-Z]|" + NUMBER)
IDENTITY = (1, 0, 0, 1, 0, 0)
DEFINITIONS = {"defs", "symbol", "clipPath", "mask", "marker", "pattern"}
XLINK = "{http://www.w3.org/1999/xlink}href"


def native_data(pdf, number):
    import pymupdf

    with pymupdf.open(pdf) as doc:
        if not 1 <= number <= len(doc):
            raise ValueError(f"页码 {number} 超出范围，PDF 共 {len(doc)} 页")
        page = doc[number - 1]
        rotation = page.rotation_matrix

        def box(rect):
            return [round(x, 4) for x in pymupdf.Rect(rect) * rotation]

        labels = []
        for ann in page.annots() or ():
            info = ann.info
            if "shx" in (info.get("title", "") + " " + info.get("subject", "")).lower():
                value = info.get("content", "").strip()
                if value:
                    labels.append(
                        dict(
                            id=f"ann-{ann.xref}",
                            text=value,
                            bbox=box(ann.rect),
                            source="AutoCAD SHX",
                        )
                    )
        for index, word in enumerate(page.get_text("words")):
            labels.append(
                dict(
                    id=f"word-{index + 1}",
                    text=word[4],
                    bbox=box(word[:4]),
                    source="PDF text",
                )
            )

        drawings = []
        for path in page.get_drawings():
            if path.get("rect") is not None:
                drawings.append([box(path["rect"]), path.get("layer", "")])
        return dict(
            width=page.rect.width,
            height=page.rect.height,
            rotation=page.rotation,
            pageCount=len(doc),
            annotations=labels,
            drawings=drawings,
        )


def read_native(pdf, number):
    if importlib.util.find_spec("pymupdf"):
        return native_data(pdf, number)
    configured = os.environ.get("PID_PDF_PYTHON")
    interpreter = Path(configured or "")
    if not interpreter.is_file():
        raise RuntimeError(
            "需要 PyMuPDF。可将 PID_PDF_PYTHON 设置为已安装 pymupdf 和 lxml 的 Python 解释器路径。"
        )
    completed = subprocess.run(
        [
            str(interpreter),
            str(Path(__file__).resolve()),
            "--native",
            str(pdf),
            str(number),
        ],
        check=True,
        capture_output=True,
    )
    return json.loads(completed.stdout)


def multiply(m, n):
    a, b, c, d, e, f = m
    g, h, i, j, k, ty = n
    return (
        a * g + c * h,
        b * g + d * h,
        a * i + c * j,
        b * i + d * j,
        a * k + c * ty + e,
        b * k + d * ty + f,
    )


def matrix(expression):
    transform = IDENTITY
    for command, data in re.findall(r"(\w+)\s*\(([^)]*)\)", expression or ""):
        values = list(map(float, re.findall(NUMBER, data)))
        if command == "matrix":
            part = tuple(values)
        elif command == "translate":
            part = (1, 0, 0, 1, values[0], values[1] if len(values) == 2 else 0)
        elif command == "scale":
            part = (values[0], 0, 0, values[-1], 0, 0)
        elif command == "rotate":
            angle = math.radians(values[0])
            co, si = math.cos(angle), math.sin(angle)
            part = (co, si, -si, co, 0, 0)
            if len(values) == 3:
                x, y = values[1:]
                part = multiply(
                    (1, 0, 0, 1, x, y), multiply(part, (1, 0, 0, 1, -x, -y))
                )
        else:
            raise ValueError(f"无法读取 SVG 变换 {command}")
        transform = multiply(transform, part)
    return transform


def mapped(p, m):
    x, y = p
    a, b, c, d, e, f = m
    return [round(a * x + c * y + e, 4), round(b * x + d * y + f, 4)]


def path_parts(d):
    """Cairo emits explicit, absolute move/line/cubic/close operations."""
    data = TOKENS.findall(d or "")
    pieces = []
    points = []
    index = 0
    cursor = (0, 0)
    while index < len(data):
        command = data[index]
        index += 1
        if command in ("M", "L"):
            cursor = (float(data[index]), float(data[index + 1]))
            index += 2
            if command == "M" and points:
                pieces.append(points)
                points = []
            points.append(cursor)
        elif command == "C":
            controls = [cursor] + [
                (float(data[index + i]), float(data[index + i + 1])) for i in (0, 2, 4)
            ]
            index += 6
            # Keep the true curve bounds as well as samples used for recognition.
            times = {i / 12 for i in range(1, 13)}
            for axis in (0, 1):
                p0, p1, p2, p3 = [p[axis] for p in controls]
                a, b, c = -p0 + 3 * p1 - 3 * p2 + p3, 2 * (p0 - 2 * p1 + p2), p1 - p0
                if abs(a) < 1e-10:
                    roots = [-c / b] if abs(b) > 1e-10 else []
                elif b * b >= 4 * a * c:
                    delta = math.sqrt(b * b - 4 * a * c)
                    roots = [(-b - delta) / (2 * a), (-b + delta) / (2 * a)]
                else:
                    roots = []
                times.update(t for t in roots if 0 < t < 1)
            for t in sorted(times):
                u = 1 - t
                weights = (u**3, 3 * u * u * t, 3 * u * t * t, t**3)
                points.append(
                    tuple(
                        sum(p[axis] * w for p, w in zip(controls, weights))
                        for axis in (0, 1)
                    )
                )
            cursor = controls[-1]
        elif command in ("Z", "z"):
            if points and points[-1] != points[0]:
                points.append(points[0])
        else:
            raise ValueError(f"无法读取 Poppler 的 SVG 路径命令 {command}")
    if points:
        pieces.append(points)
    return pieces


class SvgGeometry:
    def __init__(self, root):
        self.nodes = {node.get("id"): node for node in root.iter() if node.get("id")}
        self.root = root
        self.def_shapes = {}
        self.records = []

    def describe(self, node, transform=IDENTITY):
        kind = etree.QName(node).localname
        if kind == "path":
            parts = path_parts(node.get("d"))
        elif kind in ("rect", "image"):
            x, y, w, h = (float(node.get(k, 0)) for k in ("x", "y", "width", "height"))
            parts = [[(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]]
        elif kind == "use":
            ref = node.get(XLINK) or node.get("href", "")
            if not ref.startswith("#") or ref[1:] not in self.nodes:
                raise ValueError(f"无法在 SVG 内定位引用 {ref[:80]}")
            target = self.nodes[ref[1:]]
            if ref not in self.def_shapes:
                self.def_shapes[ref] = self.describe(
                    target, matrix(target.get("transform"))
                )
            kind, parts = self.def_shapes[ref]
            transform = multiply(
                transform,
                (1, 0, 0, 1, float(node.get("x", 0)), float(node.get("y", 0))),
            )
            kind = "image" if kind == "image" else "use"
        elif kind in ("symbol", "g"):
            parts = []
            for child in node:
                if isinstance(child.tag, str):
                    parts.extend(
                        self.describe(child, matrix(child.get("transform")))[1]
                    )
        else:
            raise ValueError(f"无法读取 Poppler 的 SVG 元素 {kind}")
        return kind, [[mapped(p, transform) for p in pts] for pts in parts]

    def walk(self, node, parent=IDENTITY):
        kind = etree.QName(node).localname
        if kind in DEFINITIONS:
            return
        transform = multiply(parent, matrix(node.get("transform")))
        if kind in ("svg", "g"):
            for child in node:
                if isinstance(child.tag, str):
                    self.walk(child, transform)
            return
        if kind in ("metadata", "title", "desc"):
            return
        rendered, parts = self.describe(node, transform)
        pts = [p for seq in parts for p in seq]
        if not pts:  # e.g. an unpainted space glyph
            return
        key = f"geo-{len(self.records) + 1:04d}"
        node.set("id", key)
        xs, ys = zip(*pts)
        self.records.append(
            dict(
                id=key,
                kind=rendered,
                layer="",
                d=node.get("d", ""),
                transform=node.get("transform", ""),
                style=node.get("style", ""),
                bbox=[min(xs), min(ys), max(xs), max(ys)],
                points=pts,
                parts=[len(seq) for seq in parts],
            )
        )


def inline_forms(root):
    """把引用整组图形的 use 展开为普通节点。

    PDF 的表单对象（内嵌图、部分 CAD 和排版软件的整页内容）被 Cairo 写入 defs，
    页面上只留一个 use。不展开时整张图只有一条无法解析的记录。字形和图像引用保持原样。
    """
    from copy import deepcopy

    nodes = {node.get("id"): node for node in root.iter() if node.get("id")}
    for _ in range(8):
        pending = [
            node
            for node in root.iter()
            if isinstance(node.tag, str)
            and etree.QName(node).localname == "use"
            and not any(
                isinstance(up.tag, str) and etree.QName(up).localname in DEFINITIONS
                for up in node.iterancestors()
            )
        ]
        changed = False
        for node in pending:
            ref = node.get(XLINK) or node.get("href", "")
            target = nodes.get(ref[1:]) if ref.startswith("#") else None
            if (
                target is None
                or ref[1:].startswith("glyph")
                or etree.QName(target).localname not in ("g", "symbol")
            ):
                continue
            group = etree.Element(target.tag)
            for key, value in target.attrib.items():
                if key != "id":
                    group.set(key, value)
            shift = f'translate({node.get("x", 0)},{node.get("y", 0)})'
            own = " ".join(
                part for part in (node.get("transform"), shift, target.get("transform")) if part
            )
            group.set("transform", own)
            for key in ("style", "clip-path", "fill", "stroke"):
                if node.get(key) is not None and group.get(key) is None:
                    group.set(key, node.get(key))
            for child in target:
                copy = deepcopy(child)
                for inner in copy.iter():
                    if inner.get("id"):
                        del inner.attrib["id"]
                group.append(copy)
            group.tail = node.tail
            node.getparent().replace(node, group)
            changed = True
        if not changed:
            break


def aligned_drawings(records, drawings):
    """独立渲染器取整页面宽高时，用分布全页的同序端点校准比例和平移。"""
    from statistics import median

    paths = [r["bbox"] for r in records if r["kind"] == "path"]
    if len(paths) != len(drawings) or len(paths) < 32:
        return drawings
    scale_offset = []
    for axis in (0, 1):
        pairs = sorted((b[axis], p[axis]) for p, (b, _) in zip(paths, drawings))
        count = len(pairs) // 4
        left, right = pairs[:count], pairs[-count:]
        slopes = [
            (y2 - y) / (x2 - x) for (x, y), (x2, y2) in zip(left, right) if x2 - x > 100
        ]
        if len(slopes) < count // 2:
            return drawings
        scale = median(slopes)
        offset = median(y - x * scale for x, y in pairs)
        if abs(scale - 1) > 0.004 or abs(offset) > 2:
            return drawings
        scale_offset.append((scale, offset))

    def transform(box):
        return [
            v * scale_offset[i % 2][0] + scale_offset[i % 2][1]
            for i, v in enumerate(box)
        ]

    fitted = [(transform(b), name) for b, name in drawings]

    def support(rows):
        return sum(
            max(abs(x - y) for x, y in zip(b, p)) < 0.08
            for p, (b, _) in zip(paths, rows)
        )

    agreement = support(fitted)
    if (
        agreement >= 0.85 * len(paths)
        and agreement > support(drawings) + len(paths) * 0.05
    ):
        return fitted
    return drawings


def attach_layers(records, drawings):
    """Match independent renderer output by true geometry; ambiguity stays unlabelled."""
    by_cell = defaultdict(list)
    for bbox, layer in aligned_drawings(records, drawings):
        if layer:
            by_cell[(math.floor(bbox[0]), math.floor(bbox[1]))].append((bbox, layer))
    for record in records:
        if record["kind"] != "path":
            continue
        b = record["bbox"]
        x, y = math.floor(b[0]), math.floor(b[1])
        matches = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for candidate, layer in by_cell.get((x + dx, y + dy), ()):
                    distance = max(abs(a - c) for a, c in zip(b, candidate))
                    if distance <= 0.15:
                        matches.append((distance, layer))
        if matches:
            best = min(d for d, _ in matches)
            names = {layer for d, layer in matches if d <= best + 0.01}
            if len(names) == 1:
                record["layer"] = names.pop()


def extract_pdf(path, page=1):
    """Return (lxml SVG root, page-space geometry, positioned text, source metadata)."""
    pdf = Path(path).resolve(strict=True)
    native = read_native(pdf, page)
    if not shutil.which("pdftocairo"):
        raise RuntimeError("缺少 pdftocairo，请安装 Poppler 工具。")
    with tempfile.TemporaryDirectory(prefix="pid-pdf-") as tmp:
        svg_path = Path(tmp) / "page.svg"
        subprocess.run(
            [
                "pdftocairo",
                "-svg",
                "-f",
                str(page),
                "-l",
                str(page),
                str(pdf),
                str(svg_path),
            ],
            check=True,
            capture_output=True,
        )
        root = etree.parse(
            str(svg_path), etree.XMLParser(resolve_entities=False, no_network=True)
        ).getroot()
    view = [float(x) for x in root.get("viewBox").split()]
    if any(
        abs(v - d) > 0.1
        for v, d in zip(view, [0, 0, native["width"], native["height"]])
    ):
        raise ValueError("PDF 与 SVG 页面坐标系不一致，需先统一页面裁切范围。")
    inline_forms(root)
    scene = SvgGeometry(root)
    scene.walk(root)
    records = scene.records
    if not native["drawings"] or not any(
        item["kind"] in ("path", "use", "rect") for item in records
    ):
        if not records:
            reason = "所选页是空白页，没有任何图形。"
        elif any(item["kind"] == "image" for item in records):
            reason = "所选页只有嵌入图像，纯扫描页需要单独的图像识别流程。"
        else:
            reason = "所选页只有文字，没有可追踪的矢量笔画。"
        raise ValueError("所选页没有可解析的矢量绘图路径；" + reason)
    attach_layers(records, native["drawings"])
    annotations = native["annotations"]
    meta = {k: native[k] for k in ("width", "height", "rotation", "pageCount")}
    with pdf.open("rb") as stream:
        meta["sha256"] = (
            hashlib.file_digest(stream, "sha256").hexdigest()
            if hasattr(hashlib, "file_digest")
            else hashlib.sha256(stream.read()).hexdigest()
        )
    meta.update(
        sourceFile=pdf.name,
        page=page,
        units="PDF points",
        origin="top-left",
        paths=len(records),
        nativeDrawingCount=len(native["drawings"]),
        annotations=len(annotations),
        layers=sorted({layer for _, layer in native["drawings"] if layer}),
        assignedLayerCount=sum(bool(g["layer"]) for g in records),
        embeddedImages=sum(g["kind"] == "image" for g in records),
    )
    return root, records, annotations, meta


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--native":
    print(json.dumps(native_data(sys.argv[2], int(sys.argv[3])), ensure_ascii=False))
