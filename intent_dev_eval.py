"""Run repair-intent variants on the fixed 36-task development set."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import time

from agent_failure_audit import ROOT, SOURCE_RUN
from eval import SESSIONS, task_fingerprint, write_json
from intent_dev_split import SPLIT, indexed_tasks
from intent_repair import IntentBaselineSession, IntentPlannedSession, IntentReActSession
from official_data import enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official, runtime_fingerprint
from repair import ChatAPI, project_key
from report import read_runs, summary
from workbooks import calculation_engine


METHODS = {"intent_baseline": IntentBaselineSession, "intent_react": IntentReActSession,
    "intent_plan": IntentPlannedSession}


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_dev():
    split = json.loads(SPLIT.read_text(encoding="utf-8"))
    original = json.loads((SOURCE_RUN / "manifest.json").read_text(encoding="utf-8"))
    if runtime_fingerprint() != split["frozen_grader_runtime"] or runtime_fingerprint() != original["runtime_fingerprint"]:
        raise ValueError("Original runtime or grader changed")
    tasks = {}
    for cohort in ("seed", "synthetic"):
        path, rows = indexed_tasks(cohort)
        if task_fingerprint(path, rows) != split["task_input_fingerprints"][cohort]:
            raise ValueError("Frozen task inputs changed")
        tasks.update((row["id"], row) for row in rows)
    if len(set(split["development"])) != 36 or set(split["development"]) & set(split["validation"]):
        raise ValueError("Invalid development split")
    return split, original, [tasks[i] for i in split["development"]]


def run(args):
    split, original, tasks = load_dev()
    args.max_turns, args.max_seconds, args.max_tokens = (original[k] for k in
        ("max_turns", "max_seconds", "max_tokens"))
    enable_functions()
    SESSIONS.update(METHODS)
    config = {
        "scope": "development", "model": split["model"], "task_ids": split["development"],
        "methods": list(METHODS), "split_sha256": file_hash(SPLIT),
        "source_runtime_fingerprint": original["runtime_fingerprint"],
        "grading": original["grading"], "engine_version": original["engine_version"],
        **{k: getattr(args, k) for k in ("workers", "max_turns", "max_seconds", "max_tokens")},
        "implementation": {name: file_hash(ROOT / name) for name in
            ("intent_repair.py", "intent_dev_eval.py", "repair_first.py")},
    }
    manifest = args.out / "manifest.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != config:
        raise ValueError("Resume requires the same inputs and implementation")
    started = time.monotonic()
    with calculation_engine("libreoffice", args.soffice) as base:
        engine = OfficialArrayEngine(base)
        if engine.version != config["engine_version"]:
            raise ValueError("Use the original LibreOffice evaluation engine")
        write_json(manifest, config)
        with ChatAPI("https://api.openai.com/v1", config["model"], project_key(), 0.2, args.max_tokens) as api:
            for method in METHODS:
                directory = args.out / "records" / method / "main"
                pending = [task for task in tasks if not (directory / f"{task['id']}.json").exists()]
                done = len(tasks) - len(pending)
                with ThreadPoolExecutor(max_workers=args.workers) as pool:
                    futures = [pool.submit(execute_official, task, method, api, engine, args) for task in pending]
                    for future in as_completed(futures):
                        row = future.result()
                        write_json(directory / f"{row['id']}.json", row)
                        done += 1
                        if done % 6 == 0:
                            print(f"{method}: {done}/{len(tasks)} saved", flush=True)
                print(method, summary(read_runs(args.out, config["task_ids"], method, "main")), flush=True)
    write_json(args.out / "completion.json", {
        "complete": True, "records": len(tasks) * len(METHODS), "elapsed_s": round(time.monotonic() - started, 3),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--soffice", required=True)
    parser.add_argument("--workers", type=int, default=6)
    run(parser.parse_args())
