"""Run the same SheetMedic validation pair with the original GPT-4.1 mini snapshot."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import time

from eval import SESSIONS, write_json
from evidence_eval import IMPLEMENTATION, NEW, evaluation_tasks
from intent_dev_eval import file_hash
from intent_dev_split import ROOT, SPLIT
from official_data import enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official
from repair import ChatAPI, project_key
from report import read_runs, summary
from workbooks import calculation_engine


MODEL = "gpt-4.1-mini-2025-04-14"
METHODS = ("evidence_baseline", "evidence_react")
CONTROL_RUN = ROOT / "runs/evidence-validation-01"


def configuration():
    _, original, tasks, _ = evaluation_tasks("validation")
    control = json.loads((CONTROL_RUN / "manifest.json").read_text(encoding="utf-8"))
    done = json.loads((CONTROL_RUN / "completion.json").read_text(encoding="utf-8"))
    ids = [task["id"] for task in tasks]
    implementation = {name: file_hash(ROOT / name) for name in IMPLEMENTATION}
    if (control["scope"] != "validation" or control["model"] != "gpt-6.1-sol"
        or not done["complete"] or control["task_ids"] != ids
        or control["split_sha256"] != file_hash(SPLIT)
        or control["implementation"] != implementation
        or control["source_runtime_fingerprint"] != original["runtime_fingerprint"]
        or control["grading"] != original["grading"] or control["engine_version"] != original["engine_version"]):
        raise ValueError("The task list, grading, engine and repair code must match the completed comparison run")
    return tasks, {
        "scope": "validation", "model": MODEL, "api": "chat/completions", "temperature": 0.2,
        "task_ids": ids, "methods": list(METHODS), "split_sha256": file_hash(SPLIT),
        "grader_runtime": original["runtime_fingerprint"], "grading": original["grading"],
        "engine_version": original["engine_version"], "implementation": implementation,
        "runner_sha256": file_hash(Path(__file__)),
        "comparison_manifest_sha256": file_hash(CONTROL_RUN / "manifest.json"),
        **{k: control[k] for k in ("workers", "max_turns", "max_seconds", "max_tokens")},
    }


def run(args):
    tasks, cfg = configuration()
    manifest = args.out / "manifest.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != cfg:
        raise ValueError("Resume requires the same model, tasks, policies and evaluation code")
    for key in ("max_turns", "max_seconds", "max_tokens"):
        setattr(args, key, cfg[key])
    enable_functions()
    SESSIONS.update({m: NEW[m] for m in METHODS})
    started = time.monotonic()
    with calculation_engine("libreoffice", args.soffice) as base:
        engine = OfficialArrayEngine(base)
        if engine.version != cfg["engine_version"]:
            raise ValueError("Use the original LibreOffice evaluation engine")
        write_json(manifest, cfg)
        with ChatAPI("https://api.openai.com/v1", MODEL, project_key(), cfg["temperature"], cfg["max_tokens"]) as api:
            for method in METHODS:
                directory = args.out / "records" / method / "main"
                pending = [task for task in tasks if not (directory / f"{task['id']}.json").is_file()]
                done = len(tasks) - len(pending)
                with ThreadPoolExecutor(max_workers=cfg["workers"]) as pool:
                    futures = [pool.submit(execute_official, task, method, api, engine, args) for task in pending]
                    for future in as_completed(futures):
                        row = future.result()
                        write_json(directory / f"{row['id']}.json", row)
                        done += 1
                        if done % 12 == 0:
                            print(f"{method}: {done}/{len(tasks)} saved", flush=True)
                print(method, summary(read_runs(args.out, cfg["task_ids"], method, "main")), flush=True)
    write_json(args.out / "completion.json", {"complete": True,
        "records": len(tasks) * len(METHODS), "elapsed_s": round(time.monotonic() - started, 3)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--soffice", required=True)
    run(parser.parse_args())
