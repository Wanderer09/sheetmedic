"""Report paired accuracy and running costs for the presentation or final tasks."""

import argparse
import json
from pathlib import Path

from report import read_runs, summary


def paired_summary(agent, baseline):
    left, right = summary(agent), summary(baseline)
    return [f"| {key} | {a} | {b} |" for key, a, b in zip(
        ("Accuracy", "Average turns", "Mean latency (s)", "p95 latency (s)", "Average tokens"),
        left, right, strict=True,
    )]


def build_report(run_dir):
    config = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    ids = config["task_ids"]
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
