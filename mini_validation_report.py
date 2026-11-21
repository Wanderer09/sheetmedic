"""Compare GPT-4.1 mini and GPT-6.1 Sol on identical SheetMedic validation tasks."""

import argparse
from collections import Counter
import json
from pathlib import Path

from eval import write_json
from evidence_report import verify_records
from intent_dev_report import describe
from mini_validation_eval import CONTROL_RUN, METHODS, MODEL, configuration
from report import read_runs, summary
from workbooks import same_value


def analyze_trace(task, row):
    final_formula = row["decision"]["formula"]
    tool_events = [e for e in row["trace"] if e["kind"] == "tool"]
    tests = [e for e in tool_events if e["name"] == "test_formula"]
    final_test = next(e for e in tests if e.get("arguments", {}).get("formula") == final_formula
        and e.get("result", {}).get("matches_model_expectation"))
    earlier = [e for e in tool_events if e["turn"] < final_test["turn"]]
    rejected = []
    for event in earlier:
        candidate = event.get("arguments", {}).get("formula")
        if event["name"] not in ("test_formula", "probe_formula") or not candidate or candidate == final_formula:
            continue
        result = event.get("result", {})
        mismatch = result.get("matches_model_expectation") is False and result.get("expected_by_model") is not None
        if result.get("error") or mismatch:
            rejected.append(event)
    wrong_visible = [e for e in earlier if e["name"] == "test_formula"
        and e.get("arguments", {}).get("formula") != final_formula
        and "value" in e.get("result", {}) and not e["result"].get("error")
        and task["reference_output"]["shape"] == [1, 1]
        and not same_value(e["result"]["value"], task["expected"])]
    original_guard = [e for e in earlier if e.get("result", {}).get("local_guard_candidate") == final_formula]

    if original_guard:
        label = "采用分项诊断给出的候选"
        signal = original_guard[-1]
    elif rejected:
        label = "试算或反例失败后换公式"
        signal = rejected[-1]
    elif wrong_visible:
        label = "改掉了参考不符的候选"
        signal = wrong_visible[-1]
    elif any(e["name"] in ("read_range", "inspect_range", "inspect_calculation") for e in earlier):
        label = "先读取证据再试算"
        signal = next(e for e in reversed(earlier) if e["name"] in ("read_range", "inspect_range", "inspect_calculation"))
    else:
        label = "首个候选通过，工具用于确认"
        signal = None
    return {"label": label, "event": signal, "final_test": final_test,
        "tool_sequence": [{"turn": e["turn"], "tool": e["name"]} for e in tool_events]}


def pair_counts(rows):
    baseline, react = (rows[m] for m in METHODS)
    return {
        "both_pass": [a["id"] for a, b in zip(baseline, react, strict=True) if a["passed"] and b["passed"]],
        "react_only": [a["id"] for a, b in zip(baseline, react, strict=True) if not a["passed"] and b["passed"]],
        "baseline_only": [a["id"] for a, b in zip(baseline, react, strict=True) if a["passed"] and not b["passed"]],
        "both_fail": [a["id"] for a, b in zip(baseline, react, strict=True) if not a["passed"] and not b["passed"]],
    }


def cleaned(value):
    return value.replace("|", "\\|").replace("`", "'").replace("\n", "\\n")


