"""Report new agents against both original and policy-matched controls."""

import argparse
from collections import Counter
import json
from pathlib import Path

from agent_failure_audit import ROOT, SOURCE_RUN, classification, cohorts, source_row
from agent_v3_eval import fingerprint
from eval import write_json
from official_eval import runtime_fingerprint
from report import read_runs, summary


def residual_signal(task, row):
    if row["passed"]:
        return "pass"
    if row["decision"]["status"] != "repair":
        return row["decision"]["status"]
    if "Array output" in row["grade_reason"]:
        return "array_output_mismatch"
    visible = next((c for c in row["checks"] if c.get("input") == "visible"), None)
    if not visible or visible.get("error"):
        return "execution_or_missing_output"
    expected, value = task["expected"], visible["value"]
    if expected in (None, "", 0) and value in (None, "", 0):
        return "blank_vs_zero"
    if isinstance(expected, (int, float)) and value in (None, ""):
        return "blank_instead_of_number"
    if isinstance(expected, (int, float)) and isinstance(value, (int, float)):
        return "numeric_mismatch"
    if isinstance(expected, str) and isinstance(value, str):
        return "string_or_message_mismatch"
    return "other_output_mismatch"


def generate(directory, output):
    config = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    complete = json.loads((directory / "completion.json").read_text(encoding="utf-8"))
    if not complete["complete"] or config["source_runtime_fingerprint"] != runtime_fingerprint():
        raise ValueError("Evaluation incomplete or original implementation changed")
    source_audit = json.loads((ROOT / "evidence/agent_v3_failure_audit.json").read_text(encoding="utf-8"))
    import hashlib
    for row in source_audit["records"]:
        path = SOURCE_RUN / "records" / row["method"] / "main" / f"{row['id']}.json"
        if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Original run record changed")
    wanted = set(config["task_ids"])
    groups = {c: [t for t in ts if t["id"] in wanted] for c, ts in cohorts().items()}
    labels = {"baseline": "原 baseline", "react": "原 ReAct", "plan": "原 plan",
        "policy_baseline": "同策略单次 baseline", "react_v3": "新版 ReAct", "plan_v3": "新版 plan"}
    lines = ["# SheetMedic agent 优化对比", "",
        f"范围：{config['scope']}，共 {len(wanted)} 题。模型为 GPT-6.1 Sol，原评分器、输入和计算引擎不变。"
        "原三种方法使用已有记录；采用相同修复策略的单次 baseline 与两个新版 agent 是新调用。", "",
        "新版明确了错误显示默认值、优先保留原计算、要求预测并验证可见输出。"
        "空白或零结果还需测试一条有效输入路径。对照同策略 baseline 用来判断工具交互是否带来额外收益。", ""]
    if config["scope"] == "dev":
        lines += ["本表是按旧结果分层选出的 48 题开发集，供调试使用。名单在新调用前固定，不能作为未见数据的泛化估计。", ""]
    audit = {"scope": config["scope"], "source_records_unchanged": True, "groups": {}, "actual_models": {}, "response_statuses": {},
        "evaluated_runtime_fingerprint": config["runtime_fingerprint"], "current_runtime_matches": config["runtime_fingerprint"] == fingerprint()}
    models = Counter(); statuses = Counter(); flat = []
    for cohort, tasks in groups.items():
        ids = [t["id"] for t in tasks]
        rows = {m: [source_row(i, m) for i in ids] for m in ("baseline", "react", "plan")}
        rows.update({m: read_runs(directory, ids, m, "main") for m in config["methods"]})
        details = {m: {"passed": sum(r["passed"] for r in rs), "count": len(rs),
            "outcomes": dict(Counter(classification(r) for r in rs)),
            "residual_signals": dict(Counter(residual_signal(t,r) for t,r in zip(tasks,rs,strict=True))),
            "metrics": summary(rs)} for m, rs in rows.items()}
        pairs = {}
        regressions = []
        lines += [f"## {cohort}：{len(ids)} 题", "",
            "| 方案 | 通过率 | 平均轮数 | 平均延迟 / s | p95 / s | 平均 tokens |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
        for m, rs in rows.items():
            lines.append(f"| {labels[m]} | {' | '.join(summary(rs))} |")
        lines += ["", "| 方案 | 请求澄清 | 提交错误公式 | 无效 / 未解决 / 其他 |", "| --- | ---: | ---: | ---: |"]
        for m, d in details.items():
            c = d["outcomes"]
            wrong = sum(c.get(k, 0) for k in ("output_mismatch", "array_output_mismatch", "formula_execution_error"))
            other = len(ids)-d["passed"]-c.get("needs_info", 0)-wrong
            lines.append(f"| {labels[m]} | {c.get('needs_info', 0)} | {wrong} | {other} |")
        lines += ["", "| 新 agent / 对照 | 双方通过 | 仅新 agent 通过 | 仅对照通过 | 双方失败 |", "| --- | ---: | ---: | ---: | ---: |"]
        for method, old in (("react_v3", "react"), ("plan_v3", "plan")):
            if method not in rows:
                continue
            for control in (old, "baseline", "policy_baseline"):
                if control not in rows:
                    continue
                p = {key: [] for key in ("both_pass", "agent_only", "control_only", "both_fail")}
                for new, ref in zip(rows[method], rows[control], strict=True):
                    key = ("both_pass" if ref["passed"] else "agent_only") if new["passed"] else ("control_only" if ref["passed"] else "both_fail")
                    p[key].append(new["id"])
                pairs[f"{method}/{control}"] = p
                lines.append(f"| {labels[method]} / {labels[control]} | {' | '.join(str(len(v)) for v in p.values())} |")
            regression = pairs[f"{method}/{old}"]["control_only"]
            regressions.append(f"{labels[method]} 相对旧版回退的题目：" + (", ".join(regression) if regression else "无") + "。")
        for note in regressions:
            lines += ["", note, ""]
        audit["groups"][cohort] = {"methods": details, "pairs": pairs}
        for method in config["methods"]:
            for task, row in zip(tasks, rows[method], strict=True):
                flat.append({"id": row["id"], "cohort": cohort, "method": method,
                    "passed": row["passed"], "expected": task["expected"], "decision": row["decision"],
                    "grade_reason": row["grade_reason"], "checks": row["checks"], "residual_signal": residual_signal(task,row),
                    "old_baseline_passed": source_row(row["id"], "baseline")["passed"],
                    "old_react_passed": source_row(row["id"], "react")["passed"],
                    "old_plan_passed": source_row(row["id"], "plan")["passed"]})
                for event in row["trace"]:
                    if event["kind"] == "model":
                        metadata = event.get("api") or {}
                        models[metadata.get("model", "no_response")] += 1
                        statuses[metadata.get("status", "no_response")] += 1
    audit.update(actual_models=dict(models), response_statuses=dict(statuses), elapsed_s=complete["elapsed_s"], cases=flat)
    if set(models) - {"gpt-6.1-sol", "no_response"}:
        raise ValueError("Unexpected response model")
    lines += ["## 评价范围", "",
        "数值仍按原执行评分器比较，rel=1e-9、abs=1e-10；数组题保留原输出形状检查。"
        "没有修改参考答案或将澄清算作修复成功。参考答案与文字需求冲突、未指定的 fallback 与 oracle 不同，仍可能导致失败。", "",
        "这些题的旧结果已用于分析和开发，因此新分数用于衡量这批任务上的改进。"
        "种子集与合成集分别统计；合成题范围仍是原先固定的 200 题。", "",
        "失败题和服务错误均计入准确率、轮数及延迟；token 均值使用有完整用量的记录，覆盖数见表。"
        "每题每方案只保留一次本版本运行，没有计算重复运行的 pass@3。", "",
        f"本次运行耗时 {complete['elapsed_s']:.1f} 秒。响应模型：{dict(models)}；状态：{dict(statuses)}。", ""]
    if config["scope"] == "full":
        selection = json.loads((ROOT / "evidence/official_synthetic200_selection.json").read_text(encoding="utf-8"))
        div0 = selection["selected_error_counts"].get("#DIV/0!", 0)
        lines += [f"原固定合成子集有 {div0}/200 题标注为除零错误，错误处理策略对总分影响较大；"
            "本次结果不是所有公式错误的均衡表现，也不是全部 618 道合成题的评测。", ""]
    if (directory / "warm_start.json").exists():
        warm = json.loads((directory / "warm_start.json").read_text(encoding="utf-8"))
        audit["warm_start_records"] = len(warm["records"])
        lines += [f"其中 {len(warm['records'])} 条记录复用相同版本的开发集运行；开发集单独耗时 {warm['source_elapsed_s']:.1f} 秒。"
            f"本版本两阶段采集合计 {complete['elapsed_s']+warm['source_elapsed_s']:.1f} 秒（不含中间人工分析时间）。"
            "所有 257 题均计分；没有按结果替换记录。", ""]
    output.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    write_json(output.with_suffix(".json"), audit)
    print(json.dumps({c: {m: d['passed'] for m, d in value['methods'].items()} for c, value in audit['groups'].items()}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    generate(args.run, args.out)
