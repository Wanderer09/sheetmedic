"""Rescore all four methods from saved decisions/XLSX files, without model calls."""

import argparse
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
from unittest.mock import patch

from eval import FINAL_METHODS, grade, implementation_fingerprint, load_tasks, task_fingerprint, write_json
from grading import GRADER_VERSION
from repair import Decision
from report import read_runs
from workbooks import calculation_engine, temporary_workdir


ROOT = Path(__file__).resolve().parent


@contextmanager
def offline_only():
    """Fail immediately if a future refactor accidentally attempts an API call."""
    message = "Model/API calls are forbidden during offline rescoring."
    with patch("repair.ChatAPI.call", side_effect=RuntimeError(message)), \
            patch("httpx.Client.send", side_effect=RuntimeError(message)), \
            patch("httpx.AsyncClient.send", side_effect=RuntimeError(message)):
        yield


def artifact_paths(source, config, records):
    paths = [source / "manifest.json"]
    for method in config["comparison_methods"]:
        for row in records[method]:
            paths.append(source / "records" / method / "main" / f"{row['id']}.json")
            if row.get("workbook"):
                workbook = (source / row["workbook"]).resolve()
                if not workbook.is_relative_to(source):
                    raise ValueError("Source output workbook escapes the source run.")
                paths.append(workbook)
    if any(not path.is_file() for path in paths):
        raise ValueError("The source run has missing records or workbooks.")
    return sorted(set(paths))


def fingerprint(paths, root):
    digest = hashlib.sha256()
    for path in paths:
        name = path.relative_to(root).as_posix().encode()
        data = path.read_bytes()
        digest.update(len(name).to_bytes(8, "big") + name)
        digest.update(len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


def rescore(source, out, tasks_path, engine):
    source, out = source.resolve(), out.resolve()
    if source.is_relative_to(out) or out.is_relative_to(source):
        raise ValueError("The new run must be separate from the immutable source run.")
    if out.exists() and any(out.iterdir()):
        raise ValueError("Use an empty output directory; rescoring never overwrites a run.")
    config = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if set(config["comparison_methods"]) != set(FINAL_METHODS):
        raise ValueError("All four methods are required.")
    if config["engine_version"] != engine.version:
        raise ValueError("Recalculation engine version differs from the original run.")
    tasks = load_tasks(tasks_path)
    if [task["id"] for task in tasks] != config["task_ids"]:
        raise ValueError("Task IDs/order differ from the original run.")
    task_hash = task_fingerprint(tasks_path, tasks)
    if task_hash != config["task_fingerprint"]:
        raise ValueError("Tasks or input workbooks differ from the original run.")
    records = {method: read_runs(source, config["task_ids"], method, "main")
               for method in config["comparison_methods"]}
    paths = artifact_paths(source, config, records)
    source_hash = fingerprint(paths, source)
    metadata = {
        "grader_version": GRADER_VERSION, "implementation": implementation_fingerprint(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "source_run": os.path.relpath(source, out).replace("\\", "/"),
        "source_artifacts_sha256": source_hash, "source_artifact_count": len(paths),
        "source_manifest_sha256": hashlib.sha256((source / "manifest.json").read_bytes()).hexdigest(),
        "new_model_calls": 0, "new_model_tokens": 0,
        "performance_metrics": "Preserved from the original model runs; rescoring is offline.",
        "started_at": datetime.now(timezone.utc).isoformat(), "complete": False,
    }
    new_config = {**config, "rescoring": metadata}
    write_json(out / "manifest.json", new_config)
    audit = {"model": config["model"], "task_count": len(tasks), "rescoring": metadata,
             "methods": {}, "changed": [], "remaining_failures": []}
    start = time.monotonic()
    with offline_only():
        for method, rows in records.items():
            total = {"original_passed": sum(row["passed"] for row in rows), "passed": 0,
                     "exact_passed": 0, "unanswerable_passed": 0, "changed": 0}
            for index, (task, row) in enumerate(zip(tasks, rows, strict=True), start=1):
                decision = Decision(**row["decision"])
                output = (source / row["workbook"]).resolve() if row.get("workbook") else out / "absent.xlsx"
                score_start = time.monotonic()
                with temporary_workdir("rescore") as directory:
                    visible = None
                    if task["type"] == "exact" and decision.status == "repair":
                        result, = engine.calculate(output, [(task["sheet"], task["cell"])])
                        visible = result.as_dict()
                    passed, reason, checks = grade(task, decision, tasks_path.parent / task["workbook"],
                                                   output, visible, engine, Path(directory))
                revised = deepcopy(row)
                revised["original_grading"] = {key: row[key] for key in
                                               ("passed", "grade_reason", "checks", "grader_latency_s")}
                revised.update(passed=passed, grade_reason=reason, checks=checks)
                revised["rescore_latency_s"] = round(time.monotonic() - score_start, 5)
                revised["workbook"] = os.path.relpath(output, out).replace("\\", "/") if row.get("workbook") else None
                write_json(out / "records" / method / "main" / f"{task['id']}.json", revised)
                total["passed"] += passed
                total[f"{task['type']}_passed"] += passed
                if passed != row["passed"]:
                    total["changed"] += 1
                    audit["changed"].append({"method": method, "id": task["id"], "type": task["type"],
                                             "before": row["passed"], "after": passed,
                                             "old_reason": row["grade_reason"], "new_reason": reason,
                                             "decision": row["decision"]})
                if not passed:
                    audit["remaining_failures"].append({"method": method, "id": task["id"],
                                                        "reason": reason, "decision": row["decision"]})
                if index % 50 == 0 or index == len(tasks):
                    print(f"{method}: {index}/{len(tasks)} rescored, {total['passed']} passed", flush=True)
            audit["methods"][method] = total
    if fingerprint(paths, source) != source_hash or task_fingerprint(tasks_path, tasks) != task_hash:
        raise RuntimeError("Original artifacts changed during rescoring.")
    metadata.update(complete=True, elapsed_s=round(time.monotonic() - start, 3),
                    finished_at=datetime.now(timezone.utc).isoformat(), original_artifacts_unchanged=True,
                    record_count=sum(len(rows) for rows in records.values()))
    write_json(out / "manifest.json", new_config)
    write_json(out / "rescore_audit.json", audit)
    print(json.dumps(audit["methods"], ensure_ascii=True), flush=True)
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tasks", type=Path)
    parser.add_argument("--soffice", required=True)
    args = parser.parse_args()
    try:
        config = json.loads((args.source / "manifest.json").read_text(encoding="utf-8"))
        tasks = (args.tasks or ROOT / config["tasks"]).resolve()
        with offline_only(), calculation_engine(config["engine"], args.soffice) as engine:
            rescore(args.source, args.out, tasks, engine)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"Rescoring failed: {exc}\n")


if __name__ == "__main__":
    main()
