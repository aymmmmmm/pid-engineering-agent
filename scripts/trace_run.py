"""从工程索引按 PDF 点坐标追踪无方向原笔。"""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pipe_runs import follow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("xy", nargs=4, type=float, metavar="coordinate")
    args = parser.parse_args()
    data = json.loads((args.directory / "engineering.json").read_text())
    try:
        print(
            json.dumps(
                follow(
                    data.get("unconfirmedPipeRuns", []), args.xy[:2], args.xy[2:], 0.5
                )
            )
        )
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
