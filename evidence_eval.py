"""Evaluate evidence-driven repairs on a locked official development or validation set."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import time

from eval import SESSIONS, write_json
from evidence_repair import EvidenceBaselineSession, EvidencePlannedSession, EvidenceReActSession
from intent_dev_eval import file_hash, load_dev
from intent_dev_split import ROOT, SPLIT, indexed_tasks
from intent_repair import IntentPlannedSession, IntentReActSession
from official_data import enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official
from repair import ChatAPI, project_key
from report import read_runs, summary
from workbooks import calculation_engine


NEW = {"evidence_baseline": EvidenceBaselineSession, "evidence_react": EvidenceReActSession,
    "evidence_plan": EvidencePlannedSession}
PREVIOUS = {"intent_react": IntentReActSession, "intent_plan": IntentPlannedSession}
IMPLEMENTATION = ("evidence_repair.py", "evidence_eval.py", "intent_repair.py", "repair_first.py")


def evaluation_tasks(scope):
    split, original, dev = load_dev()
    if scope == "development":
        return split, original, dev, NEW
    rows = {task["id"]: task for task in indexed_tasks("synthetic")[1]}
    ids = split["validation"]
    if len(ids) != 96 or len(ids) != len(set(ids)):
        raise ValueError("Expected the 96 fixed validation tasks")
    return split, original, [rows[task_id] for task_id in ids], PREVIOUS | NEW


def run(args):
    split, original, tasks, methods = evaluation_tasks(args.scope)
    for key in ("max_turns", "max_seconds", "max_tokens"):
        setattr(args, key, original[key])
    enable_functions()
    SESSIONS.update(methods)
    config = {"scope": args.scope, "model": split["model"], "task_ids": [t["id"] for t in tasks],
        "methods": list(methods), "split_sha256": file_hash(SPLIT),
        "source_runtime_fingerprint": original["runtime_fingerprint"],
        "grading": original["grading"], "engine_version": original["engine_version"],
        **{k: getattr(args, k) for k in ("workers", "max_turns", "max_seconds", "max_tokens")},
        "implementation": {name: file_hash(ROOT / name) for name in IMPLEMENTATION}}
    manifest = args.out / "manifest.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != config:
        raise ValueError("Resume requires the same split and implementation")

    started = time.monotonic()
    with calculation_engine("libreoffice", args.soffice) as base:
        engine = OfficialArrayEngine(base)
        if engine.version != config["engine_version"]:
            raise ValueError("Use the original LibreOffice evaluation engine")
        write_json(manifest, config)
        with ChatAPI("https://api.openai.com/v1", config["model"], project_key(), 0.2, args.max_tokens) as api:
            for method in methods:
                directory = args.out / "records" / method / "main"
                remaining = [t for t in tasks if not (directory / f"{t['id']}.json").exists()]
                done = len(tasks) - len(remaining)
                with ThreadPoolExecutor(max_workers=args.workers) as pool:
                    futures = [pool.submit(execute_official, t, method, api, engine, args) for t in remaining]
                    for future in as_completed(futures):
                        row = future.result()
                        write_json(directory / f"{row['id']}.json", row)
                        done += 1
                        if done % 6 == 0:
                            print(f"{method}: {done}/{len(tasks)} saved", flush=True)
                print(method, summary(read_runs(args.out, config["task_ids"], method, "main")), flush=True)
    write_json(args.out / "completion.json", {"complete": True,
        "records": len(tasks) * len(methods), "elapsed_s": round(time.monotonic() - started, 3)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("development", "validation"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--soffice", required=True)
    parser.add_argument("--workers", type=int, default=6)
    run(parser.parse_args())
