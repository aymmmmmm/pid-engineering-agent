import json

from graph_view import frame
from vision import Vision, digest

HEADER = "左A为原图，右B只用当前对象重绘。蓝色实体，紫色非介质线，绿色管线，橙点为当前介质口。坐标每幅图左上0,0，右下100,100。"


def dump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


class Engineer(Vision):
    def __init__(self, opt, s, label):
        super().__init__(opt, s.name, s.name + label)
        self.original = self.image
        self.sheet = s
        self.events = []

    def see(self, g, box, stage, prompt):
        self.image = frame(self.original, self.sheet, g, box, True)
        self.size = self.image.size
        return self.ask(
            HEADER + "\n" + prompt,
            stage=stage,
            area=box,
            version=digest(dump(g).encode()),
        )
