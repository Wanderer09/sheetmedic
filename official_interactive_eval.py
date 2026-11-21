"""Run the three final SheetMedic arms on the fixed FoRepBench cohorts."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial
import json
from pathlib import Path
import time

from clarification_eval import ScriptedReActSession
from clarification_replan_eval import ScriptedReplanSession
from eval import SESSIONS, task_fingerprint, write_json
from evidence_repair import EvidenceBaselineSession
from intent_dev_eval import file_hash
from official_data import ROOT, SOURCE, SOURCES, enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official, read_inputs, runtime_fingerprint
from official_synthetic200 import SELECTION
from repair import ChatAPI, project_key
from report import read_runs, summary
from workbooks import FUNCTIONS, calculation_engine


ANNOTATIONS = ROOT / "evidence/official_interactive_annotations.jsonl"
MODEL = "gpt-6.1-sol"
METHODS = ("evidence_baseline", "interactive_react", "interactive_replan")
ROUNDS = (1, 2, 3)
INITIAL_RUNNER_SHA256 = "1f3fa4d67f0c9b0c92ea45d88a6d92efd033dc17a64aabc88d7744a5dd4b757a"


def load_protocol():
    audit, by_cohort = read_inputs()
    meta = json.loads((ROOT / "evidence/official_compatibility_summary.json").read_text(encoding="utf-8"))
    source_hashes = {row["file"]: row["sha256"] for row in meta["source"]["files"]}
    source_rows = {}
    for cohort, (filename, size) in SOURCES.items():
        path = SOURCE / filename
        rows = json.loads(path.read_text(encoding="utf-8"))
        if len(rows) != size or file_hash(path) != source_hashes[filename]:
            raise ValueError(f"Official source changed for {cohort}")
        source_rows[cohort] = rows
    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    ids = [row["id"] for row in selection["selected"]]
    if len(set(ids)) != 200 or len(ids) != 200 or selection["source_sha256"] != source_hashes["FoRepBenchmarks.json"]:
        raise ValueError("The frozen 200-row selection is required")
    lookup = {task["id"]: task for task in by_cohort["synthetic"]}
    tasks = by_cohort["seed"] + [lookup[task_id] for task_id in ids]
    exclusions = [{key: row[key] for key in ("id", "cohort", "source_index", "reasons")}
        for row in audit if row["cohort"] == "seed" and not row["runnable"]]
    frozen = json.loads((ROOT / "runs/official-gpt61sol/manifest.json").read_text(encoding="utf-8"))
    fingerprints = {cohort: task_fingerprint(ROOT / f"official_{cohort}_tasks.jsonl", group)
        for cohort, group in by_cohort.items()}
    if fingerprints != frozen["task_fingerprints"] or runtime_fingerprint() != frozen["runtime_fingerprint"]:
        raise ValueError("The official task, workbook or grading fingerprints changed")
    for task in tasks:
        if task["question"] != source_rows[task["cohort"]][task["source_index"]]["utterance"]:
            raise ValueError(f"Original utterance changed for {task['id']}")
    rows = [json.loads(line) for line in ANNOTATIONS.read_text(encoding="utf-8").splitlines()]
    if sorted(row["id"] for row in rows) != sorted(task["id"] for task in tasks):
        raise ValueError("Every evaluated official task must have exactly one frozen annotation")
    return tasks, {row["id"]: row for row in rows}, exclusions, meta, frozen


def workbook_scripts(tasks, annotations):
    scripts = {}
    for task in tasks:
        row = annotations[task["id"]]
        if row["type"] not in ("clear", "clarify") or not row["focus"].strip():
            raise ValueError(f"Invalid annotation for {task['id']}")
        if "reply" in row:
            import re
            if row["type"] != "clarify" or not row["reply"].strip() or not re.compile(row["accept_question"]).pattern:
                raise ValueError(f"Invalid reply for {task['id']}")
        # A task with material ambiguity can lack a supported official reply.
        # In that case, the simulator has the same no-information behavior as on clear tasks.
        scripts[(ROOT / task["workbook"]).as_posix()] = row if "reply" in row else {"type": "clear"}
    return scripts


def record_directory(out, number):
    return out / f"run-{number}"


def archive_transport_failures(out, active_workers):
    recovery = out / "recovery"
    recovery.mkdir(exist_ok=True)
    batch = recovery / f"resume-{len(list(recovery.glob('resume-*'))) + 1}"
    batch.mkdir()
    archived = []
    for path in sorted(out.glob("run-*/records/*/main/*.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row["decision"]["status"] != "error":
            continue
        # Only replay transport failures at the terminal model call. Earlier
        # recovered requests and failures of the spreadsheet logic still count.
        tail = []
        for event in reversed(row["trace"]):
            if event["kind"] == "model":
                break
            tail.append(event)
        if not any(event["kind"] == "transport_error" for event in tail):
            continue
        relative = path.relative_to(out)
        destination = batch / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        path.replace(destination)
        archived.append(relative.as_posix())
    write_json(batch / "recovery.json", {"workers": active_workers,
        "runner_sha256": file_hash(Path(__file__)), "archived_records": archived})
    print(f"Resuming with {active_workers} workers. Archived {len(archived)} terminal transport failures.", flush=True)


def run(args):
    tasks, annotations, exclusions, meta, frozen = load_protocol()
    scripts = workbook_scripts(tasks, annotations)
    for key in ("max_turns", "max_seconds", "max_tokens"):
        setattr(args, key, frozen[key])
    enable_functions()
    if sorted(FUNCTIONS) != frozen["public_supported_functions"]:
        raise ValueError("Public function contract changed")
    SESSIONS.update(evidence_baseline=EvidenceBaselineSession,
        interactive_react=partial(ScriptedReActSession, scripts=scripts),
        interactive_replan=partial(ScriptedReplanSession, scripts=scripts))
    code = ("official_interactive_eval.py", "clarification_eval.py", "clarification_replan_eval.py",
        "evidence_repair.py", "intent_repair.py", "repair_first.py")
    config = {
        "model": MODEL, "endpoint": "responses", "reasoning_effort": "medium", "methods": list(METHODS),
        "repetitions": list(ROUNDS), "task_ids": [task["id"] for task in tasks], "excluded": exclusions,
        "annotations_sha256": file_hash(ANNOTATIONS), "selection_sha256": file_hash(SELECTION),
        "compatibility_sha256": file_hash(ROOT / "evidence/official_compatibility.jsonl"),
        "implementation": {name: file_hash(ROOT / name) for name in code},
        "engine_version": meta["engine"], "grading": frozen["grading"],
        "official_source": meta["source"], "runtime_fingerprint": frozen["runtime_fingerprint"],
        **{key: getattr(args, key) for key in ("max_turns", "max_seconds", "max_tokens", "workers")},
    }
    manifest = args.out / "manifest.json"
    active_workers = args.resume_workers or args.workers
    if manifest.is_file():
        saved = json.loads(manifest.read_text(encoding="utf-8"))
        initial_config = {**config, "implementation": {**config["implementation"],
            Path(__file__).name: INITIAL_RUNNER_SHA256}}
        if saved != config and saved != initial_config:
            raise ValueError("Resume requires the same frozen inputs, code and model configuration")
        if args.resume_workers:
            archive_transport_failures(args.out, active_workers)
    elif args.resume_workers:
        raise ValueError("Cannot recover before the experiment has started")

    started = time.monotonic()
    with calculation_engine("libreoffice", args.soffice) as base:
        engine = OfficialArrayEngine(base)
        if engine.version != config["engine_version"]:
            raise ValueError("The original official LibreOffice engine is required")
        if not manifest.is_file():
            write_json(manifest, config)
        with ChatAPI("https://api.openai.com/v1", MODEL, project_key(), 0.2, args.max_tokens) as api:
            for number in ROUNDS:
                out = record_directory(args.out, number)
                limits = argparse.Namespace(**{**vars(args), "out": out})
                for cohort in SOURCES:
                    group = [task for task in tasks if task["cohort"] == cohort]
                    jobs = [(task, method, out / "records" / method / "main" / f"{task['id']}.json")
                        for task in group for method in METHODS]
                    pending = [(task, method, path) for task, method, path in jobs if not path.is_file()]
                    completed = len(jobs) - len(pending)
                    print(f"run {number}/{len(ROUNDS)} {cohort}: {completed}/{len(jobs)} saved", flush=True)
                    with ThreadPoolExecutor(max_workers=active_workers) as pool:
                        futures = {pool.submit(execute_official, task, method, api, engine, limits): path
                            for task, method, path in pending}
                        for future in as_completed(futures):
                            row = future.result()
                            reason = row["decision"]["reason"] or ""
                            if any(f"Model API returned HTTP {status}" in reason for status in (401, 402, 403, 404)):
                                for queued in futures:
                                    queued.cancel()
                                raise RuntimeError(f"Model API blocked the experiment ({reason})")
                            write_json(futures[future], row)
                            if row["decision"]["status"] == "error" and "after retries (HTTP 429)" in reason:
                                for queued in futures:
                                    queued.cancel()
                                raise RuntimeError("API rate-limit retries exhausted. Resume after recovery.")
                            completed += 1
                            if completed % 30 == 0 or completed == len(jobs):
                                print(f"run {number}/{len(ROUNDS)} {cohort}: {completed}/{len(jobs)} saved", flush=True)
                    for method in METHODS:
                        rows = read_runs(out, [task["id"] for task in group], method, "main")
                        print(f"run {number}/{len(ROUNDS)} {cohort} {method}: {summary(rows)[0]}", flush=True)
    if runtime_fingerprint() != config["runtime_fingerprint"] or file_hash(ANNOTATIONS) != config["annotations_sha256"]:
        raise RuntimeError("A frozen input changed during evaluation")
    write_json(args.out / "completion.json", {"complete": True,
        "evaluated": len(tasks) * len(METHODS) * len(ROUNDS), "skipped_official_tasks": len(exclusions),
        "elapsed_s": round(time.time() - manifest.stat().st_mtime, 3),
        "last_session_elapsed_s": round(time.monotonic() - started, 3)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--soffice", required=True)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--resume-workers", type=int, help="Resume after archiving terminal transport errors")
    args = parser.parse_args()
    if args.workers < 1 or (args.resume_workers is not None and args.resume_workers < 1):
        parser.error("worker counts must be positive")
    run(args)
