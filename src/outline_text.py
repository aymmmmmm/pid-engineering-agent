"""用局部高分辨率补读轮廓内的文字，保留每次 OCR 原文和范围。"""

from collections import defaultdict
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image
from field_geometry import segment
from runtime import center, dimensions, union


def regions(raw, wide):
    w, h = raw["width"], raw["height"]
    scale = max(w, h) / 1200
    title = []
    for p in raw["paths"]:
        box = p["bbox"]
        x, y = center(box)
        a, b = dimensions(box)
        if (
            x > 0.90 * w
            and y > 0.90 * h
            and p["fill"] != "none"
            and 3 * scale < b < 14 * scale
            and a < 14 * scale
        ):
            title.append(box)
        if min(a, b) < 5 * scale or p["dash"] or p["fill"] != "none":
            continue
        vs = segment(p)
        if (
            len(vs) == 7
            and 2.4 * b < a < 10 * b
            and vs[0] == vs[-1]
            and abs(vs[0][0] - vs[4][0]) < 0.05 * b
        ):
            yield (
                p["id"],
                "frame",
                [
                    box[0] + b * 0.50,
                    box[1] + b * 0.11,
                    box[2] - b * 0.50,
                    box[3] - b * 0.11,
                ],
            )
        if (
            len(vs) > 18
            and 0.9 < b / a < 1.1
            and vs[0] == vs[-1]
            and 9 * scale < a < 44 * scale
        ):
            if wide:
                yield (
                    p["id"],
                    "upper",
                    [x - 0.36 * a, y - 0.395 * b, x + 0.36 * a, y - 0.045 * b],
                )
                yield (
                    p["id"],
                    "wide",
                    [x - 0.39 * a, y + 0.055 * b, x + 0.39 * a, y + 0.355 * b],
                )
            else:
                yield (
                    p["id"],
                    "letters",
                    [x - 0.33 * a, y - 0.33 * b, x + 0.33 * a, y - 0.01 * b],
                )
                yield (
                    p["id"],
                    "digits",
                    [x - 0.35 * a, y + 0.06 * b, x + 0.35 * a, y + 0.37 * b],
                )
        if len(vs) > 18 and 1.6 < a / b < 6 and 20 * scale < b < 155 * scale:
            yield (
                p["id"],
                "center",
                [x - 0.16 * a, y + 0.032 * b, x + 0.16 * a, y + 0.128 * b],
            )
    # 图签中同一行的矢量字形。
    rows = []
    for box in sorted(title, key=lambda b: center(b)[1]):
        if not rows or abs(center(rows[-1][0])[1] - center(box)[1]) > 1.5 * scale:
            rows.append([])
        rows[-1].append(box)
    for i, row in enumerate(rows):
        if len(row) >= 4:
            x, y, r, b = union(row)
            yield (
                "title-" + str(i),
                "title",
                [x - scale, y - scale, r + scale, b + scale],
            )


def read_regions(pdf, page, raw):
    primary = read_pass(pdf, page, raw, False)
    if any(r["field"] == "digits" for r in primary):
        primary.extend(
            r
            for r in read_pass(pdf, page, raw, True)
            if r["field"] in ("upper", "wide")
        )
    return primary


def read_pass(pdf, page, raw, wide, extra=None):
    import pymupdf
    from adaptive_input import words

    from itertools import islice

    boxes = list(islice(extra if extra is not None else regions(raw, wide), 500))
    if not boxes:
        return []
    evidence = [dict(path=k, field=f, bbox=b, reads=[]) for k, f, b in boxes]
    with pymupdf.open(pdf) as doc, TemporaryDirectory() as tmp:
        display = doc[page - 1].get_displaylist()
        for scale in (8, 10, 12):
            for start in range(0, len(boxes), 100):
                batch = boxes[start : start + 100]
                canvas = Image.new("L", (530, 70 * len(batch)), 255)
                for j, (k, field, b) in enumerate(batch):
                    pix = display.get_pixmap(
                        clip=pymupdf.Rect(b),
                        matrix=pymupdf.Matrix(scale, scale),
                        colorspace=pymupdf.csGRAY,
                        alpha=False,
                    )
                    if not pix.width or not pix.height:
                        continue
                    im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
                    im.thumbnail((490, 48))
                    canvas.paste(im, (15, 70 * j + (70 - im.height) // 2))
                canvas.save(Path(tmp) / "patches.png")
                result = subprocess.run(
                    [
                        "tesseract",
                        "patches.png",
                        "stdout",
                        "-l",
                        "eng",
                        "--psm",
                        "6",
                        "-c",
                        "tessedit_char_whitelist=0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-"
                        + (
                            "abcdefghijklmnopqrstuvwxyz"
                            if any(b[1] == "number" for b in batch)
                            else ""
                        ),
                        "tsv",
                    ],
                    cwd=tmp,
                    env=dict(os.environ, OMP_THREAD_LIMIT="1"),
                    capture_output=True,
                    check=True,
                    timeout=120,
                )
                rows = defaultdict(list)
                for word in words(result.stdout.decode(), 1, 530, False):
                    rows[int(center(word["bbox"])[1] // 70)].append(word)
                for j in range(len(batch)):
                    evidence[start + j]["reads"].append(
                        "".join(t["text"] for t in rows[j])
                    )
    return evidence
