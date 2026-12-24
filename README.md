# P&ID 工程对象还原与管线追踪

从单页矢量 PDF 提取文字和笔画，按原图端点组装工程对象，生成可追溯到原笔画的管线关系和有向输送路线。程序同时输出原图查看页和脱离底图的重建图，便于检查缺件与误接。

[本地转换](src/convert.py)无需模型。[工程图 Agent](src/agent.py)接受单页 PDF 和目标，可从已有工程图开始。模型选择工具、提出修改、查看试装结果并决定保留、撤销或继续调查。验收时单独检查当前版本的路线和未解决事项。[开放复查](src/discovery.py)从已有单页运行结果继续，由模型自主选择区域、原笔、试改和复核。

程序可独立复核阀体管口、圆圈段和其他附属构件，再将结果交给 DSH 自主审查。两个入口均可添加 `--with-program`。详见[同页运行、管线追踪与增益对照](docs/program-agent.md)。

[本机实验清单](docs/local-experiment.md)列出需要在有研发图和模型访问的机器上做的回归与对照。[代码审计修复与国内外技术调研](docs/audit-and-survey.md)记录了 2026 年 12 月 24 日的缺陷复现、三批修复、未修复事项，以及可借鉴的公开工作。

跨项目图纸可用 `--adaptive` 分别识别设备本体和管段，再验证端面接触。可选 `--ocr` 在本地补读英文标注。详见[架构、失败案例与 15 页复验结果](docs/adaptive.md)。

追踪有分支的工艺管线可对本地转换或 DSH 使用 `--topology`，已包含 `--adaptive`。详见[管口、分支与页内路线核对](docs/topology.md)。

[图例纠错、原笔还原与第三页验证](docs/third-page.md)记录了 North Cultus 和 Chino Valley 的研发、Newcastle Terminal 和 Lawrence 的独立盲测，以及修订前后两份知识对后续页面的影响。

[项目图册预学习、跨页复用和持续修订](docs/project-transfer.md)记录了 Palm Coast、Seaside 的研发结果，North Cultus、Chino Valley 的四种输入对照，以及两处新增泵出口的无模型复核。

[从原笔补建管段和双向追踪](docs/bidirectional.md)记录了三张研发图的管口恢复、反查和自主纠错，以及 Palm Coast 和 Seaside 的跨项目盲测。

[项目知识用于原笔建图、复合部件和路线追踪](docs/compound-recovery.md)记录了 Saco、San Diego 的研发结果，以及三个新项目的单页和图册对照。

[项目图册阅读、绘图规律修订和四组盲测](docs/project-book.md)说明如何查图例、从重复结构归纳规则、在同一原册跨页更新知识，并对照单页和图册识别结果。

[管口选路、部件归属与分支纠错](docs/branch-recovery.md)记录了两页研发图和 Preble、Des Moines 两个新项目的四组结果。

使用 `--stepwise` 可让 DSH 分批从管口出发，自选分支、拆分复合原笔、修订中间件。参见[逐段追踪、四组盲测与最短路线复核](docs/stepwise-tracing.md)。

DSH 可拆分、合并已读笔组，从管口逐段选择分支并修订部件类别。参见[原笔重组、逐段追踪与四组盲测](docs/ports-and-symbols.md)。

DSH 可以先保存无号主体，再分步核实中间件、管口和位号。参见[原笔组合、分步建图与新项目盲测](docs/sketch-journey.md)。

没有主体候选时，可让 DSH 从原笔查找泵壳、检查相交笔并按试装结果纠错。参见[原笔建图与四组盲测](docs/ink-route.md)。

DSH 还可自行选择从泵壳到出口的原笔顺序，复查阀件、跨线留白和交点。参见[原笔选线、同工具对照和新项目盲测](docs/line-map.md)。

DSH 可核实已有泵壳的部件、位号和排出口，沿实管选择主管方向并核对页内接续框。参见[泵排出路线、纠错和新项目盲测](docs/process-walk.md)。

同一项目的相邻图纸可以用 [trace_pages.py](scripts/trace_pages.py) 按接续号、图号和方向串联。参见 [Port Orchard 跨页路径、首次盲测和复测](docs/cross-page.md)。

DSH 可以按原笔补录泵驱动和取压支路，检查主管上漏画的带位号阀门。参见[选笔、修复与自主发现核对](docs/agent-branches.md)。从已修改图继续核查可使用 `run_dsh.py --topology --start 上次输出目录/final.json`。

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

## 使用 DSH 自主复查

运行时由 DeepSeek Harness 管理会话，dsv41 查看工程图并选择本地 MCP 工具。[工程复查 Skill](skills/pid-review/SKILL.md) 随会话加载。Codex 教师仅在研发时对照原 PDF 和已完成的运行记录，不参与在线决策，也不向学生发送参考答案。使用经过授权的图纸和服务，将环境变量 `PID_MODEL_URL` 设为完整的 Chat Completions 接口地址。

在 Linux 上使用系统 Python 建立可访问 Cairo 的环境。

```bash
sudo apt-get install poppler-utils python3-venv python3-cairo python3-gi gir1.2-rsvg-2.0 fonts-dejavu-core
/usr/bin/python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r requirements-dsh.txt
python src/run_dsh.py drawing.pdf --page 1 --out output/review --budget 28 --live
python scripts/review_agent.py output/review
python scripts/verify_dsh.py output/review
```

打开 `output/review/index.html` 查看操作、原笔和最终图。最后一条命令仅离线回放本次 MCP 操作。复验需要与实跑一致的渲染环境。原始请求的返回、图像、工程对象和位号均留在运行目录，勿上传到仓库。

`agent.py --live` 同样走 DSH，可传入与 PDF 匹配的起始图。`discovery.py --live` 从上一份运行目录继续复查。两者的 `--cache` 只用于旧实验的离线重放，无法与 DSH 实跑混用。模型不可用时退出并保存已生成的记录。

```bash
python src/agent.py drawing.pdf --start output/drawing/graph.json --out output/from-graph --live
python src/discovery.py output/review --out output/continued --live
python -m unittest discover -s scripts -p 'test_*.py' -v
```

[DSH 工具与教师核对方法](docs/autonomous.md) · [自主复查与正式图验收](docs/formal-review.md) · [候选外自主修复实测](docs/independent-review.md) · [DSH 两页实测](docs/dsh-results.md) · [历史自主复查](docs/agent-results.md) · [历史开放复查](docs/discovery.md)

## 结果和局限

两张开发图从 PDF 重跑所得对象、连接和路线与保存的程序结果逐项一致，合计 54 个主对象、9 个附属构件和 5 条有向输送路线。上述数字只覆盖已核对的项目。纯扫描件、其他项目图例、复杂支路和完整信号网络仍需要单独验证。

- [阶段总结、实测结果与待核问题](docs/results.md)
- [分阶段实验与历史复算](docs/agent.md)
- [从 PDF 建图的入口](src/convert.py) · [端点追踪](src/field_solver.py) · [按原始笔画修改](src/commit_raw.py)

本仓库只包含代码、说明和用于核对输入的摘要。原始图纸、模型调用记录、生成结果和服务地址均不随仓库发布。
