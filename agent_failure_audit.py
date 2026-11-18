"""Analyze the original 57 seed and fixed 200 synthetic runs without model calls."""

from collections import Counter
import hashlib
import json
from pathlib import Path

from eval import write_json
from official_eval import runtime_fingerprint


ROOT = Path(__file__).resolve().parent
SOURCE_RUN = ROOT / "runs/official-gpt61sol"


def cohorts():
    seeds = [json.loads(line) for line in (ROOT / "official_seed_tasks.jsonl").read_text(encoding="utf-8").splitlines()]
    selection = json.loads((ROOT / "evidence/official_synthetic200_selection.json").read_text(encoding="utf-8"))
    synthetic = {t["id"]: t for t in map(json.loads, (ROOT / "official_synthetic_tasks.jsonl").read_text(encoding="utf-8").splitlines())}
    return {"seed": seeds, "synthetic200": [synthetic[item["id"]] for item in selection["selected"]]}


def source_row(task_id, method):
    path = SOURCE_RUN / "records" / method / "main" / f"{task_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def classification(row):
    status = row["decision"]["status"]
    if row["passed"]:
        return "pass"
    if status != "repair":
        return status
    if "Array output" in row["grade_reason"]:
        return "array_output_mismatch"
    if any(check.get("error") for check in row["checks"]):
        return "formula_execution_error"
    return "output_mismatch"


def generate():
    groups = cohorts()
    original = json.loads((SOURCE_RUN / "manifest.json").read_text(encoding="utf-8"))
    assert runtime_fingerprint() == original["runtime_fingerprint"]
    audit = {"source_runtime_fingerprint": runtime_fingerprint(), "groups": {}, "records": []}
    pilot = []
    for cohort, tasks in groups.items():
        data = {method: [source_row(t["id"], method) for t in tasks] for method in ("baseline", "react", "plan")}
        summary = {}
        for method, rows in data.items():
            summary[method] = {
                "passed": sum(row["passed"] for row in rows),
                "count": len(rows),
                "outcomes": dict(Counter(classification(row) for row in rows)),
                "tool_errors": dict(Counter(
                    str(event["result"]["error"]).split(":", 1)[0]
                    for row in rows for event in row["trace"]
                    if event["kind"] == "tool" and isinstance(event.get("result"), dict) and event["result"].get("error")
                )),
                "at_turn_limit": sum(row["turns"] >= original["max_turns"] for row in rows),
            }
            for task, row in zip(tasks, rows, strict=True):
                path = SOURCE_RUN / "records" / method / "main" / f"{task['id']}.json"
                audit["records"].append({"id": task["id"], "cohort": cohort, "method": method,
                    "passed": row["passed"], "classification": classification(row),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        audit["groups"][cohort] = {"methods": summary,
            "expected_types": dict(Counter(type(t["expected"]).__name__ for t in tasks)),
            "blank_expected": sum(t["expected"] == "" for t in tasks),
            "zero_expected": sum(isinstance(t["expected"], (int, float)) and t["expected"] == 0 for t in tasks)}
        # Development cases are frozen before any new model runs. Cover successes,
        # clarification failures, and submitted but incorrect formulas in each cohort.
        buckets = {}
        for task, baseline, react in zip(tasks, data["baseline"], data["react"], strict=True):
            key = (classification(react), bool(baseline["passed"]))
            buckets.setdefault(key, []).append(task["id"])
        for bucket in buckets.values():
            bucket.sort(key=lambda i: hashlib.sha256(("sheetmedic-dev-v3:" + i).encode()).hexdigest())
        picked = []
        while len(picked) < 24:
            for key in sorted(buckets):
                if buckets[key] and len(picked) < 24:
                    picked.append(buckets[key].pop())
        pilot.extend(picked)
    audit["development_ids"] = pilot
    audit["development_selection"] = "24 per cohort, outcome-stratified using old results; frozen before new runs; not a held-out benchmark"
    write_json(ROOT / "evidence/agent_v3_failure_audit.json", audit)
    write_json(ROOT / "evidence/agent_v3_development_ids.json", {"ids": pilot, "selection": audit["development_selection"]})
    print(json.dumps({"groups": audit["groups"], "development_tasks": len(pilot)}))


if __name__ == "__main__":
    generate()
