"""接续同一项目内相邻图纸的工艺路线。输入为各页 --topology 输出目录。"""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from connectors import read_page, trace_pages


def load(directory):
    raw = json.loads((directory / "raw-paths.json").read_text())
    path = directory / "final.json"
    if not path.exists():
        path = directory / "graph.json"
    return read_page(raw, json.loads(path.read_text()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pages", nargs="+", type=Path)
    args = parser.parse_args()
    if len(args.pages) < 2:
        parser.error("至少需要两张图")
    result = trace_pages([load(directory) for directory in args.pages])
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
