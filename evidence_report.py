"""Verify and compare SheetMedic evidence-repair runs against their controls."""

import argparse
from collections import Counter
import json
from pathlib import Path

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError

from eval import grade, write_json
from evidence_eval import IMPLEMENTATION, NEW, PREVIOUS, evaluation_tasks
from intent_dev_eval import file_hash
from intent_dev_report import categorize_changes, describe
from intent_dev_split import ROOT, SPLIT
from repair import Decision
from report import read_runs, summary
from workbooks import same_value


PREVIOUS_DEV = ROOT / "runs/intent-dev-01"
REACT_GAINS = {"official_seed_028", "official_synthetic_159", "official_synthetic_174", "official_synthetic_268"}
PLAN_CLARIFICATIONS = {"official_seed_043", "official_seed_054", "official_synthetic_067"}
LABELS = {"intent_react": "上一轮 ReAct", "intent_plan": "上一轮 Plan",
    "intent_baseline": "上一轮同策略 baseline", "evidence_react": "新版 ReAct",
    "evidence_plan": "新版 Plan", "evidence_baseline": "新版同策略 baseline"}


def simple_task(task, audit):
    if len(task["read_sheets"]) != 1:
        return False
    try:
        tokens = [t for t in Tokenizer(audit[task["id"]]["faulty_expression"]).items if t.type != "WHITE-SPACE"]
    except TokenizerError:
        return False
    return (len(tokens) <= 20 and sum(t.type == "FUNC" and t.subtype == "OPEN" for t in tokens) <= 1
        and sum(t.subtype == "RANGE" for t in tokens) <= 3)


def verify_records(out, tasks, rows, model):
    stats = Counter()
    responses = set()
    for method, records in rows.items():
        for task, row in zip(tasks, records, strict=True):
            assert not task["checks"]
            calls = [e for e in row["trace"] if e["kind"] == "model"]
            assert row["turns"] == len(calls) <= (1 if method == "evidence_baseline" else 10)
            if method == "evidence_baseline":
                assert row["tool_calls"] == 0
            for call in calls:
                api = call.get("api") or {}
                if api.get("model"):
                    assert api["model"] == model and api["response_id"] not in responses
                    responses.add(api["response_id"])
                stats[api.get("status", "no_response")] += 1
            decision = Decision(**row["decision"])
            visible = next((c for c in row["checks"] if c["input"] == "visible"), None)
            workbook = out / (row["workbook"] or "missing.xlsx")
            passed, _, _ = grade(task, decision, ROOT / task["workbook"], workbook, visible, None, out)
            for check in (c for c in row["checks"] if c["input"] == "array_output"):
                expected, actual = check["expected"], check["actual"]
                matches = actual["shape"] == expected["shape"] and all(
                    same_value(a, b) for ar, br in zip(actual["values"], expected["values"], strict=True)
                    for a, b in zip(ar, br, strict=True))
                assert matches == check["matched"]
                passed = passed and matches
            assert passed == row["passed"], (task["id"], method)
            if method != "evidence_baseline" and passed:
                assert any(e["kind"] == "tool" and e["name"] == "test_formula"
                    and e.get("arguments", {}).get("formula") == decision.formula
                    and e.get("result", {}).get("matches_model_expectation")
                    for e in row["trace"]), (task["id"], method, "Missing matched candidate trial")
    return dict(stats)


def development_gate(rows):
    react = {r["id"] for r in rows["evidence_react"] if r["passed"]}
    plan = {r["id"] for r in rows["evidence_plan"] if r["passed"]}
    checks = {
        "react_at_least_previous_total": len(react) >= 18,
        "react_keeps_at_least_three_of_four_gains": len(react & REACT_GAINS) >= 3,
        "plan_above_previous_total": len(plan) > 14,
        "plan_recovers_a_clarification_regression": bool(plan & PLAN_CLARIFICATIONS),
    }
    return {"passed": all(checks.values()), "checks": checks,
        "react_retained_gains": sorted(react & REACT_GAINS),
        "plan_recovered_clarifications": sorted(plan & PLAN_CLARIFICATIONS)}


