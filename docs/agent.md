# 分阶段原笔画实验与历史复算

新任务使用[目标驱动的工程图 Agent](autonomous.md)。本页说明保存的分阶段实验，便于核对历史数据。

## 运行范围

[单页转换](../README.md)可对本地矢量 PDF 直接运行。这里的 Agent 工作流是针对两张固定开发图的实验，使用固定页幅和来源摘要。需要事先保存的对象副本及模型响应。新克隆的仓库可以直接运行合成示例，不能凭两份新 PDF 重建过去的模型回答。

## 谁负责判断

| 步骤 | 输入、操作和判断依据 |
|---|---|
| [整页巡查](../src/raw_page.py) | 模型看到原图、当前重画、已有对象和路线，自选疑点区域 |
| [局部检查](../src/inspect_raw.py) | 先查模型给出的区域，再按程序指定的检查类型查看候选窗口 |
| [原笔画修改](../src/commit_raw.py) | 模型明确提交笔号、文字、所属对象和管口。程序按实际笔画归属、端面和接触关系验证，拒绝重复和错接 |
| [重绘与追踪](../src/plant.py) | 修改先作用于副本，重新计算整页连接和有向路线，模型决定保留或撤回 |
| [放大补查](../src/residual_view.py)和[量距](../src/portdesk.py) | 分开显示框内构件与穿框管线，提供真实端点距离。被拒绝的管口可[逐线重测](../src/reconsider.py) |
| [结果核验](../src/judge.py)与[几何对照](../src/contrast.py) | 预测完成后再对照本地原图登记。P-401 核实路线是否保留，P-501 另核原笔、端面和路线折点 |
| [导出](../src/viewer.py) | 分列模型意见、已核项和未解决事项 |

## 离线复算

在 Linux 环境安装 Cairo、GObject、Rsvg 和系统字体。复算涉及图像字节，字体、Pillow 或渲染库版本变化可能使请求摘要改变。原记录使用 Ubuntu 22.04、系统 Python 3.10、Pillow 9.0.1、PyCairo 1.20.1 和 librsvg 2.52.5。启用系统包的虚拟环境或系统 Python 需能导入 cairo、gi、PIL。

```bash
sudo apt-get install python3-cairo python3-gi python3-pil gir1.2-rsvg-2.0 fonts-dejavu-core
export PAHALA_DATA=/absolute/path/to/local-evidence
bash scripts/replay.sh
```

本地目录须包含 [输入摘要清单](../scripts/pahala.sha256) 所列的文件，以及 `原笔画纠错-20261215` 内的响应、初查、实跑、补查、量距、重测、交付目录和原始核验结果。复算写入临时目录，逐步比较视图、操作、对象图、核验结论及浏览页。缺少响应时直接停止，不发网络请求。

`src/vision.py` 保留了可选的 dsv41 请求实现。只有单独运行实验阶段脚本、显式传入 `--live`、设置 `PID_MODEL_URL` 为完整接口地址且没有已保存响应时，才会发送视图和提示。只可使用已获授权的图纸和接收端。不要把地址、密钥、实际图纸或响应写入 Git。
