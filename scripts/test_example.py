"""以新生成的 PDF 验证整条路线、未相交的支路及断开的出口。"""

from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


class ConversionTest(unittest.TestCase):
    def convert(self, gap):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        pdf = folder / "example.pdf"
        subprocess.run(
            [
                os.environ.get("PID_PDF_PYTHON", sys.executable),
                ROOT / "scripts/example.py",
                pdf,
                "--gap",
                str(gap),
            ],
            check=True,
        )
        subprocess.run(
            [sys.executable, ROOT / "src/convert.py", pdf, "--out", folder], check=True
        )
        self.assertTrue((folder / "viewer.html").is_file())
        raw = json.loads((folder / "raw-paths.json").read_text())
        graph = json.loads((folder / "graph.json").read_text())
        self.assertEqual(raw["sha256"], graph["source"]["sha256"])
        svg = ET.parse(folder / "reconstructed.svg")
        self.assertFalse(svg.findall(".//{*}image"))
        self.assertEqual(graph["review"], "待核")
        return graph

    def test_crossing(self):
        graph = self.convert(0)
        self.assertEqual(len(graph["objects"]), 2)
        self.assertEqual(len(graph["delivery"]), 1)
        route = graph["delivery"][0]
        self.assertTrue(route["directed"])
        self.assertEqual(route["points"], [[[160, 90], [370, 90]]])
        names = {o["id"]: o["name"] for o in graph["objects"]}
        self.assertEqual([names[k] for k in route["order"]], ["FEED", "OUT"])

    def test_disconnected(self):
        graph = self.convert(5)
        self.assertEqual(graph["delivery"], [])
        self.assertEqual(graph["links"], [])


if __name__ == "__main__":
    unittest.main()
