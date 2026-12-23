"""保留同一行中相邻的编号和释义。按字高判断行与列，返回原页定位框。"""

import re
import subprocess
from shutil import which

import pymupdf as fitz

from commit_raw import require


def pair_rows(words, width, height):
    pairs = []
    words = sorted(words, key=lambda w: (w[0], w[1]))
    for left, top, right, bottom, label in words:
        code = label.upper().strip(" .:()")
        h = bottom - top
        if h <= 0 or not re.fullmatch(r"[A-Z][A-Z0-9]{1,8}(?:-X{2,6})?", code):
            continue
        line = []
        edge = right
        for x, y, u, v, text in words:
            if (
                x < right - 0.05 * h
                or abs((y + v - top - bottom) / 2) > 0.4 * h
                or not 0.53 * h < v - y < 1.85 * h
            ):
                continue
            if x - edge > (1.1 if line else 13) * h:
                break
            if not line and x - edge < 0.75 * h:
                break
            if x < edge - 0.1 * h:
                continue
            line.append(text)
            edge = u
            if len(line) >= 7:
                break
        if not line:
            continue
        value = " ".join(line)
        if not re.search(r"[A-Za-z]{2,}|\d+[–—-]\d+", value):
            continue
        area = [
            round(100 * p / total, 2)
            for p, total in [
                (left, width),
                (top, height),
                (edge, width),
                (bottom, height),
            ]
        ]
        pairs.append(dict(code=code, value=value, box=area))

    def priority(r):
        return (
            not bool(re.search(r"PUMP|VALVE|MOTOR|\d+[–—-]\d+", r["value"], re.I)),
            not r["code"].endswith("XX"),
            r["box"][1],
            r["box"][0],
        )

    return sorted(pairs, key=priority)


def read_rows(page):
    words = [
        (*tuple(fitz.Rect(w[:4]) * page.rotation_matrix), w[4])
        for w in page.get_text("words")
    ][:5000]
    if len(words) > 240 or not which("tesseract"):
        return "PDF", pair_rows(words, page.rect.width, page.rect.height)
    factor = min(5, 4400 / max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=fitz.Matrix(factor, factor), colorspace=fitz.csGRAY)
    try:
        proc = subprocess.run(
            ["tesseract", "stdin", "stdout", "--psm", "11", "tsv"],
            input=pix.tobytes("png"),
            capture_output=True,
            timeout=100,
        )
    except subprocess.TimeoutExpired:
        return "超时", []
    words = []
    for line in proc.stdout.decode(errors="replace").splitlines()[1:]:
        fields = line.split("\t")
        if len(fields) != 12 or fields[0] != "5" or float(fields[10]) < 48:
            continue
        x, y, w, h = map(int, fields[6:10])
        words.append((x, y, x + w, y + h, fields[11]))
    return "OCR", pair_rows(words[:5000], pix.width, pix.height)


def select_rows(data, rect, previous=()):
    method, rows = data
    left, top, right, bottom = rect
    visible = [
        r
        for r in rows
        if left <= r["box"][0]
        and r["box"][2] <= right
        and top <= r["box"][1]
        and r["box"][3] <= bottom
    ]
    claims = {key for item in previous for key, _ in assignments(item["rule"])}
    visible.sort(key=lambda r: r["code"].split("-")[0] not in claims)
    return dict(method=method, rows=visible[:56])


def assignments(rule):
    return re.findall(
        r"(?<![A-Z])([A-Z]{2,8})(?:-X{2,6})?\s*[=＝]\s*([A-Z][A-Z0-9 /&–—-]*?)(?=\s+(?:[A-Z]{2,8}(?:-X{2,6})?\s*[=＝])|[^A-Z0-9 /&–—-]|$)",
        rule,
    )


def normalized(value):
    return re.sub(r"[–— -]+", " ", value.upper()).strip(" .")


def conflicts(rows, rule):
    for key, value in assignments(rule):
        candidates = [r["value"] for r in rows if r["code"].split("-")[0] == key]
        if candidates and not any(
            normalized(value) == normalized(t) for t in candidates
        ):
            yield f"{key} 的英文释义与同行原文 {candidates[:3]} 不同，请放大核实原图，按原文引用或降为待核"


def citations(refs, viewed, rule, state):
    cells = []
    for ref in refs:
        table = viewed[ref["step"]]["result"].get("table", {})
        for row in table.get("rows", []):
            label = row["code"].split("-")[0]
            if re.search(r"(?<![A-Z])" + re.escape(label) + r"(?![A-Z])", rule, re.I):
                cell = dict(page=ref["page"], method=table["method"], **row)
                if cell not in cells:
                    cells.append(cell)
    if state == "图例":
        for message in conflicts(cells, rule):
            require(False, message)
    return cells[:12]
