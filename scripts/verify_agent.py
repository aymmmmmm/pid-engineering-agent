"""只在预测结束后复核 Pāhala 实跑目录，不向决策器传递登记答案。"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent import snapshot
from decision import Notebook
from drawing_tools import Desk, Page
from judge import inspect
from plant import clean, paths
from raw_page import by_id
from vision import read, save


def check(folder, plate, reference, known):
    s = Page(read(folder / "raw-paths.json"))
    s.name = plate
    initial = read(folder / "start.json")
    final = read(folder / "final.json")
    report = read(folder / "report.json")
    history = read(folder / "history.json")
    calls = read(folder / "calls.json")
    if len(history) != len(calls) or len(history) != report["steps"]:
        raise ValueError("行动与模型调用数不一致")
    d = Desk(s, initial)
    book = Notebook("")
    tokens = 0
    rejected = []
    selected = []
    for i, (call, h) in enumerate(zip(calls, history)):
        raw = read(folder / "responses" / (call["request"] + ".json"))
        if raw["model"] != "dsv41" or raw["usage"]["total_tokens"] != call["tokens"]:
            raise ValueError("响应来源不一致")
        tokens += call["tokens"]
        if h["before"] != snapshot(d.current) or call["answer"] != h["action"]:
            raise ValueError(f"第{i}次记录与提交前版本不一致")
        try:
            obs = book.act(d, call["answer"])
        except (KeyError, ValueError, TypeError, IndexError) as exc:
            obs = {"rejected": str(exc)}
            book.reject(call["answer"], str(exc))
            rejected.append(i)
        if isinstance(obs, dict) and "selected" in obs:
            selected.append(dict(step=i, operations=obs["selected"]))
        if (
            clean(obs) != h["result"]
            or h["after"] != snapshot(d.current)
            or h["version"] != d.version
        ):
            raise ValueError(f"第{i}次操作无法重现")
    if (
        d.g != {k: v for k, v in final.items() if k in d.g}
        or report["independent"] != d.audit()
        or report["model"] != d.submission
    ):
        raise ValueError("导出版本与最后一次正式提交不符")
    ref = read(reference)
    result = inspect(s, final, initial, ref)
    if plate == "P501":
        result["unregisteredMarkers"] = result.pop("wrongMarkers")
    baseline = by_id(read(known))
    new = by_id(final)
    result.update(
        stop=report["stop"],
        steps=len(history),
        tokens=tokens,
        toolChoices=[a["action"].get("tool") for a in history],
        rejected=rejected,
        selected=selected,
        version=d.version,
        sameAsKnown=sorted(k for k in baseline if baseline[k] == new.get(k)),
        missingKnown=sorted(baseline.keys() - new.keys()),
        differentKnown=sorted(
            k for k in new.keys() & baseline.keys() if new[k] != baseline[k]
        ),
        submitted=d.finished,
        initialRoutes=paths(initial),
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--plate", choices=["P401", "P501"], required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--known", type=Path, required=True)
    args = parser.parse_args()
    result = check(args.folder, args.plate, args.reference, args.known)
    save(args.folder / "score.json", result)
    print(
        result["stop"],
        result["steps"],
        "次请求，核对路线",
        result["routes"],
        "未恢复",
        result["missingKnown"],
    )
