"""事后几何对照。只从现有仪表、M框和原笔位置独立检索，不读模型提交、检查器或参考。"""

import sys
from pathlib import Path

from plant import short
from raw_page import Source
from runtime import center
from sheet import points
from vision import save


def scan(n):
    s = Source(n)
    g = s.start(n + "现图")
    markers = []
    links = []
    instruments = [o for o in g["objects"] if o["kind"] == "instrument"]
    valves = [o for o in g["objects"] if o["kind"] == "valve"]
    for o in instruments:
        x, y, b, c = o["bbox"]
        for i, p in s.paths.items():
            u, v, r, t = p["bbox"]
            if (
                abs(v - c) > 0.5
                or abs((u + r - x - b) / 2) > 0.5
                or not 3 < r - u < 16
                or not 3 < t - v < 16
            ):
                continue
            edges = points(p)
            if len(set(edges)) != 3 or edges[0] != edges[-1]:
                continue
            group = [
                k
                for k, q in s.paths.items()
                if u - 0.1 <= q["bbox"][0] <= q["bbox"][2] <= r + 0.1
                and v - 0.1 <= q["bbox"][1] <= q["bbox"][3] <= t + 0.1
            ]
            if i != min(group):
                continue
            tip = min(edges, key=lambda pt: abs(pt[0] - center(p["bbox"])[0]))
            markers.append(
                [
                    short(o["id"]),
                    sorted(group),
                    "up" if tip[1] == v else "down",
                    "open" if p["fill"] == "none" else "solid",
                ]
            )
        for valve in valves:
            a = valve["actuator"]
            for i, p in s.paths.items():
                if abs(p["bbox"][0] - b) > 0.5 or abs(p["bbox"][2] - a[0]) > 0.5:
                    continue
                if (
                    len(points(p)) == 2
                    and abs(p["bbox"][1] - (y + c) / 2) < 0.5
                    and abs(p["bbox"][3] - center(a)[1]) < 0.5
                ):
                    links.append([short(o["id"]), short(valve["id"]), i])
    return dict(markers=markers, wires=links)


def compare(root, evidence):
    """预测结束后，按原笔号和所有属性求交集。登记范围以外的项不计错。"""
    import json

    def read(path):
        return json.loads(path.read_text())

    scan_result = read(root / "事后扫描.json")
    stages = read(root / "核验.json")
    ref = read(evidence / "参考.json")
    comparison = {}
    for page, fields in scan_result.items():
        case = stages[page + "现图"]
        for kind, rows in fields.items():
            if (page, kind) in [("P401", "wires"), ("P501", "markers")]:
                if rows:
                    comparison[page + kind] = dict(outsideScope=rows)
                continue
            expected = ref["triangles" if kind == "markers" else "wires"]
            found = list(case.values())[-1][kind]
            comparison[page + kind] = dict(
                expected=len(expected),
                initial=case["起点"][kind],
                both=[r for r in expected if r in rows and r in found],
                agentOnly=[r for r in expected if r not in rows and r in found],
                scanOnly=[r for r in expected if r in rows and r not in found],
                missed=[r for r in expected if r not in rows and r not in found],
                unverifiedScan=[r for r in rows if r not in expected],
            )
    save(root / "归因.json", comparison)


if __name__ == "__main__":
    save(Path(sys.argv[1]) / "事后扫描.json", {n: scan(n) for n in ("P401", "P501")})
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