def generate(out, report_path):
    tasks, cfg = configuration()
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    done = json.loads((out / "completion.json").read_text(encoding="utf-8"))
    assert manifest == cfg and done["complete"] and done["records"] == 192
    ids = cfg["task_ids"]
    mini = {m: read_runs(out, ids, m, "main") for m in METHODS}
    sol = {m: read_runs(CONTROL_RUN, ids, m, "main") for m in METHODS}
    for method in mini:
        assert {p.stem for p in (out / "records" / method / "main").glob("*.json")} == set(ids)
    verify_records(out, tasks, mini, MODEL)
    events = [e for records in mini.values() for row in records for e in row["trace"] if e["kind"] == "model"]
    models = Counter((e.get("api") or {}).get("model") or "no response" for e in events)
    assert models[MODEL] > 0
    tools = Counter(e["name"] for row in mini["evidence_react"] for e in row["trace"] if e["kind"] == "tool")
    pair_mini, pair_sol = pair_counts(mini), pair_counts(sol)
    exclusive = []
    feedback_examples = []
    all_feedback = Counter()
    for task, baseline, react in zip(tasks, mini[METHODS[0]], mini[METHODS[1]], strict=True):
        if react["passed"]:
            diagnosis = analyze_trace(task, react)
            all_feedback[diagnosis["label"]] += 1
            if diagnosis["label"] in ("采用分项诊断给出的候选", "试算或反例失败后换公式"):
                feedback_examples.append({"id": task["id"], "baseline_passed": baseline["passed"],
                    "react": diagnosis, "final_formula": react["decision"]["formula"]})
            if not baseline["passed"]:
                exclusive.append({"id": task["id"], "question": task["question"], "expected": task["expected"],
                    "baseline": {"decision": baseline["decision"], "grade_reason": baseline["grade_reason"],
                        "observed": describe(baseline)},
                    "react": {"decision": react["decision"], "observed": describe(react), **diagnosis}})

    metrics = {"GPT-4.1 mini": {m: summary(rs) for m, rs in mini.items()},
        "GPT-6.1 Sol": {m: summary(rs) for m, rs in sol.items()}}
    report = ["# SheetMedic 96 题模型对照", "",
        f"本轮用 `{MODEL}` 跑同策略单次 baseline 与 ReAct，共核验 192 条记录。"
        "题目、候选修复策略、原评分器、LibreOffice 和每题预算与 GPT-6.1 Sol 的保存结果一致。"
        "GPT-4.1 mini 沿用旧实验的 Chat Completions 接口与 temperature 0.2，GPT-6.1 Sol 使用 Responses 接口。", "",
        "| 模型 | 方案 | 准确率 | 平均轮数 | 平均耗时（秒） | p95（秒） | 平均 tokens |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for name, model_metrics in metrics.items():
        for method, label in zip(METHODS, ("单次 baseline", "ReAct"), strict=True):
            report.append(f"| {name} | {label} | {' | '.join(model_metrics[method])} |")
    report += ["", "耗时包含模型请求、工具调用与提交公式时的重算。tokens 为每题所有请求的输入加输出。"
        f"本轮两种方案合计运行 {done['elapsed_s']:.1f} 秒。", "",
        "## 逐题配对", "", "| 模型 | 都通过 | 仅 ReAct 通过 | 仅 baseline 通过 | 都失败 |",
        "| --- | ---: | ---: | ---: | ---: |"]
    for name, pair in (("GPT-4.1 mini", pair_mini), ("GPT-6.1 Sol", pair_sol)):
        report.append(f"| {name} | " + " | ".join(str(len(v)) for v in pair.values()) + " |")
    report += ["", "GPT-4.1 mini 仅 baseline 通过的题目为 "
        + (", ".join(f"`{i}`" for i in pair_mini["baseline_only"]) or "无") + "。", "",
        "## 仅 ReAct 通过的题目", "",
        "| 题目 | baseline 输出 | ReAct 输出 | 轨迹观察 |",
        "| --- | --- | --- | --- |"]
    for item in exclusive:
        report.append(f"| `{item['id']}` | `{cleaned(item['baseline']['observed'])}` | "
            f"`{cleaned(item['react']['observed'])}` | {item['react']['label']} |")
    if not exclusive:
        report.append("| 无 | | | |")
    report += ["", "按工具调用的先后顺序判断。错误反馈发生在修改候选之前，能提供直接的纠错证据。"
        "首个候选通过时，日志可以证明工具确认了结果，单凭这条轨迹难以确定少掉工具后模型是否仍会给出同一个公式。", "",
        "### 有试算反馈后再修改候选的轨迹", "",
        f"全部成功题中有 {len(feedback_examples)} 道留下了这类轨迹。"
        f"其中 {sum(item['baseline_passed'] for item in feedback_examples)} 道的单次 baseline 也通过。"
        "换了公式写法有时仍是同一个计算，优先看实际返回值发生变化的例子。", ""]
    examples = sorted(feedback_examples, key=lambda row: row["react"]["label"] != "采用分项诊断给出的候选")[:4]
    for item in examples:
        react = item["react"]
        event = react["event"]
        args, result = event.get("arguments", {}), event.get("result", {})
        observed = result.get("error") or repr(result.get("value"))
        report.append(f"- `{item['id']}` 第 {event['turn']} 轮调用 `{event['name']}`。"
            f"候选 `{cleaned(args.get('formula', ''))}` 得到 `{cleaned(observed)}`。"
            f"第 {react['final_test']['turn']} 轮改用 `{cleaned(item['final_formula'])}`，最后通过原评分器。")
    report += ["", "### 工具统计", "",
        "、".join(f"`{tool}` {count} 次" for tool, count in sorted(tools.items())) + "。",
        "全部 ReAct 成功题的轨迹分类为 " + "、".join(f"{k} {v} 题" for k, v in all_feedback.items()) + "。", ""]
    report_path.write_text("\n".join(report), encoding="utf-8", newline="\n")
    write_json(report_path.with_suffix(".json"), {"model_counts": dict(models), "record_count": done["records"],
        "elapsed_s": done["elapsed_s"], "metrics": metrics, "mini_pairs": pair_mini, "sol_pairs": pair_sol,
        "react_tool_calls": dict(tools), "passed_react_trace_labels": dict(all_feedback),
        "react_only_traces": exclusive, "successful_feedback_traces": feedback_examples})
    print(json.dumps({"metrics": metrics, "paired": {k: len(v) for k, v in pair_mini.items()},
        "react_only_trace_labels": dict(Counter(r["react"]["label"] for r in exclusive)),
        "tool_calls": dict(tools), "models": dict(models), "elapsed_s": done["elapsed_s"]}, ensure_ascii=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    generate(args.run, args.report)
