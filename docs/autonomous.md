# 目标驱动的工程图复查

用户给出 PDF 页、目标、可选的已有工程图和调用上限。模型每次看到当前工程版本、待核问题、已取得的证据、剩余次数和可调用工具，自行选择一项行动。代码不按图号调度，不预设逐区检查路线，也不要求模型修改本来正确的图。

## 运行准备

在 Linux 上安装 Poppler、Cairo 和 Rsvg。下面的示例使用 Ubuntu 系统 Python 创建虚拟环境，以便导入系统提供的 gi 和 cairo。

```bash
sudo apt-get install poppler-utils python3-venv python3-cairo python3-gi gir1.2-rsvg-2.0 fonts-dejavu-core
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/test_agent.py -v
```

在线运行需事先将环境变量 `PID_MODEL_URL` 设成完整的 dsv41 接口地址，仅使用已获授权的图纸和服务。输出目录包含图纸、文字和原始回答，应在本机妥善保存。默认模型不使用密钥，不接受重定向。下列命令只在显式指定 `--live` 时允许发送请求。

```bash
python src/agent.py drawing.pdf --page 1 --budget 24 --out output/run --live
python scripts/review_agent.py output/run
python src/agent.py drawing.pdf --page 1 --budget 24 --out output/replay --cache output/run/responses
diff output/run/history.json output/replay/history.json
diff output/run/final.json output/replay/final.json
```

离线复算使用相同的 PDF、起始图、目标、调用上限和渲染环境。如果使用 `--start` 或 `--goal`，两次运行传入相同参数。缓存按请求内容的 SHA-256 匹配，缺失时停止。若同时指定 `--live` 和 `--cache`，只有未命中的请求访问模型。遇到网络错误，使用新的输出目录和原响应目录即可复用已完成的调用。

## 代码与职责

| 组件 | 谁作决定 | 如何检查 |
|---|---|---|
| [运行入口](../src/agent.py) | 模型按目标更新短计划，选择下一项工具 | 记录每一轮指令、返回值、图版本摘要和实际发给模型的内容类型 |
| [按版本保留证据](../src/decision.py) | 模型决定查全图、放大局部、翻原笔、量端面或追路线 | 同一版本不重复请求已有的整页观测。查询草稿与正式图分开，正式图一旦修改就清除旧检查记录 |
| [工程工具](../src/drawing_tools.py) | 模型可从已查询的几何结果逐项选取，也可在查看原笔后直接填笔号 | 要求编辑有证据。拒绝不存在的编号、不完整的阀体、错接和重复占用。一批任一项失败，整批不生效 |
| [对象写入](../src/commit_raw.py)与[整页追踪](../src/plant.py) | 模型决定保留、放弃、撤销或继续复查 | 每份草稿按更新后的对象重新计算路线。草稿视图保留前后差异，避免把正式图的问题误判成草稿仍有的问题 |
| [验收记录](../scripts/review_agent.py) | 模型自行提交完整路线、结论和遗留项 | 程序要求当前版已追踪，核对路线序列和未决项。调用上限耗尽只导出最后一个正式版本 |

模型第一次看到原图和重绘。看局部、看未归属原笔、试装、保留、撤销和放弃后会收到相应视图。其余查询可只返回结构化证据。浏览页将本地生成但未发给模型的预览标为仅发送文字。

## 验收含义

- `report.json` 中的 `stop=submitted` 表示模型主动提交，`budget` 表示达到次数上限。提交可以明确为待核。未决草稿不写入 `final.json`。
- `independent` 是脱离模型自述计算的几何和状态检查，使用与工具相同的原始数据和部分共用算法。它不能替代另行登记的工程答案。`acceptedScope` 限定在可检索主体、阀端面和已有路线。判整页通过还要求无未决草稿、无未归属原笔或文字、无未验证仪表或信号关系、路线存在且模型同样给出通过。
- 目前可编辑的类型有限。模型可以按原笔建立入口、带执行机构的阀、贴附标记、仪表短线，改已有阀接管，或恢复程序找出的主体。缺少通用的对象拆并、任意新符号建模及完整联锁验收。图框和注释也可能计入未归属项。
- 可选动作受当前证据和编辑状态限制，直接笔号提案需先查看原笔。连续两次放大或两次原笔读取后，需换一项工具再继续。检查未完成时可报待核。模型不能执行外部命令。
- `--start` 接受本程序生成的同源图。程序保留对象和端口，按 PDF 原线重建关系，无法直接导入其他系统的图模型。

[实测和失败分析](agent-results.md)
