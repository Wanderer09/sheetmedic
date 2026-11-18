"""Verify a full optimization run against unchanged inputs, grader and saved traces."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from openpyxl import load_workbook

from agent_failure_audit import ROOT, SOURCE_RUN, cohorts
from agent_v3_eval import fingerprint
from eval import grade, task_fingerprint, write_json
from official_data import enable_functions
from official_eval import runtime_fingerprint
from repair import Decision, parse_decision
from workbooks import same_value, temporary_workdir, xlsx_formula


def verify(run):
    enable_functions()
    load = lambda path: json.loads(path.read_text(encoding="utf-8"))
    sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    config = load(run / "manifest.json")
    assert config["scope"] == "full" and load(run / "completion.json")["complete"]
    original = load(SOURCE_RUN / "manifest.json")
    assert runtime_fingerprint() == config["source_runtime_fingerprint"] == original["runtime_fingerprint"]
    assert fingerprint() == config["runtime_fingerprint"]
    for name in ("repair_first.py", "agent_v3_eval.py"):
        assert (run / "implementation" / name).read_bytes() == (ROOT / name).read_bytes()
    for cohort in ("seed", "synthetic"):
        path = ROOT / f"official_{cohort}_tasks.jsonl"
        tasks = list(map(json.loads, path.read_text(encoding="utf-8").splitlines()))
        assert task_fingerprint(path, tasks) == original["task_fingerprints"][cohort]
    groups = cohorts()
    assert {c: len(ts) for c, ts in groups.items()} == {"seed": 57, "synthetic200": 200}
    tasks = {t["id"]: t for ts in groups.values() for t in ts}
    assert set(tasks) == set(config["task_ids"]) and len(config["task_ids"]) == 257
    for cohort, ts in groups.items():
        file = ROOT / f"official_{'seed' if cohort == 'seed' else 'synthetic'}_tasks.jsonl"
        assert task_fingerprint(file, ts) == config["input_fingerprints"][cohort]
    source_audit = load(ROOT / "evidence/agent_v3_failure_audit.json")
    for old in source_audit["records"]:
        path = SOURCE_RUN / "records" / old["method"] / "main" / f"{old['id']}.json"
        assert sha(path) == old["sha256"]
    statuses = Counter(); models = Counter(); responses = []; outcomes = {}; records = 0
    with temporary_workdir("optimization-verification") as scratch:
        for method in config["methods"]:
            directory = run / "records" / method / "main"
            paths = {p.stem: p for p in directory.glob("*.json")}
            assert set(paths) == set(tasks)
            outcomes[method] = {"seed": 0, "synthetic200": 0}
            for task_id, task in tasks.items():
                row = load(paths[task_id]);records += 1
                assert (row["id"], row["method"], row["phase"]) == (task_id, method, "main")
                assert row["source_index"] == task["source_index"] and row["cohort"] == task["cohort"]
                assert not task["checks"]
                model_events = [e for e in row["trace"] if e["kind"] == "model"]
                assert row["turns"] == len(model_events) <= 10
                if method == "policy_baseline":
                    assert len(model_events) <= 1 and row["tool_calls"] == 0
                for event in model_events:
                    metadata = event.get("api") or {}
                    model = metadata.get("model", "no_response")
                    assert model in ("gpt-6.1-sol", "no_response")
                    models[model] += 1;statuses[metadata.get("status", "no_response")] += 1
                    if metadata.get("response_id"):
                        responses.append(metadata["response_id"])
                decision = Decision(**row["decision"])
                visible = next((check for check in row["checks"] if check.get("input") == "visible"), None)
                output = run / row["workbook"] if row.get("workbook") else Path(scratch) / "missing.xlsx"
                passed, reason, _ = grade(task, decision, ROOT / task["workbook"], output, visible, None, Path(scratch))
                arrays = [c for c in row["checks"] if c.get("input") == "array_output"]
                for check in arrays:
                    actual, expected = check["actual"], check["expected"]
                    matched = actual["shape"] == expected["shape"] and all(same_value(a,b) for ar,br in zip(actual["values"],expected["values"]) for a,b in zip(ar,br))
                    assert matched == check["matched"]
                    passed = passed and matched
                assert passed == row["passed"], (task_id, method, reason, row["grade_reason"])
                if row["passed"]:
                    assert parse_decision(model_events[-1]["content"]).formula == decision.formula
                    book = load_workbook(output)
                    assert book[task["sheet"]][task["cell"]].value == xlsx_formula(decision.formula)
                    book.close()
                    outcomes[method]["seed" if task["cohort"] == "seed" else "synthetic200"] += 1
    assert len(responses) == len(set(responses))
    assert records == 771
    if (run / "warm_start.json").exists():
        warm = load(run / "warm_start.json")
        for row in warm["records"]:
            path = Path("records") / row["method"] / "main" / f"{row['id']}.json"
            assert sha(run / path) == row["sha256"] == sha(Path(warm["source"]) / path)
    submission = load(ROOT / "evidence/week6_seed50_minimal_package.json")
    assert sha(ROOT / submission["archive"]) == submission["archive_sha256"]
    result = {"complete": True, "original_inputs_and_grader_unchanged": True, "original_records_unchanged": True,
        "current_code_matches_run_snapshot": True, "records_checked": records, "stored_grades_replayed_without_model_or_engine": True,
        "passed_formulas_match_model_final_outputs": True, "scores": outcomes, "actual_models": dict(models),
        "response_statuses": dict(statuses), "unique_model_responses": len(responses), "submission_archive_unchanged": True}
    write_json(ROOT / "evidence/agent_v3_full_verification.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    verify(parser.parse_args().run)
