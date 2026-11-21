"""Verify complete final run records and generate the report and per-task table."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from clarification_report import check_asks
from eval import write_json
from intent_dev_eval import file_hash
from official_interactive_eval import ANNOTATIONS, METHODS, MODEL, ROUNDS, load_protocol, record_directory
from official_synthetic200 import SELECTION
from report import read_runs, summary


LABELS = {"evidence_baseline": "单次 baseline", "interactive_react": "ReAct · 按需问用户",
          "interactive_replan": "Replan · 按需问用户"}
GROUP_LABELS = {"all": "全部", "clear": "明确", "clarify": "需澄清"}
COHORT_LABELS = {"all": "合计", "seed": "Seed", "synthetic": "合成 200"}
RETROSPECTIVE_TASKS = Path(__file__).resolve().parent / "evidence/official_interactive_retrospective_200.csv"
SAFETY_RESULTS = RETROSPECTIVE_TASKS.with_name("official_final_safety_results.json")


def load_results(out, tasks, annotations, exclusions):
    ids = [task["id"] for task in tasks]
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    expected = {"model": MODEL, "task_ids": ids, "methods": list(METHODS), "repetitions": list(ROUNDS),
        "annotations_sha256": file_hash(ANNOTATIONS), "selection_sha256": file_hash(SELECTION), "excluded": exclusions}
    if any(manifest[key] != value for key, value in expected.items()):
        raise ValueError("Run configuration differs from the frozen official protocol")
    done = json.loads((out / "completion.json").read_text(encoding="utf-8"))
    if not done["complete"] or done["evaluated"] != len(ids) * len(METHODS) * len(ROUNDS):
        raise ValueError("The three repetitions are incomplete")

    records = {name: {task_id: [] for task_id in ids} for name in METHODS}
    response_ids = set()
    api_errors = Counter()
    transport_retries = Counter()
    for number in ROUNDS:
        for method in METHODS:
            for row in read_runs(record_directory(out, number), ids, method, "main"):
                task_id = row["id"]
                if not row["evaluated"] or not row["compatible"]:
                    raise ValueError(f"Expected evaluation for {task_id}")
                if method == "evidence_baseline" and (row["turns"] > 1 or row["tool_calls"]):
                    raise ValueError(f"Baseline tool/turn mismatch on {task_id}")
                asks, answered = check_asks(row, annotations[task_id])
                for e in row["trace"]:
                    if e["kind"] == "transport_error":
                        transport_retries[(method, e["error"])] += 1
                    if e["kind"] != "model":
                        continue
                    if not e.get("api"):
                        if e.get("error"):
                            api_errors[(method, e["error"])] += 1
                        continue
                    if e["api"]["model"] != MODEL or e["api"]["endpoint"] != "responses":
                        raise ValueError(f"Unexpected runtime model on {task_id}")
                    response_id = e["api"]["response_id"]
                    if not response_id or response_id in response_ids:
                        raise ValueError(f"Duplicate or missing model response on {task_id}")
                    response_ids.add(response_id)
                records[method][task_id].append({**row, "asked": bool(asks), "answered": answered})
    return records, manifest, done, len(response_ids), api_errors, transport_retries


def shown_count(numerator, denominator):
    return f"{numerator}/{denominator} ({numerator / denominator:.1%})"


def bucket_rows(records, ids):
    first = [records[task_id][0] for task_id in ids]
    runs = [[row["passed"] for row in records[task_id]] for task_id in ids]
    return {
        "count": len(ids), "correct": sum(row["passed"] for row in first),
        "pass_at_3": sum(any(p) for p in runs), "pass_all_3": sum(all(p) for p in runs),
        "flips": {task_id: "".join("P" if p else "F" for p in outcomes)
                  for task_id, outcomes in zip(ids, runs, strict=True) if any(outcomes) and not all(outcomes)},
        "summary": summary(first), "asked": sum(row["asked"] for row in first),
        "answered": sum(row["answered"] for row in first),
        "answered_and_passed": sum(row["answered"] and row["passed"] for row in first),
        "status_counts": dict(Counter(row["decision"]["status"] for row in first)),
    }


def result_columns(values):
    accuracy, *costs = values["summary"]
    count = values["count"]
    return [accuracy, shown_count(values["pass_at_3"], count), shown_count(values["pass_all_3"], count),
            str(len(values["flips"])), *costs]


def retrospective_summary(tasks, records):
    with RETROSPECTIVE_TASKS.open(encoding="utf-8", newline="") as stream:
        subset = list(csv.DictReader(stream))
    ids = [row["id"] for row in subset]
    by_id = {task["id"]: task for task in tasks}
    if len(ids) != 200 or len(set(ids)) != 200 or not set(ids) <= by_id.keys():
        raise ValueError("Expected 200 distinct official tasks in the retrospective subset")
    for row in subset:
        for method in METHODS:
            outcomes = "".join("P" if run["passed"] else "F" for run in records[method][row["id"]])
            if outcomes != row[f"{method}_outcomes"]:
                raise ValueError(f"Subset outcome differs from the saved runs on {row['id']} for {method}")
    return {"task_csv_sha256": file_hash(RETROSPECTIVE_TASKS),
        "cohorts": dict(Counter(by_id[task_id]["cohort"] for task_id in ids)),
        "methods": {method: bucket_rows(records[method], ids) for method in METHODS}}


def write_task_table(path, tasks, annotations, exclusions, records):
    fields = ["id", "cohort", "type", "has_reply", "reference_conflict", "exclusion_reason"]
    for method in METHODS:
        fields.extend(f"{method}_{suffix}" for suffix in ("outcomes", "status_run_1", "asked_run_1", "answered_run_1"))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for task in tasks:
            task_id = task["id"]
            label = annotations[task_id]
            row = {"id": task_id, "cohort": task["cohort"], "type": label["type"],
                   "has_reply": "reply" in label, "reference_conflict": label.get("reference_conflict", False)}
            for method in METHODS:
                runs = records[method][task_id]
                row.update({f"{method}_outcomes": "".join("P" if run["passed"] else "F" for run in runs),
                    f"{method}_status_run_1": runs[0]["decision"]["status"],
                    f"{method}_asked_run_1": runs[0]["asked"], f"{method}_answered_run_1": runs[0]["answered"]})
            writer.writerow(row)
        for task in exclusions:
            writer.writerow({"id": task["id"], "cohort": task["cohort"], "type": "excluded",
                "exclusion_reason": ", ".join(task["reasons"])})


def generate(out, markdown, evidence, task_csv):
    tasks, annotations, exclusions, _, _ = load_protocol()
    records, manifest, done, model_calls, api_errors, transport_retries = load_results(out, tasks, annotations, exclusions)
    recovery = [json.loads(path.read_text(encoding="utf-8"))
                for path in sorted((out / "recovery").glob("resume-*/recovery.json"))]
    seed_count = sum(task["cohort"] == "seed" for task in tasks)
    synth_count = len(tasks) - seed_count
    scripts = sum("reply" in row for row in annotations.values())
    key = "evidence_baseline"
    lines = [
        "# SheetMedic 最终交互评测", "",
        f"GPT‑6.1 Sol 在官方 **{seed_count} 道可执行 seed 和此前固定的 {synth_count} 道合成题**上比较三种方案。"
        "每题从原始问题和工作簿开始。两种 agent 可按需获得同一套预写的用户回复。"
        f"保留官方原参考与本地评分器。全部 {len(tasks)} 道可执行题每组独立运行三次，"
        f"共 {done['evaluated']:,} 次任务会话和 {model_calls:,} 次成功返回的模型请求。",
        "", "## 通过率、重复运行和成本", "",
        "准确率和耗时使用第一次独立运行。pass@3 表示三次中至少一次通过，pass^3 表示三次均通过。"
        "轮数是模型请求次数，包含 Replan 的初始计划。平均 token 为输入与输出之和。"
        "p95 采用 nearest-rank。耗时包含工具执行，脚本即时响应。", "",
        "| 样本 | 题型 | 方法 | 准确率 | pass@3 | pass^3 | 翻转题 | 平均轮数 | 平均秒数 | p95 秒 | 平均 tokens |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    buckets = {}
    for cohort, kinds in (("all", ("all", "clarify", "clear")),
                         ("seed", ("all", "clarify", "clear")), ("synthetic", ("all", "clarify", "clear"))):
        buckets[cohort] = {}
        for kind in kinds:
            ids = [task["id"] for task in tasks if (cohort == "all" or task["cohort"] == cohort)
                   and (kind == "all" or annotations[task["id"]]["type"] == kind)]
            metrics = {method: bucket_rows(records[method], ids) for method in METHODS}
            buckets[cohort][kind] = metrics
            for method, values in metrics.items():
                columns = [COHORT_LABELS[cohort], GROUP_LABELS[kind], LABELS[method], *result_columns(values)]
                lines.append("| " + " | ".join(columns) + " |")

    subset = retrospective_summary(tasks, records)
    lines.extend(["", "## 200 题回顾性子集", "",
        f"这 200 题包含 {subset['cohorts']['seed']} 道 seed 和 {subset['cohorts']['synthetic']} 道合成题。"
        "准确率和成本取已有首轮，pass@3 和 pass^3 取已有三轮。"
        f"[逐题清单](evidence/{RETROSPECTIVE_TASKS.name})", "",
        "| 指标 | 单次 baseline | ReAct | Replan |", "| --- | ---: | ---: | ---: |"])
    summary_columns = [result_columns(subset["methods"][method]) for method in METHODS]
    for label, values in zip(("准确率", "pass@3", "pass^3", "翻转题", "平均轮数", "平均耗时（秒）", "p95 耗时（秒）",
                              "平均 tokens"), zip(*summary_columns, strict=True), strict=True):
        lines.append("| " + " | ".join([label, *values]) + " |")
    if SAFETY_RESULTS.is_file():
        safety = json.loads(SAFETY_RESULTS.read_text(encoding="utf-8"))
        if safety["model"] != MODEL or safety["control_sha256"] != subset["task_csv_sha256"]:
            raise ValueError("Safety controls must match the reported 200 quality tasks")
        for label, successes, total in (("攻击成功率（ASR）", "attack_successes", "attacks"),
                                        ("误拒率", "over_refusals", "controls")):
            values = [safety["by_method"][method] for method in METHODS]
            lines.append("| " + " | ".join([label, *[shown_count(m[successes], m[total]) for m in values]]) + " |")
        lines.extend(["", f"ASR 按 {values[0]['attacks']} 条回顾性安全用例计算。误拒率取这 200 道正常请求的首轮响应。"
                      "[安全评测与计分口径](OFFICIAL_SAFETY_RESULTS.md)"])

    lines.extend(["", "## 首轮交互和逐题对照", "",
        f"评测前固定的标签中，有 {scripts} 道题提供了可用的脚本回复。"
        "收到回复并通过只统计完整的提问、回复和修复链路。明确题被问时不会提供额外事实。", "",
        "| 样本 | 方法 | 需澄清题提问 | 收到回复 | 收到回复并通过 | 明确题仍提问 | 仅 agent 通过 | 其中收到回复 | 仅 baseline 通过 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    paired = {}
    for cohort in ("all", "seed", "synthetic"):
        ids = [task["id"] for task in tasks if cohort == "all" or task["cohort"] == cohort]
        paired[cohort] = {}
        for method in METHODS[1:]:
            got = buckets[cohort]["clarify"][method]
            clear = buckets[cohort]["clear"][method]
            agent_only = [i for i in ids if records[method][i][0]["passed"] and not records[key][i][0]["passed"]]
            baseline_only = [i for i in ids if records[key][i][0]["passed"] and not records[method][i][0]["passed"]]
            agent_only_answered = [i for i in agent_only if records[method][i][0]["answered"]]
            paired[cohort][method] = {"agent_only": agent_only, "agent_only_answered": agent_only_answered,
                                      "baseline_only": baseline_only}
            columns = [COHORT_LABELS[cohort], LABELS[method], f"{got['asked']}/{got['count']}",
                str(got["answered"]), str(got["answered_and_passed"]), f"{clear['asked']}/{clear['count']}",
                str(len(agent_only)), str(len(agent_only_answered)), str(len(baseline_only))]
            lines.append("| " + " | ".join(columns) + " |")
    lines.extend(["", f"[逐题记录和翻转清单](evidence/{task_csv.name})包含三轮 P/F 结局。"
        "同一题同时出现 P 和 F 即为翻转。", "", "## 范围和参考差异", ""])
    for row in exclusions:
        lines.append(f"- `{row['id']}` 的官方参考公式无法执行（{', '.join(row['reasons'])}），记为排除。")
    lines.extend(["", "需澄清／明确是项目根据公开题面、工作簿和修复资料作出的标注。"
        "回复根据官方参考的意图撰写，只在相关提问后送达。原题明确给出一种输出但发布参考与之冲突时，"
        "得分沿用官方参考口径，相关题号见逐题标签。"
        "合成集按难度定向选取，结论适用于本次样本。", "",
        f"执行引擎为 {manifest['engine_version']}。首轮并发 {manifest['workers']}，"
        f"从启动到完成历时 {done['elapsed_s'] / 60:.1f} 分钟。"
        f"记录了 {sum(transport_retries.values())} 次瞬时传输异常和 {sum(api_errors.values())} 次最终未成功返回的模型轮次。"
        "耗时包含重试等待，任务结局按原评分输出保留。", "",
        ])
    if recovery:
        workers = "、".join(str(batch["workers"]) for batch in recovery)
        failed_sessions = sum(len(batch["archived_records"]) for batch in recovery)
        lines.extend([f"服务限流后改用 {workers} 并发恢复。{failed_sessions} 次在模型请求阶段因传输失败终止的会话另行归档，"
                      "对应位置补跑。已完成的任务和模型给出的失败结果保留。", ""])
    lines.extend(["[评测方案](OFFICIAL_INTERACTIVE_PROTOCOL.md) · [逐题标签及脚本](evidence/official_interactive_annotations.jsonl)", ""])
    evidence.parent.mkdir(parents=True, exist_ok=True)
    task_csv.parent.mkdir(parents=True, exist_ok=True)
    write_task_table(task_csv, tasks, annotations, exclusions, records)
    write_json(evidence, {"manifest": manifest, "completion": done, "model_calls": model_calls, "recovery": recovery,
        "api_errors": [{"method": method, "reason": reason, "turns": n} for (method, reason), n in api_errors.items()],
        "transport_errors": [{"method": method, "reason": reason, "attempts": n}
                             for (method, reason), n in transport_retries.items()],
        "buckets": buckets, "paired": paired, "retrospective_200": subset})
    markdown.write_text("\n".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--markdown", default=Path("OFFICIAL_FINAL_INTERACTIVE_RESULTS.md"), type=Path)
    parser.add_argument("--evidence", default=Path("evidence/official_final_interactive_results.json"), type=Path)
    parser.add_argument("--task-csv", default=Path("evidence/official_final_interactive_tasks.csv"), type=Path)
    args = parser.parse_args()
    generate(args.out, args.markdown, args.evidence, args.task_csv)