def generate(out, report_path):
    config = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    done = json.loads((out / "completion.json").read_text(encoding="utf-8"))
    split, original, tasks, methods = evaluation_tasks(config["scope"])
    ids = [t["id"] for t in tasks]
    assert config["task_ids"] == ids and config["methods"] == list(methods)
    assert config["split_sha256"] == file_hash(SPLIT)
    assert config["model"] == split["model"] == "gpt-6.1-sol"
    assert config["source_runtime_fingerprint"] == original["runtime_fingerprint"]
    assert config["engine_version"] == original["engine_version"] and config["grading"] == original["grading"]
    assert config["implementation"] == {name: file_hash(ROOT / name) for name in IMPLEMENTATION}
    assert done["complete"] and done["records"] == len(ids) * len(methods)
    current = {m: read_runs(out, ids, m, "main") for m in methods}
    for method in current:
        assert {p.stem for p in (out / "records" / method / "main").glob("*.json")} == set(ids)
    statuses = verify_records(out, tasks, current, config["model"])
    if config["scope"] == "development":
        old = json.loads((PREVIOUS_DEV / "manifest.json").read_text(encoding="utf-8"))
        assert old["source_runtime_fingerprint"] == config["source_runtime_fingerprint"]
        assert old["model"] == config["model"] and old["engine_version"] == config["engine_version"]
        assert old["task_ids"] == ids and old["split_sha256"] == config["split_sha256"]
        rows = {m: read_runs(PREVIOUS_DEV, ids, m, "main") for m in ("intent_baseline", *PREVIOUS)} | current
    else:
        rows = current

    audit = {r["id"]: r for r in map(json.loads,
        (ROOT / "evidence/official_compatibility.jsonl").read_text(encoding="utf-8").splitlines())}
    simple = [i for i, task in enumerate(tasks) if simple_task(task, audit)]
    stage = "开发集" if config["scope"] == "development" else "验证集"
    notes = [f"# 计算证据优化{stage}结果", "",
        f"固定{stage}共 {len(tasks)} 题。使用 GPT-6.1 Sol、原执行评分器和原 LibreOffice。 "
        + ("上一轮三种方案使用同题的历史记录。" if stage == "开发集" else "五种方案均在此验证集首次运行。"),
        "", f"本次共核验 {done['records']} 条记录，运行 {done['elapsed_s']:.1f} 秒。", ""]
    result = {"scope": config["scope"], "records": done["records"], "elapsed_s": done["elapsed_s"],
        "response_statuses": statuses, "metrics": {}, "comparisons": {}}
    for title, subset in ((stage, list(range(len(tasks)))), ("简单题", simple)):
        if not subset:
            continue
        data = {m: summary([rs[i] for i in subset]) for m, rs in rows.items()}
        result["metrics"][title] = data
        notes += [f"## {title}（{len(subset)} 题）", "",
            "| 方案 | 准确率 | 平均轮数 | 平均延迟（秒） | p95（秒） | 平均 tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: |"]
        notes.extend(f"| {LABELS[m]} | {' | '.join(values)} |" for m, values in data.items())
        notes.append("")
    if stage == "验证集":
        errors = sorted({error for task in tasks for error in audit[task["id"]]["published_errors"]})
        by_error = {}
        notes += ["## 按原始错误类型", "",
            "| 原始错误 | " + " | ".join(LABELS[m] for m in rows) + " |",
            "| --- |" + " ---: |" * len(rows)]
        for error in errors:
            indices = [i for i, task in enumerate(tasks) if error in audit[task["id"]]["published_errors"]]
            by_error[error] = {"count": len(indices),
                "passed": {m: sum(rs[i]["passed"] for i in indices) for m, rs in rows.items()}}
            notes.append(f"| `{error}` | " + " | ".join(
                f"{by_error[error]['passed'][m]}/{len(indices)}" for m in rows) + " |")
        result["by_published_error"] = by_error
        notes.append("")
    tool_counts = {}
    for m in NEW:
        tool_counts[m] = {"comparison_probes": sum(
            e["kind"] == "tool" and e["name"] == "compare_formulas"
            for row in rows[m] for e in row["trace"]),
            "original_contribution_warnings": sum(e["kind"] == "tool"
                and "original_addends" in e.get("result", {}) for row in rows[m] for e in row["trace"]),
            "clarifications": sum(row["decision"]["status"] == "needs_info" for row in rows[m])}
    result["tool_use"] = tool_counts
    notes += ["## 新增成功与回退", "",
        "表中新增成功包括对照失败而新版通过的题。回退是对照通过而新版失败的题。", ""]
    for new, control in (("evidence_react", "intent_react"), ("evidence_plan", "intent_plan"),
        ("evidence_react", "evidence_baseline"), ("evidence_plan", "evidence_baseline")):
        diff = categorize_changes(rows[control], rows[new])
        result["comparisons"][f"{new}/{control}"] = diff
        notes += [f"### {LABELS[new]} / {LABELS[control]}", "",
            f"新增成功 {len(diff['gains'])} 题，回退 {len(diff['regressions'])} 题。", "",
            "| 变化 | 题号 | 对照输出 | 新版输出 |", "| --- | --- | --- | --- |"]
        for key, label in (("gains", "新增成功"), ("regressions", "回退")):
            for task_id in diff[key]:
                i = ids.index(task_id)
                before, after = (describe(rows[m][i]).replace("|", "\\|").replace("`", "'") for m in (control, new))
                notes.append(f"| {label} | `{task_id}` | `{before}` | `{after}` |")
        notes.append("")
    if stage == "开发集":
        gate = development_gate(current)
        result["validation_gate"] = gate
        notes += ["## 开发集门槛", "",
            f"门槛结果为 **{'通过' if gate['passed'] else '未通过'}**。",
            f"ReAct 保留 {len(gate['react_retained_gains'])}/4 道上一轮新增成功题。"
            f"Plan 恢复 {len(gate['plan_recovered_clarifications'])}/3 道澄清回退题。", ""]
    else:
        baseline_passes = sum(r["passed"] for r in rows["evidence_baseline"])
        criteria = {}
        notes += ["## 验收对照", "",
            "| 方案 | 比同策略 baseline 的准确率差值 | 简单题通过数（旧 → 新） | 简单题 p95（旧 → 新） | 达到准确率目标 | 达到简单题耗时目标 |",
            "| --- | ---: | ---: | ---: | --- | --- |"]
        for new, old in (("evidence_react", "intent_react"), ("evidence_plan", "intent_plan")):
            gain = 100 * (sum(r["passed"] for r in rows[new]) - baseline_passes) / len(tasks)
            before = sum(rows[old][i]["passed"] for i in simple)
            after = sum(rows[new][i]["passed"] for i in simple)
            p95_old = float(result["metrics"]["简单题"][old][3])
            p95_new = float(result["metrics"]["简单题"][new][3])
            meets_accuracy = gain >= 3
            meets_latency = after >= before and p95_new <= 0.80 * p95_old
            criteria[new] = {"accuracy_gain_pp": gain, "meets_accuracy": meets_accuracy,
                "simple_before": before, "simple_after": after, "simple_p95_before_s": p95_old,
                "simple_p95_after_s": p95_new, "meets_simple_latency": meets_latency}
            notes.append(f"| {LABELS[new]} | {gain:+.2f} 个百分点 | {before} → {after} | "
                f"{p95_old:.2f} → {p95_new:.2f} 秒 | {'是' if meets_accuracy else '否'} | "
                f"{'是' if meets_latency else '否'} |")
        result["validation_criteria"] = criteria
        notes.append("")
    report_path.write_text("\n".join(notes), encoding="utf-8", newline="\n")
    write_json(report_path.with_suffix(".json"), result)
    print(json.dumps({"scope": result["scope"], "accuracy": {m: v[0] for m, v in result["metrics"][stage].items()},
        "gate": result.get("validation_gate"), "tool_use": tool_counts}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    generate(args.run, args.report)
