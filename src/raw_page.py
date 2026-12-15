"""运行时只拿当前工程副本、PDF 原始笔画及线段。"""

from engineer import Engineer, dump
from field_geometry import infrastructure
from plant import PAGE, inventory, paths, rebuild, short
from sheet import native, number
from vision import DOC, args, read

LAST = DOC / "整页工程复查-20261215"
CASES = {
    "P401现图": "P401保护",
    "P501现图": "P501保护",
    "P501历史": "P501原存",
    "P501错接": "P501扰动",
}


class Source:
    def __init__(self, name):
        self.name = name
        raw = read(native(name))
        self.paths = {
            number(p["id"]): p
            for p in raw["paths"]
            if p["kind"] == "path" and p["commands"]
        }
        self.words = {
            number(t["id"]): t for t in raw["texts"] if t["source"] == "PDF text"
        }
        _, self.lines = infrastructure(raw)

    def start(self, label):
        g = read(LAST / "起点" / (CASES[label] + ".json"))
        if g != rebuild(self, g["objects"]):
            raise ValueError("起始图与追踪结果不一致")
        return g


def by_id(g):
    return {short(o["id"]): o for o in g["objects"]}


def diagnosis(opt):
    for case in CASES:
        s = Source(case[:4])
        g = s.start(case)
        v = Engineer(opt, s, case[4:])
        query = (
            """自行巡查本页。工程图可能正确也可能有问题。查看设备、仪表、连接符号与管口。列出原图确有、右图漏掉或接错的具体事实。对象表为[ID,类型,位号和文字,中心,实际接管笔号,所属对象]。同一物理端点看不清要保留不确定性。不要把标题栏、图框列为错误。
本次未提供补件候选。按优先级选最多6个局部复查区域，用全页百分比刻度。返回 {"inspect":[{"rect":[左,上,右,下],"why":"对象位置或ID、怀疑的具体错误"}]}。
当前记录 """
            + dump(inventory(g, PAGE))
            + "。已有有向路径 "
            + dump(paths(g))
        )
        v.see(g, PAGE, "独立看图", query)


if __name__ == "__main__":
    diagnosis(args())
