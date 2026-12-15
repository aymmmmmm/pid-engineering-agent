"""生成一张无外部数据的矢量测试图。竖线在管段中间交叉，交点没有管口。"""

import argparse
from pathlib import Path

import pymupdf


def create(path, gap=0):
    with pymupdf.open() as doc:
        page = doc.new_page(width=500, height=180)
        for left, text, pos in [(90, "FEED", 38), (360, "OUT", 438)]:
            page.draw_polyline(
                [
                    (left, 80),
                    (left + 60, 80),
                    (left + 70, 90),
                    (left + 60, 100),
                    (left, 100),
                    (left + 10, 90),
                    (left, 80),
                ],
                width=1,
            )
            page.insert_text((pos, 94), text, fontsize=10)
        page.draw_line((160, 90), (370 - gap, 90), width=2)
        page.draw_line((230, 30), (230, 150), width=2)
        path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(path)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--gap", type=int, choices=(0, 5), default=0)
    args = p.parse_args()
    create(args.file, args.gap)
