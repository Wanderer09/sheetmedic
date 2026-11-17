"""Report paired accuracy and running costs for the presentation or final tasks."""

import argparse
import json
from pathlib import Path

from report import read_runs, summary


LABELS = {
    "baseline": "Single-call baseline",
    "agent": "SheetMedic ReAct",
    "scoped": "SheetMedic scoped ReAct",
    "planned": "SheetMedic plan-test-replan",
    "sheetagent": "SheetAgent adapted",
}
METRICS = ("Accuracy", "Average turns", "Mean latency (s)", "p95 latency (s)", "Average tokens")


def paired_summary(agent, baseline):
    left, right = summary(agent), summary(baseline)
    return [f"| {key} | {a} | {b} |" for key, a, b in zip(
        METRICS, left, right, strict=True,
    )]


def build_report(run_dir):
    config = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    ids = config["task_ids"]
    if "comparison_methods" in config:
        return final_comparison(run_dir, config, ids)
    method = config["agent_method"]
    agent = read_runs(run_dir, ids, method, "main")
    baseline = read_runs(run_dir, ids, "baseline", "main")
    agent_label = {"agent": "SheetMedic ReAct", "scoped": "SheetMedic scoped ReAct"}[method]
    lines = [
        f"# SheetMedic comparison on {len(ids)} tasks", "",
        f"Model: {config['model']}. Recalculation: {config['engine']} {config['engine_version']}.",
        "Each method ran once per task. Latency includes workbook operations and excludes offline grading. "
        "Task success uses calculation outputs on visible and changed inputs or a clarification rubric.",
        "", f"| Metric | {agent_label} | Single-call baseline |", "| --- | ---: | ---: |",
        *paired_summary(agent, baseline),
    ]
    cohorts = [("Frozen Week 6", "t"), ("Authored extension", "x")]
    lines += ["", f"| Task group | {agent_label} passed | Baseline passed | Count |", "| --- | ---: | ---: | ---: |"]
    for name, prefix in cohorts:
        a = [row for row in agent if row["id"].startswith(prefix)]
        b = [row for row in baseline if row["id"].startswith(prefix)]
        if a:
            lines.append(f"| {name} | {sum(row['passed'] for row in a)} | {sum(row['passed'] for row in b)} | {len(a)} |")
    only_agent = [a["id"] for a,b in zip(agent, baseline, strict=True) if a["passed"] and not b["passed"]]
    only_baseline = [a["id"] for a,b in zip(agent, baseline, strict=True) if b["passed"] and not a["passed"]]
    lines += ["", f"Only the agent passed {len(only_agent)} tasks. Only the baseline passed {len(only_baseline)}.", "",
              "The authored extension uses template families with several data variants. "
              "This evaluation describes behavior on these tasks rather than independent estimates for every variant."]
    return "\n".join(lines) + "\n"


