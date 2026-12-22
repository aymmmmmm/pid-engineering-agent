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

启用 --topology 的新会话还支持多笔泵体和分段仪表。用 raw_outlines 查询局部原笔，保留 linear_only=false。按原图选择已查看且未占用的原笔，向 draft 提交 kind=create。pens 用英文逗号分隔，逐笔列出，最多 16 笔。设备类型和原笔号由 DSH 选择，程序核验部件关系、端面与文字归属。提交的 tag 如与证据不符，操作会被拒绝。通过后仍需检查草稿并确认保留。

| 设备画法 | DSH 选择的原笔 | 程序检查 |
|---|---|---|
| 窄矩形分腔泵 | 外壳和中间横隔线 | 两个错位接管、下方泵号和 PUMP 文字 |
| 长轴泵 | 右侧出液的泵头、一笔双竖轴、连续泵级、出口短管和法兰 | 同轴、接触、外接水平管及泵头内的位号 |
| 三行位号仪表 | 完整圆形轮廓 | 圆内的区域编号、仪表代号和编号 |
| 分成上下圆弧的仪表 | 同一圆的上下两笔 | 同心、半径和两行局部 OCR 原文 |

自动建图按相同证据尝试组合。空图模式保留原图与文字，跳过自动组合。程序附加的位号和管口不算作 DSH 独立识读和独立选取的管口。通过检查的组合只覆盖表中画法。其他部件排列、左向出口、缺失法兰、缺失文字和成组位号仍可能漏识别。

程序可按接续框接触的原线和图层分组搜索管网，核对设备、阀门、箭头及变径轮廓。无法找到接续图形的断口保留两个端点。管线规则仍受接续框、标注形式和设备画法限制。

对无命名图层的矢量页，--topology --ocr 会保留局部文字框及多次读数。已有流程没有识别出主体和管网时，才按该类轮廓和实际端面尝试构图。管道方向来自边界、原箭头及相容的有向通路。成对省略符号和带支管的方形构件在 engineering.json 的 interpretations 内单独列出，在独立重绘中以棕色虚线表示。测点引出管单独保存，不参与输送路线。

## 部件、位号和管口

启用 parts 的页面可用 part_map 查看闭合轮廓、相接线端、上下对齐的位号及可能的驱动组件。该工具会给出几何分组提示。空图只保证起始对象与连接为空。统计模型无提示选笔时，需要另查 history.json 中的工具调用顺序。

DSH 可在 draft 中用 build 提交一笔或多笔首尾相接的闭合边界。示例中的笔号仅用于说明字段。

```json
{"kind":"build","type":"tank","pens":"1-4","in":5,"out":6,"parts":{"internal":"7","support":"9"}}
```

| 字段 | 核对依据 |
|---|---|
| pens | 按原笔端点检查能否围成单一闭环，拒绝断开、重复和已占用的笔 |
| parts | internal 表示内部部件，support 和 nozzle 分别表示接触外壳的支撑和接管。电机与轴另用 motor 指向泵，不作为介质连接 |
| tag | 核对类别、主体内或下方的对齐位置、唯一性和文字占用。同类标签唯一时可自动关联 |
| in、out | 外接管原笔的端点必须实接外壳或接管。浸没式泵满足位号、形状和容器范围条件时，入口允许填 bottom |

engineering.json 中的 parts 保留部件原笔号。portBasis 为 selected 时，进出口方向由调用者选择，程序只验证接触位置。程序自动组合仅覆盖有驱动和独立位号的部分浸没泵，以及带 P 字形、左入上出的部分圆泵。单环检查不能处理所有带法兰、泵级或开口的外壳。

## 未确认管段

若无已确认管网且原笔均无命名图层，程序从正交实线提取局部管段。启用 parts 的页面允许连接不同线宽的实接原笔，记录 widths，在三通处分段。通过重复表格行、列及图框角部识别的区域列入 excludedTables，完整落在其中的线会被排除。分图标题、尺寸线和仪表信号仍可能进入结果。线的中间交叉不接通，缺口两侧不自动连线。该过程不依赖泵、阀或其他对象已被识别。工程索引 engineering.json 的 unconfirmedPipeRuns 保存未被实体和已确认连接占用的局部线段。紫色表示待核，图框、表格和非工艺线可能误入。它们不参与有向输送路线计数。

从工程索引按起止点的 PDF 点坐标查询。起止点可以位于一条可唯一确定的直段内部，坐标原点为左上角。下例使用本地 Vermillion 第 55 页开发输出，沿三泵汇合的主管追到流量计前。

```bash
python scripts/trace_run.py output/composite-blind-8ad57c49/retest/program-55 517.92 719.04 1245.96 1055.76
```

命令返回沿途坐标和原笔编号。directed 为 false，表示流向未核实。存在多条可行路径或缺少连续原笔时不选择路线。

compare_engineering 只比较同一起点的程序和常规 DSH 输出。retainedEdits 会记录提示前后、选笔来源与最终保留操作，仍须对照原图逐项核实。验收结果应分别列出主体、位号、端口、测量关系、有向邻接、完整路线和跨页接续。
