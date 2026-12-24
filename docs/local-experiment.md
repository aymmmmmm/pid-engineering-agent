# 本机实验清单

这份清单列出需要在保存研发图、且能访问 DSH 的机器上做的四件事。前两件不调用模型。每一步写明要记录什么，以及结果出来后怎么判断。

分支是 `claude/youthful-mendel-2544t7`。云端环境没有研发图，也没有模型访问，下面的命令都没有在真实会话上跑过；入口和参数已按代码核对。

## 准备

```bash
git fetch origin claude/youthful-mendel-2544t7
```

```bash
git checkout claude/youthful-mendel-2544t7
```

```bash
python -m pip install -r requirements.txt -r requirements-dsh.txt
```

```bash
python -m unittest discover -s scripts -p 'test_*.py'
```

- 云端是 254 个用例无失败，另有 11 个因缺少 Rsvg 无法运行。本机装有 Rsvg 时应全部通过。
- 有失败先停下，把失败的用例名发回来。

## 一、研发图回归（不调用模型）

目的：确认本分支的修复没有改坏原先正确的结果。

```bash
git worktree add ../pid-main main
```

```bash
python scripts/fingerprint.py run 研发图目录 --out before.tsv --mode default --mode adaptive --mode topology --src ../pid-main/src
```

```bash
python scripts/fingerprint.py run 研发图目录 --out after.tsv --mode default --mode adaptive --mode topology
```

```bash
python scripts/fingerprint.py diff before.tsv after.tsv
```

记录：`diff` 的全部输出。

判断：

- 没有行不同：修复对研发图无影响，可以合并。
- 有行不同：逐行对照原图。预期会出现的变化有三类，见 [audit-and-survey.md](audit-and-survey.md) 的"会改变已有结果的地方"：三段折线和多子路径粗线成为管线、重复轮廓少一个对象、切向出口被认出。
- 不在这三类里的变化，或对象、送达路线减少的页，把那几行发回来。
- 原先 0 个对象、现在有对象的页，`source.recogniser` 若为 `tag`，是位号驱动识别接手了，需要单独看图核对。

## 二、旧会话的拒绝统计（不调用模型）

目的：找出校验器拒得最多的判据，回答"独立增益为 0 是不是因为正确答案被拒"。

```bash
python scripts/rejections.py 存放历次会话的目录 --out rejections.json --top 20
```

记录：终端输出的前 20 条，以及 `rejections.json`。

判断：

- 只看带 `*` 的证据类。流程类和参数类是调用次序或写法问题，与图无关。
- 对次数最多的 3 到 5 条证据类判据，各抽 5 次拒绝，打开对应会话的原图和该步的视图，判断模型提交的是不是对的。
- 某条判据多数情况下拒绝的是正确答案：这条校验器要放宽或重写，把判据文字和例子发回来。
- "重复"列高而"后来通过"列低的判据：模型被拒后不知道怎么改，需要在拒绝文字里补上差多少。
- 证据类拒绝大多是对的：问题不在校验器，转去看模型拿到的信息够不够。

## 三、位号页面上的 Agent 对照（调用模型）

目的：程序认不出的无名设备和信号线，模型能不能自己收进图里。这是目前唯一一处程序起点和可达上限都量过的地方。

取公开图和真值：

```bash
git clone --depth 1 https://github.com/hkoziolek/DiagEx-Repro ../DiagEx-Repro
```

设置模型地址：

```bash
export PID_MODEL_URL=你的已授权地址
```

每次运行，把 `N` 换成 1、2、3：

```bash
python src/run_dsh.py ../DiagEx-Repro/tests/p-ids-public/tennessee1.pdf --page 1 --out output/tep-N --budget 28 --live
```

```bash
python scripts/verify_dsh.py output/tep-N
```

```bash
python scripts/score_public.py output/tep-N/start.json ../DiagEx-Repro/eval/datasets/tennessee1/graph.truth.json > output/tep-N-start.json
```

```bash
python scripts/score_public.py output/tep-N/final.json ../DiagEx-Repro/eval/datasets/tennessee1/graph.truth.json > output/tep-N-final.json
```

三次跑完后：

```bash
python scripts/rejections.py output --out output/tep-rejections.json
```

注意：

- 不要加 `--adaptive`、`--topology` 或 `--with-program`。位号驱动识别只在默认入口启用，另外三种组合没有试过。
- `dsh.json` 的 `availableTools` 里应当有 `leftovers`，并有 `taggedNote` 字段。没有就说明没走到位号页面，先停下。
- `start.json` 的读数三次应当完全相同，它不依赖模型。

参照读数（云端量得）：

| | 设备和阀 | 无向连接 F1 |
|---|---|---|
| 程序起点 | 20 个中 15 个 | 0.645 |
| 人工写出四条收编调用后 | 20 个中 19 个 | 0.824 |

记录：三次的 `final` 读数、每次用掉的请求数、是否正常提交、`tep-rejections.json`。

判断：

- 三次的连接 F1 都明显高于 0.645 且接近 0.824：模型能独立完成这部分，这是第一处可归因的独立增益。
- 高于起点但离 0.824 远：看 `history.json` 里收了哪几个、漏了哪几个，以及漏掉的是没看到还是被拒了。
- 与起点持平：看模型有没有调用 `leftovers`。没调用是提示问题；调用了却没有 `adopt`，是模型看图后不敢判断，或者列表的信息不够。
- 低于起点：模型收了不该收的图形，例如反应器内部的盘管。把那几步发回来，校验要加严。
- 三次之间的差超过它们与起点的差：不下结论，加跑到 5 次。
- TEP 图是这套工具的研发图。它上面的好结果只说明机制走得通，不说明陌生图纸上的表现。

同样的命令可以换成 `dexpi-reference.pdf` 和 `eval/datasets/dexpi-reference/graph.truth.json`。它的程序起点是设备 9 个中 8 个、连接 F1 0.444；它的信号线候选目前为空，可收的只有无名的沿线图形。

## 四、换一张没见过的矢量图（调用模型）

目的：前面两张图都参与了开发，需要一张新图量真实表现。

- 选一张不是本项目研发图、也不是 TEP 和 DEXPI 的矢量 P&ID。先确认它是矢量：

```bash
python -c "import pymupdf,sys; p=pymupdf.open(sys.argv[1])[0]; print(len(p.get_drawings()), len(p.get_images()), len(p.get_text('words')))" 新图.pdf
```

  第一个数是几百以上、第三个数不为 0 才能用。位号驱动识别依赖文字层，文字被转成曲线的图不适用。

```bash
python src/convert.py 新图.pdf --out output/new-program
```

- 先只看程序结果 `output/new-program/graph.json` 和 `reconstructed.svg`，人工数三个数：图上有位号的设备和阀共多少、认出多少、认错多少。
- 再按第三节的命令跑 3 次会话。没有真值时，记录模型收编了哪些图形，人工逐个判对错。

判断：

- 程序在新图上认出的带位号对象不到一半：手写判据不通用，应停止扩充规则，把识别更多地交给模型。
- 程序认得出、模型收编也基本正确：可以把同样的"程序列清单、模型判断、程序核对"推广到研发图走的自适应模式。

## 发回来的东西

1. 第一节 `diff` 的输出。
2. 第二节终端输出的前 20 条，以及你对前几条判据抽查后的判断。
3. 第三节三次的 `final` 读数、请求数和 `tep-rejections.json`。
4. 第四节的三个数和收编对错。

图纸、模型调用记录和服务地址不要放进仓库。
