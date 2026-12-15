# P&ID 工程对象还原与管线追踪

从单页矢量 PDF 提取文字和笔画，按原图端点组装工程对象，生成可追溯到原笔画的管线关系和有向输送路线。程序同时输出原图查看页和脱离底图的重建图，便于检查缺件与误接。

[本地转换](src/convert.py)无需模型。[工程图 Agent](src/agent.py)接受单页 PDF 和目标，可从已有工程图开始。模型选择工具、提出修改、查看试装结果并决定保留、撤销或继续调查。验收时单独检查当前版本的路线和未解决事项。[开放复查](src/discovery.py)从已有单页运行结果继续，先对照原图独立提出缺项，再自主选择区域、原笔、试改和复核。

## 快速运行

在 Linux 上使用 Python 3.10 或更高版本，并安装 Poppler 的 `pdftocairo`。以下示例使用 Ubuntu 或 Debian。示例图由脚本生成，无需下载工程图或连接模型。

```bash
sudo apt-get install poppler-utils python3-venv
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/example.py output/example.pdf
python src/convert.py output/example.pdf --page 1 --out output/demo
python scripts/test_example.py -v
```

示例图含 FEED 入口、OUT 出口和一根穿过主管中段的竖线。预期得到 2 个对象、1 条直接连接和 1 条有向路线。第二个测试让出口断开 5 个 PDF 点，预期没有贯通路线。

## 处理自己的图纸

```bash
python src/convert.py drawing.pdf --page 1 --out output/drawing
```

页码从 1 开始。为每一页指定独立输出目录，同名文件会被覆盖。默认根据原文中是否有独立的 M 选择识别规则。可通过 `--profile standard` 使用基础规则，或通过 `--profile actuator` 增加执行机构和拆分编号的识别。独立的 M 也可能是其他标注，需要结合图例确认。

| 输出 | 如何核对 |
|---|---|
| `viewer.html` | 在浏览器中点选原始路径，查看笔号、坐标和文字 |
| `raw-paths.json` | 保存来源文件摘要、页码、原始绘图命令和文字 |
| `graph.json` | 查看对象、管口、直接连接、候选路径、输送路线和非介质关系 |
| `reconstructed.svg` | 查看只按工程对象、文字及实际连接重画的图 |

坐标以页面左上角为原点，单位为 PDF 点。`objects[].paths` 和 `ports[].source` 可回查原笔号。`links` 记录程序找到的直接连接，`routes` 包含局部可达路径，`delivery` 只保留符合方向和起止对象要求的输送路线。几何相交不自动建立三通，仪表信号线不作为工艺管。图纸连通不能判断实际运行状态。

## 自主复查

在已安装 Cairo、Rsvg 和 Python 绑定的环境中，配置有权接收图纸的 dsv41 服务。在线模式会向该服务发送工程图视图、文字、工具结果和任务目标。默认不开启网络。服务地址应为完整的 Chat Completions 接口。

```bash
python src/agent.py drawing.pdf --page 1 --out output/review --budget 24 --live
python scripts/review_agent.py output/review
```

打开 `output/review/index.html` 查看每次决策。使用已有工程图时可另传 `--start output/drawing/graph.json`，文件摘要、页码和尺寸必须匹配。每次使用新的输出目录。没有授权服务时可运行 `python scripts/test_agent.py -v` 验证决策约束。

[运行条件和验收规则](docs/autonomous.md) · [Pāhala 实跑结果](docs/agent-results.md)

## 从已有结果继续查漏

```bash
python src/discovery.py output/review --out output/discovery --live --budget 24
python scripts/review_agent.py output/discovery
python src/discovery.py output/review --out output/replay --cache output/discovery/responses --budget 24
python3 -m unittest discover -s scripts -p 'test_*.py' -v
```

首个参数是上一节生成的运行目录。在线调用前确认其中的原图、提取记录和工程图属于获准发送的同一页。首答不展示漏件候选。测量工具提供原笔及尺寸，模型指定笔号、归属或端点。新类型可登记在 `report.json` 的 `proposed` 中待查。仅通过几何检查、经模型查看试改并保留的内容进入正式图。查看 `index.html` 回放操作和最终路线。

[检查范围、实测和局限](docs/discovery.md)

## 结果和局限

两张开发图从 PDF 重跑所得对象、连接和路线与保存的程序结果逐项一致，合计 54 个主对象、9 个附属构件和 5 条有向输送路线。上述数字只覆盖已核对的项目。纯扫描件、其他项目图例、复杂支路和完整信号网络仍需要单独验证。

- [阶段总结、实测结果与待核问题](docs/results.md)
- [分阶段实验与历史复算](docs/agent.md)
- [从 PDF 建图的入口](src/convert.py) · [端点追踪](src/field_solver.py) · [按原始笔画修改](src/commit_raw.py)

本仓库只包含代码、说明和用于核对输入的摘要。原始图纸、模型调用记录、生成结果和服务地址均不随仓库发布。
