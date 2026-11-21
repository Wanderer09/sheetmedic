"""Verify the development experiment and report paired changes without API calls."""

import argparse
from collections import Counter
import json
from pathlib import Path

from agent_v3_eval import fingerprint as v3_fingerprint
from eval import grade, write_json
from intent_dev_eval import METHODS, file_hash, load_dev
from intent_dev_split import ROOT, SPLIT, V3_RUN
from repair import Decision
from report import read_runs, summary
from workbooks import same_value


def categorize_changes(old, new):
    return {
        "gains": [after["id"] for before, after in zip(old, new, strict=True)
            if not before["passed"] and after["passed"]],
        "regressions": [after["id"] for before, after in zip(old, new, strict=True)
            if before["passed"] and not after["passed"]],
    }


def describe(row):
    decision = row["decision"]
    visible = next((c for c in row["checks"] if c["input"] == "visible"), None)
    if visible and not visible["error"]:
        return repr(visible["value"]).replace("\r", "\\r").replace("\n", "\\n")
    if visible:
        return str(visible["error"])
    return decision["status"]


def check_records(out, tasks, rows_by_method, model):
    counts = Counter()
    response_ids = set()
    for method, rows in rows_by_method.items():
        for task, row in zip(tasks, rows, strict=True):
            assert not task["checks"], "Expected the original official grade without hidden-input checks"
            calls = [e for e in row["trace"] if e["kind"] == "model"]
            assert row["turns"] == len(calls) <= (1 if method == "intent_baseline" else 10)
            if method == "intent_baseline":
                assert row["tool_calls"] == 0
            for call in calls:
                meta = call.get("api") or {}
                if meta.get("model"):
                    assert meta["model"] == model
                    assert meta["response_id"] not in response_ids
                    response_ids.add(meta["response_id"])
                counts[meta.get("status", "no_response")] += 1

            decision = Decision(**row["decision"])
            visible = next((c for c in row["checks"] if c["input"] == "visible"), None)
            path = out / (row["workbook"] or "absent.xlsx")
            passed, _, _ = grade(task, decision, ROOT / task["workbook"], path, visible, None, out)
            for check in (c for c in row["checks"] if c["input"] == "array_output"):
                expected, actual = check["expected"], check["actual"]
                matched = actual["shape"] == expected["shape"] and all(
                    same_value(a, b) for a_row, b_row in zip(actual["values"], expected["values"])
                    for a, b in zip(a_row, b_row))
                assert matched == check["matched"]
                passed = passed and matched
            assert passed == row["passed"], (task["id"], method)
            if method != "intent_baseline" and passed:
                assert any(e["kind"] == "tool" and e["name"] == "test_formula"
                    and e.get("arguments", {}).get("formula") == decision.formula
                    and e["arguments"].get("calculation_goal") and e["arguments"].get("evidence")
                    and e["result"].get("matches_model_expectation")
                    for e in row["trace"]), (task["id"], method, "missing matched execution")
    return dict(counts)