def final_comparison(run_dir, config, ids):
    methods = config["comparison_methods"]
    if len(ids) < 200 or set(methods) != {"baseline", "scoped", "planned", "sheetagent"}:
        raise ValueError("The final comparison needs 200+ tasks and all four methods.")
    rescoring = config.get("rescoring")
    if rescoring and (not rescoring.get("complete") or rescoring.get("record_count") != 4 * len(ids)):
        raise ValueError("Offline rescoring is incomplete.")
    order = ("scoped", "planned", "baseline", "sheetagent")
    records = {method: read_runs(run_dir, ids, method, "main") for method in order}
    summaries = [summary(records[method]) for method in order]
    columns = " | ".join(LABELS[method] for method in order)
    numbers = " | ".join("---:" for _ in order)
    lines = [
        "# SheetMedic final evaluation", "",
        f"Model: {config['model']}. Recalculation: {config['engine']} {config['engine_version']}.",
        f"Each method ran once on the same {len(ids)} tasks. The agent workflows shared the same "
        f"limit of {config['max_turns']} model requests per task. Accuracy is the fraction of tasks that passed "
        "the shared execution checks or missing-information rubric.", "",
        f"| Metric | {columns} |", f"| --- | {numbers} |",
    ]
    if config.get("api_endpoint") == "responses":
        lines[3:3] = [
            f"API: Responses. Reasoning effort: {config['reasoning_effort']}. "
            f"Per-response output limit: {config['max_tokens']} tokens, including reasoning tokens. "
            "The model does not support temperature. " +
            ("This report applies the corrected grader to the frozen model outputs."
             if rescoring else "This run uses the same task set and grader as the earlier model."),
            "",
        ]
    for metric, *values in zip(METRICS, *summaries, strict=True):
        lines.append(f"| {metric} | {' | '.join(values)} |")
    lines += ["", f"| Task group | {columns} | Number of tasks |", f"| --- | {numbers} | ---: |"]
    groups = {
        "Frozen Week 6": [i for i, task_id in enumerate(ids) if task_id.startswith("t")],
        "Authored extension": [i for i, task_id in enumerate(ids) if task_id.startswith("x")],
        "Unanswerable": [i for i, item in enumerate(records["scoped"]) if item["type"] == "unanswerable"],
    }
    for group, indices in groups.items():
        values = [str(sum(records[method][i]["passed"] for i in indices)) for method in order]
        lines.append(f"| {group} | {' | '.join(values)} | {len(indices)} |")
    if rescoring:
        lines += [
            "", "## Offline rescoring", "",
            f"Grader: {rescoring['grader_version']}. All {rescoring['record_count']} saved decisions and "
            "output workbooks were rescored with one shared grader. Visible outputs and hidden-input checks "
            "were recalculated locally. No model calls or new model tokens were used. Task data, reference "
            "answers, original traces and workbooks were verified unchanged by SHA-256 fingerprints.", "",
            "Clarification checks now accept direct input questions and equivalent wording such as 'twice', "
            "'Should ...?' and 'Does ...?'. They require a question/request about the relevant missing input "
            "or choice and retain the rubric's required alternatives/diagnosis. These are deterministic "
            "English rubric checks, not an LLM judge. Outside-target float values allow up to eight ULPs "
            "of serialization rounding; integers, text, cell types and formulas still compare exactly. "
            "Calculated-output tolerances and reference checks were not changed.", "",
            f"| Score version | {columns} |", f"| --- | {numbers} |",
        ]
        for label, key in (("Original automatic score", "original_grading"), ("Corrected score", None)):
            values = [str(sum((row[key] if key else row)["passed"] for row in records[method]))
                      + f"/{len(ids)}" for method in order]
            lines.append(f"| {label} | {' | '.join(values)} |")
        lines += ["", f"Offline scoring took {rescoring['elapsed_s']:.2f} seconds, excluding engine startup. "
                  "Turns, latency and token metrics in the main table remain those of the original model runs. "
                  "The original scores are retained in each rescored record under original_grading. "
                  "See [the rescoring audit](evidence/gpt61sol_rescore_audit.json) for all changed decisions "
                  "and remaining failures. The earlier model's uncorrected scores are historical and should "
                  "not be used as a controlled model comparison against this corrected table."]
    lines += [
        "", "The separate 50-task safety evaluation used the earlier gpt-4.1-mini and Excel configuration. "
        "Its score is not a new safety measurement of this model run. "
        "See [the saved safety report](safety_v2_results.md) for every failure.", "",
        "The SheetAgent comparison uses the pinned upstream Planner and Informer prompts with a local read-only "
        "SQL interface and a restricted workbook action interpreter. The optional Retriever is disabled. "
        "Its numbers describe this adaptation.", "",
        "The authored tasks include templates with different inputs. Their aggregate pass rate describes this "
        "benchmark and does not estimate performance on independent spreadsheet tasks. Visible recalculation "
        "can validate execution while still missing semantic errors that only appear on changed inputs.",
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = build_report(args.run_dir)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    args.out.write_text(report, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
