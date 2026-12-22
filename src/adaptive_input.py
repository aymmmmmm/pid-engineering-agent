"""把本地 OCR 证据映射到原图坐标，和原生文字分开保存。"""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from extract_pdf import read_native
from inspect_raw_pdf import export
from vision import save


def words(tsv, scale, width, rotated):
    result = []
    for line in tsv.splitlines():
        row = line.split("\t", 11)
        if len(row) != 12 or row[0] != "5" or not row[-1].strip():
            continue
        x, y, w, h = map(int, row[6:10])
        box = [width - y - h, x, width - y, x + w] if rotated else [x, y, x + w, y + h]
        result.append(
            dict(
                text=row[-1],
                bbox=[round(v / scale, 3) for v in box],
                confidence=float(row[10]),
            )
        )
    return result


def recognize_text(pdf, page):
    import pymupdf

    if not shutil.which("tesseract"):
        raise RuntimeError("启用 --ocr 需要本机 Tesseract 和英文语言包")
    with pymupdf.open(pdf) as doc, TemporaryDirectory() as folder:
        p = doc[page - 1]
        scale = min(6, 6000 / max(p.rect.width, p.rect.height))
        pix = p.get_pixmap(
            matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY
        )
        image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        rotated = pix.width < pix.height
        if rotated:
            image = image.transpose(Image.Transpose.ROTATE_90)
        image.save(Path(folder) / "page.png")
        subprocess.run(
            [
                "tesseract",
                "page.png",
                "text",
                "-l",
                "eng",
                "--psm",
                "11",
                "-c",
                "tessedit_create_tsv=1",
            ],
            cwd=folder,
            env=dict(os.environ, OMP_THREAD_LIMIT="1"),
            check=True,
            timeout=180,
        )
        return words((Path(folder) / "text.tsv").read_text(), scale, pix.width, rotated)


def side_text(pdf, page):
    """按顺时针方向补读竖排文字，保留坐标与置信度。"""
    import pymupdf

    with pymupdf.open(pdf) as doc, TemporaryDirectory() as folder:
        p = doc[page - 1]
        scale = min(3, 8000 / max(p.rect.width, p.rect.height))
        pix = p.get_pixmap(
            matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY
        )
        image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        image.transpose(Image.Transpose.ROTATE_270).save(Path(folder) / "side.png")
        subprocess.run(
            [
                "tesseract",
                "side.png",
                "side",
                "--psm",
                "11",
                "-c",
                "tessedit_create_tsv=1",
            ],
            cwd=folder,
            env=dict(os.environ, OMP_THREAD_LIMIT="1"),
            check=True,
            timeout=180,
        )
        rows = words((Path(folder) / "side.tsv").read_text(), 1, 0, False)
        for row in rows:
            x, y, u, t = row["bbox"]
            row["bbox"] = [
                round(a / scale, 3) for a in (y, pix.height - u, t, pix.height - x)
            ]
        return rows


def extract(pdf, page, out, ocr=False, topology=False):
    try:
        raw = export(pdf, page, out)
    except ValueError as error:
        if "没有可解析的矢量绘图路径" not in str(error):
            raise
        meta = read_native(pdf, page)
        out.mkdir(parents=True, exist_ok=True)
        raw = dict(
            source=pdf.name,
            page=page,
            width=meta["width"],
            height=meta["height"],
            units="PDF points",
            origin="top-left",
            sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),
            paths=[],
            texts=meta["annotations"],
        )
    raw["adaptive"] = dict(
        version=1,
        vector=bool(raw["paths"]),
        ocr=ocr,
        words=recognize_text(pdf, page) if ocr else [],
    )
    if topology:
        raw["adaptive"]["topology"] = True
        raw["adaptive"]["assemblies"] = True
        raw["adaptive"]["composite"] = True
        raw["adaptive"]["parts"] = True
        raw["adaptive"]["ownership"] = True
        raw["adaptive"]["fieldSurvey"] = True
        if ocr and raw["paths"] and not any(p.get("layer") for p in raw["paths"]):
            raw["adaptive"]["sideText"] = side_text(pdf, page)
            from outline_text import read_regions, read_pass
            from label_runs import glyph_regions, arc_regions, split_circles

            mates = {a["id"]: b["id"] for a, b in split_circles(raw)}
            arcs = read_pass(pdf, page, raw, False, arc_regions(raw))
            for q in arcs:
                if q["field"] == "code":
                    q["mate"] = mates[q["path"]]
            raw["adaptive"]["arcText"] = arcs
            raw["adaptive"]["labelRuns"] = read_pass(
                pdf, page, raw, False, glyph_regions(raw)
            )

            raw["adaptive"]["localText"] = read_regions(pdf, page, raw)
    save(out / "raw-paths.json", raw)
    return raw
