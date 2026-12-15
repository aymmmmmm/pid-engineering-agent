"""只在离线运行。已登记笔画应可表达，错误的归属和越界接管必须被拒。"""

import unittest

from commit_raw import apply
from plant import PAGE, paths
from raw_page import Source
from vision import DOC, read

REF = read(DOC / "原笔画纠错-20261215/参考.json")


class RawTest(unittest.TestCase):
    def test_marker(self):
        s = Source("P401")
        g = s.start("P401现图")
        for k, b, t, v in REF["triangles"]:
            a = dict(kind="mark", owner=k, tip=t, fill=v, body=b, why="测试")
            for wrong in [
                dict(a, body=b[:-1]),
                dict(a, owner="E303"),
                dict(a, tip="bad"),
            ]:
                with self.assertRaises(ValueError):
                    apply(s, g, PAGE, wrong)
            g = apply(s, g, PAGE, a)
        self.assertEqual(len(paths(g)), 3)

    def test_wire(self):
        s = Source("P501")
        g = s.start("P501现图")
        for k, v, i in REF["wires"]:
            a = dict(kind="wire", instrument=k, valve=v, body=[i], why="测试")
            with self.assertRaises(ValueError):
                apply(s, g, PAGE, dict(a, body=[2640]))
            g = apply(s, g, PAGE, a)
        self.assertEqual(len(g["instrumentLinks"]), 4)
        self.assertEqual(len(paths(g)), 2)

    def test_process(self):
        s = Source("P501")
        for case in ("P501历史", "P501错接"):
            g = s.start(case)
            if case == "P501历史":
                i, w, k = REF["terminal"]
                g = apply(
                    s,
                    g,
                    PAGE,
                    dict(kind="inlet", body=[i], words=w, lines=[k], why="测试"),
                )
            for k, b, w, ports in REF["valves"]:
                a = dict(
                    kind="valve",
                    body=b,
                    words=[w],
                    lines=ports,
                    why="测试",
                    replace=k if case == "P501错接" else None,
                )
                for wrong in [
                    dict(a, body=b[1:]),
                    dict(a, lines=ports + [2640]),
                    dict(a, words=[]),
                ]:
                    with self.assertRaises(ValueError):
                        apply(s, g, PAGE, wrong)
                g = apply(s, g, PAGE, a)
            self.assertEqual(sorted(paths(g)), sorted(t[0] for t in REF["routes"]))


if __name__ == "__main__":
    unittest.main()
