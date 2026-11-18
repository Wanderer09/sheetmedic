"""Compare repair-first agents and a policy-matched baseline on frozen official tasks."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import shutil
import time

from agent_failure_audit import ROOT, SOURCE_RUN, cohorts
from eval import SESSIONS, task_fingerprint, write_json
from official_data import enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official, runtime_fingerprint
from repair import ChatAPI, project_key
from repair_first import PolicyBaselineSession, RepairFirstPlannedSession, RepairFirstSession
from report import read_runs, summary
from workbooks import calculation_engine


METHODS = {"policy_baseline": PolicyBaselineSession, "react_v3": RepairFirstSession, "plan_v3": RepairFirstPlannedSession}


def fingerprint():
    h = hashlib.sha256(runtime_fingerprint().encode())
    for name in ("repair_first.py", "agent_v3_eval.py"):
        h.update((ROOT / name).read_bytes())
    return h.hexdigest()


def run(args):
    groups = cohorts()
    if args.scope == "dev":
        ids = set(json.loads((ROOT / "evidence/agent_v3_development_ids.json").read_text(encoding="utf-8"))["ids"])
        groups = {c: [t for t in ts if t["id"] in ids] for c, ts in groups.items()}
    original = json.loads((SOURCE_RUN / "manifest.json").read_text(encoding="utf-8"))
    if runtime_fingerprint() != original["runtime_fingerprint"]:
        raise ValueError("Original implementation or grader changed")
    enable_functions()
    SESSIONS.update(METHODS)
    expected_fingerprint = fingerprint()
    config = {"scope": args.scope, "methods": args.methods, "model": "gpt-6.1-sol",
        "reasoning_effort": "medium", "max_turns": args.max_turns, "max_seconds": args.max_seconds,
        "max_tokens": args.max_tokens, "workers": args.workers, "runtime_fingerprint": expected_fingerprint,
        "source_runtime_fingerprint": original["runtime_fingerprint"],
        "task_ids": [t["id"] for ts in groups.values() for t in ts],
        "input_fingerprints": {c: task_fingerprint(ROOT / f"official_{'seed' if c == 'seed' else 'synthetic'}_tasks.jsonl", ts) for c, ts in groups.items()},
        "grading": original["grading"], "source_run": "official-gpt61sol"}
    start = time.monotonic()
    with calculation_engine("libreoffice", args.soffice) as base:
        engine = OfficialArrayEngine(base)
        config["engine_version"] = engine.version
        if engine.version != original["engine_version"]:
            raise ValueError("Use the same calculation engine as the original run")
        manifest = args.out / "manifest.json"
        if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != config:
            raise ValueError("Configuration changed; use a fresh output directory")
        write_json(manifest, config)
        for name in ("repair_first.py", "agent_v3_eval.py"):
            snapshot = args.out / "implementation" / name
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, snapshot)
        if args.warm_start:
            previous = json.loads((args.warm_start / "manifest.json").read_text(encoding="utf-8"))
            if not json.loads((args.warm_start / "completion.json").read_text(encoding="utf-8"))["complete"]:
                raise ValueError("Warm-start run is incomplete")
            for key in ("runtime_fingerprint", "source_runtime_fingerprint", "model", "max_turns", "max_seconds", "max_tokens", "workers", "methods", "engine_version"):
                if previous[key] != config[key]:
                    raise ValueError(f"Warm-start configuration differs: {key}")
            if not set(previous["task_ids"]) <= set(config["task_ids"]):
                raise ValueError("Warm-start tasks are outside this evaluation")
            copied = []
            for method in args.methods:
                for task_id in previous["task_ids"]:
                    relative = Path("records") / method / "main" / f"{task_id}.json"
                    source = args.warm_start / relative
                    target = args.out / relative
                    if target.exists():
                        continue
                    row = json.loads(source.read_text(encoding="utf-8"))
                    if row.get("workbook"):
                        book = args.out / row["workbook"]
                        book.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(args.warm_start / row["workbook"], book)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
                    copied.append({"id": task_id, "method": method, "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
            if copied:
                write_json(args.out / "warm_start.json", {"source": str(args.warm_start), "records": copied,
                    "source_elapsed_s": json.loads((args.warm_start / "completion.json").read_text(encoding="utf-8"))["elapsed_s"]})
        with ChatAPI("https://api.openai.com/v1", config["model"], project_key(), 0.2, args.max_tokens) as api:
            for cohort, tasks in groups.items():
                for method in args.methods:
                    missing = [t for t in tasks if not (args.out / "records" / method / "main" / f"{t['id']}.json").exists()]
                    done = len(tasks) - len(missing)
                    with ThreadPoolExecutor(max_workers=args.workers) as pool:
                        pending = {pool.submit(execute_official, t, method, api, engine, args): t for t in missing}
                        for future in as_completed(pending):
                            row = future.result()
                            write_json(args.out / "records" / method / "main" / f"{row['id']}.json", row)
                            done += 1
                            if done % 10 == 0 or done == len(tasks):
                                print(f"{cohort}/{method}: {done}/{len(tasks)} saved", flush=True)
                    rows = read_runs(args.out, [t["id"] for t in tasks], method, "main")
                    print(cohort, method, summary(rows), flush=True)
        if fingerprint() != expected_fingerprint:
            raise ValueError("Implementation changed during evaluation")
        write_json(args.out / "completion.json", {"complete": True,
            "records": len(config["task_ids"]) * len(args.methods), "elapsed_s": round(time.monotonic()-start, 3)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("dev", "full"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--soffice", required=True)
    parser.add_argument("--warm-start", type=Path, help="Reuse complete task records under an identical implementation and configuration")
    parser.add_argument("--methods", nargs="+", choices=tuple(METHODS), default=list(METHODS))
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--max-turns", type=int, default=10)
    parser.add_argument("--max-seconds", type=float, default=120)
    parser.add_argument("--max-tokens", type=int, default=1400)
    run(parser.parse_args())
