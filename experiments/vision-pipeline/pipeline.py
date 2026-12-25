"""整页还原流程（2026-12-25 起连线前做外框贴靠和端头延伸）：一页矢量 PDF 进，对象和连接出。不看真值，不带针对某页的参数。

步骤（每步调用同目录下已固定的脚本）：
1. 程序读 PDF，得到笔画和文字层（P&ID 仓库云端分支的 convert.py）。
2. dsv41 分块看图识别对象（vision_direct.py；它自己判断的连接不采用）。
3. 用文字层里没有归属的位号让模型定点补认（tag_recover.py）。
4. 把小对象的外框贴到图上的小图形（snap_boxes.py）。
5. 程序从笔画提线、渲染后提线，两套线网各先做端头延伸（extend_ends.py），再各求一次连接，取并集
   （第 4、5 步都由 refine_and_link.py 完成）。

用法：python pipeline.py <单页 PDF> <输出目录>
结果在 <输出目录>/final/graph.json。
"""

import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
CONVERT = str(Path(__file__).resolve().parents[2] / "src" / "convert.py")


def run(*args):
    done = subprocess.run([PY, *map(str, args)], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"失败：{' '.join(map(str, args))}\n{done.stderr[-2000:]}")
    return done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""


def main():
    pdf, out = Path(sys.argv[1]), Path(sys.argv[2])
    started = time.time()
    run(CONVERT, pdf, "--out", out / "program")
    raw = out / "program" / "raw-paths.json"
    run(HERE / "vision_direct.py", pdf, out / "vision")
    print("补认：", run(HERE / "tag_recover.py", pdf, raw, out / "vision" / "graph.json", out / "recover" / "graph.json")[:200])
    print("连线：", run(HERE / "refine_and_link.py", pdf, raw, out / "recover" / "graph.json", out / "final", "--keep-boxes", "--extend", "--snap"))
    print(f"耗时 {time.time() - started:.0f} 秒")


if __name__ == "__main__":
    main()
