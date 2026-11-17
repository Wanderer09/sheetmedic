"""Generate the Week 6 Markdown report from a complete batch of saved runs."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
from statistics import mean

from eval import AGENT_MAIN, BASELINE_MAIN, REPEATS


def read_runs(directory, ids, method, phase):
    paths = [directory / "records" / method / phase / f"{i}.json" for i in ids]
    missing = [path.stem for path in paths if not path.is_file()]
    if missing:
        raise ValueError(f"{method}/{phase} is missing {len(missing)} runs: {', '.join(missing)}")
    records = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    for record, task_id in zip(records, ids, strict=True):
        if (record["id"], record["method"], record["phase"]) != (task_id, method, phase):
            raise ValueError(f"Run identity does not match its path: {method}/{phase}/{task_id}")
    return records


def summary(records):
    latency = sorted(row["latency_s"] for row in records)
    tokens = [row["input_tokens"] + row["output_tokens"] for row in records
              if row["input_tokens"] is not None and row["output_tokens"] is not None]
    return [
        f"{sum(row['passed'] for row in records)}/{len(records)} "
        f"({mean(row['passed'] for row in records):.1%})",
        f"{mean(row['turns'] for row in records):.2f}",
        f"{mean(latency):.2f}",
        f"{latency[math.ceil(0.95 * len(latency)) - 1]:.2f}",
        f"{mean(tokens):,.1f} ({len(tokens)}/{len(records)} with usage)" if tokens else "—",
    ]


def generate(directory, failure_text):
    config = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    ids = config["task_ids"]
    if len(ids) != 50:
        raise ValueError("The Week 6 report requires all 50 tasks.")
    agent = read_runs(directory, ids, *AGENT_MAIN)
    baseline = read_runs(directory, ids, *BASELINE_MAIN)
    repeat = [read_runs(directory, ids, *phase) for phase in REPEATS]
    by_task = dict(zip(ids, zip(*repeat, strict=True), strict=True))
    counts = Counter(sum(run["passed"] for run in runs) for runs in by_task.values())
    flips = {task_id: "".join("P" if run["passed"] else "F" for run in runs)
             for task_id, runs in by_task.items() if 0 < sum(run["passed"] for run in runs) < 3}
    lines = [
        "# SheetMedic Week 6 evaluation", "",
        f"Model: {config['model']}. Formula engine: {config['engine']} {config['engine_version']}. "
        f"Temperature {config['temperature']}, at most {config['max_turns']} model turns per agent run, "
        f"{config['workers']} concurrent tasks.",
        "", "## Main comparison", "",
        "Each method ran once on the same 50 tasks. A turn is one logical model request. "
        "Latency includes workbook operations and excludes offline grading. p95 uses the nearest-rank method. "
        "Average tokens include input and output for runs with complete API usage.",
        "", "| Metric | SheetMedic ReAct | Single-call baseline |", "| --- | ---: | ---: |",
    ]
    for label, a, b in zip(
        ("Accuracy", "Average turns", "Mean latency (s)", "p95 latency (s)", "Average tokens"),
        summary(agent), summary(baseline), strict=True,
    ):
        lines.append(f"| {label} | {a} | {b} |")
    lines.extend([
        "", "## Agent consistency", "",
        "Three additional fresh agent runs per task. The main comparison run is excluded.",
        "", "| Metric | SheetMedic ReAct |", "| --- | ---: |",
        f"| pass@3 (at least one pass) | {50 - counts[0]}/50 ({(50 - counts[0])/50:.1%}) |",
        f"| pass^3 (three passes) | {counts[3]}/50 ({counts[3]/50:.1%}) |",
        f"| Tasks that flip | {len(flips)}/50 |", "",
        "Flips in repeat order (P = pass, F = fail).", "",
        ", ".join(f"{task_id} ({outcomes})" for task_id, outcomes in flips.items()) or "None.",
        "", "## Failure analysis", "", failure_text.strip(), "",
    ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--failure", required=True, type=Path, help="Paragraph grounded in a saved failing trace")
    parser.add_argument("--out", default=Path("results.md"), type=Path)
    args = parser.parse_args()
    try:
        failure = args.failure.read_text(encoding="utf-8").strip()
        if not failure:
            raise ValueError("Supply a failure-analysis paragraph grounded in a saved trace.")
        report = generate(args.run_dir, failure)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    args.out.write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