def generate(out, report_path):
    split, original, tasks = load_dev()
    config = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    done = json.loads((out / "completion.json").read_text(encoding="utf-8"))
    v3 = json.loads((V3_RUN / "manifest.json").read_text(encoding="utf-8"))
    assert v3["runtime_fingerprint"] == v3_fingerprint()
    assert config["task_ids"] == split["development"] and config["split_sha256"] == file_hash(SPLIT)
    assert config["model"] == split["model"] == v3["model"]
    assert config["source_runtime_fingerprint"] == v3["source_runtime_fingerprint"] == original["runtime_fingerprint"]
    assert config["engine_version"] == v3["engine_version"]
    for name, sha in config["implementation"].items():
        assert sha == file_hash(ROOT / name)
    assert config["methods"] == list(METHODS) and done["complete"] and done["records"] == 108
    ids = config["task_ids"]
    new = {m: read_runs(out, ids, m, "main") for m in config["methods"]}
    old = {m: read_runs(V3_RUN, ids, m, "main") for m in ("policy_baseline", "react_v3", "plan_v3")}
    for method in new:
        assert {p.stem for p in (out / "records" / method / "main").glob("*.json")} == set(ids)
    response_statuses = check_records(out, tasks, new, config["model"])

    labels = {"policy_baseline": "原同策略 baseline", "react_v3": "原 ReAct", "plan_v3": "原 Plan",
        "intent_baseline": "新同策略 baseline", "intent_react": "新 ReAct", "intent_plan": "新 Plan"}
    comparisons = [("intent_react", "react_v3"), ("intent_plan", "plan_v3"),
        ("intent_react", "intent_baseline"), ("intent_plan", "intent_baseline")]
    rows = old | new
    output = ["# 计算目标与邻近证据开发集评测", "",
        "36 题在开发前固定，含 18 道原种子题和 18 道原合成题。"
        "新三种方案各运行一次，均使用 GPT-6.1 Sol、原执行评分器和原 LibreOffice。"
        "原方案使用同题的已保存结果。开发集包含预先指定的失败案例，分数用于调试。"
        "另 96 道验证题已锁定，本轮执行范围为开发集。", ""]
    result = {"development_count": len(ids), "validation_locked_count": len(split["validation"]),
        "validation_executed": 0, "response_statuses": response_statuses, "elapsed_s": done["elapsed_s"],
        "metrics": {}, "comparisons": {}}
    for name, cohort in (("全部开发题", None), ("种子题", "seed"), ("合成题", "synthetic")):
        group = {method: [row for task, row in zip(tasks, values, strict=True)
            if cohort is None or task["cohort"] == cohort] for method, values in rows.items()}
        result["metrics"][name] = {method: summary(values) for method, values in group.items()}
        output += [f"## {name}", "",
            "| 方案 | 准确率 | 平均轮数 | 平均延迟（秒） | p95 延迟（秒） | 平均 tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: |"]
        output += [f"| {labels[method]} | {' | '.join(summary(values))} |" for method, values in group.items()]
        output.append("")
    output += ["## 逐题变化", "",
        "新增成功表示新方案通过且对照失败。回退表示对照通过且新方案失败。", ""]
    for new_method, control in comparisons:
        diff = categorize_changes(rows[control], rows[new_method])
        result["comparisons"][f"{new_method}/{control}"] = diff
        output += [f"### {labels[new_method]} 对比 {labels[control]}", "",
            f"新增成功 {len(diff['gains'])} 题，回退 {len(diff['regressions'])} 题。", "",
            "| 变化 | 题目 | 对照输出 | 新方案输出 |", "| --- | --- | --- | --- |"]
        for key, label in (("gains", "新增成功"), ("regressions", "回退")):
            for i in diff[key]:
                index = ids.index(i)
                before = describe(rows[control][index]).replace("|", "\\|").replace("`", "'")
                after = describe(rows[new_method][index]).replace("|", "\\|").replace("`", "'")
                output.append(f"| {label} | `{i}` | `{before}` | `{after}` |")
        output.append("")
    output += ["## 运行信息", "",
        f"新三种方案共 108 条题目记录，运行耗时 {done['elapsed_s']:.1f} 秒。模型响应状态为 `{response_statuses}`。",
        "核验重放了原评分逻辑，并确认所有通过的 agent 候选均曾携带计算目标和依据执行验证。", ""]
    report_path.write_text("\n".join(output), encoding="utf-8", newline="\n")
    write_json(report_path.with_suffix(".json"), result)
    print(json.dumps({"run": out.name, "elapsed_s": done["elapsed_s"],
        "overall": {m: values[0] for m, values in result["metrics"]["全部开发题"].items()},
        "comparisons": result["comparisons"]}, ensure_ascii=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    generate(args.run, args.report)
