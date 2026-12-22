# 无图层 P&ID 追踪与 DSH 空图验证

从仓库根目录运行，使用仓库虚拟环境。以下示例使用本地 Tesseract 英文识别，DSH 还需要配置已授权的内网 PID_MODEL_URL。三个输出目录应使用不同的新名称。

```bash
python src/convert.py drawing.pdf --page 1 --topology --ocr --out output/program
python src/run_dsh.py drawing.pdf --page 1 --topology --ocr --empty --live --budget 36 --timeout 480 --out output/empty
python src/run_dsh.py drawing.pdf --page 1 --topology --ocr --live --budget 36 --timeout 480 --out output/review
python scripts/verify_dsh.py output/empty
python scripts/verify_dsh.py output/review
python scripts/compare_engineering.py output/program output/review
```

| 运行方式 | 起点 | 检查内容 |
|---|---|---|
| convert | 原始 PDF | 程序能直接还原哪些对象、管口、支路和有向路线 |
| run_dsh 加 --empty | 空对象和空连接，不执行自适应预建图 | DSH 选择哪些原笔，能否按原图提交，修改是否保留 |
| run_dsh 常规模式 | 对同一原图重新执行程序复核 | 从相同程序结果出发，DSH 能补上哪些原本没有的内容 |

空图模式与 --start、--with-program 互斥。raw_outlines 按区域提供原笔和独立文字位置。draft 中的 create 由 DSH 指定原笔和类型，工具检查是否读过、是否已占用、轮廓与文字是否满足规则。支持有出液短口的近圆泵、带罐体文字的卧罐、带 MAG 的矩形流量计和部分圆形仪表。选笔校验和位号识别使用程序能力。不能把自动关联的文字计成模型独立读出的位号。保留对象不会自动接通管线。

在启用 assemblies 的新会话中，DSH 可通过 raw_outlines 的 linear_only 参数筛选至少有四个顶点的折线轮廓。立式泵允许通过 `{"kind":"create","type":"pump","pens":"12,34"}` 先选泵筒再选泵头。两笔均须查看过且未被占用。工具只接受符合当前画法的同轴外形、左侧吸入和右侧排出端面、相邻的泵位号与 PUMP 文字，并核对附属轮廓。储罐可按单笔外形和独立文字识别。已保存的旧会话沿用原有规则回放。

程序可按接续框接触的原线和图层分组搜索管网，核对设备、阀门、箭头及变径轮廓。无法找到接续图形的断口保留两个端点。管线规则仍受接续框、标注形式和设备画法限制。

对无命名图层的矢量页，--topology --ocr 会保留局部文字框及多次读数。已有流程没有识别出主体和管网时，才按该类轮廓和实际端面尝试构图。管道方向来自边界、原箭头及相容的有向通路。成对省略符号和带支管的方形构件在 engineering.json 的 interpretations 内单独列出，在独立重绘中以棕色虚线表示。测点引出管单独保存，不参与输送路线。该实现尚不能通用于立式泵、多笔设备、任意接续符号和纯扫描图。

compare_engineering 只比较同一起点的程序和常规 DSH 输出。retainedEdits 会记录提示前后、选笔来源与最终保留操作，仍须对照原图逐项核实。验收结果应分别列出主体、位号、端口、测量关系、有向邻接、完整路线和跨页接续。
