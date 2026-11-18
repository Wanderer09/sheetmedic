"""Run the same tasks through two repair methods and score the resulting workbooks."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

from openpyxl import load_workbook

from plan_repair import PlannedRepairSession
from repair import DEFAULT_MODEL, ChatAPI, Decision, ModelError, RepairSession, Request, project_key, run_repair
from scoped_repair import ScopedRepairSession
from sheetagent_adapter import SheetAgentSession, upstream_prompts
from verified_repair import VerifiedPlannedSession, VerifiedRepairSession
from workbooks import calculation_engine, same_value, set_literal, snapshot, temporary_workdir


AGENT_MAIN = ("agent", "main")
BASELINE_MAIN = ("baseline", "main")
REPEATS = [("agent", f"repeat{i}") for i in range(1, 4)]
FINAL_METHODS = ("baseline", "scoped", "planned", "sheetagent")
SESSIONS = {"scoped": ScopedRepairSession, "planned": PlannedRepairSession, "sheetagent": SheetAgentSession,
            "react_v2": VerifiedRepairSession, "plan_v2": VerifiedPlannedSession}


def load_tasks(path):
    tasks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ids = [task["id"] for task in tasks]
    if not tasks or len(set(ids)) != len(ids) or any(not re.fullmatch("[a-zA-Z0-9_-]+", i) for i in ids):
        raise ValueError("Each task needs a unique, path-safe id.")
    for task in tasks:
        workbook = path.parent / task["workbook"]
        if not workbook.is_file():
            raise ValueError(f"Workbook for {task['id']} is missing: {workbook}")
        if task["type"] == "exact":
            if "expected" not in task or not task.get("checks"):
                raise ValueError(f"{task['id']} needs a known answer and hidden checks.")
        elif task["type"] != "unanswerable" or not task.get("rubric") or not task.get("evidence_patterns"):
            raise ValueError(f"Invalid task type or missing rubric for {task['id']}.")
    return tasks


def grade(task, decision, source, output, visible, engine, scratch):
    if decision.status in ("invalid", "error", "unable"):
        return False, decision.reason, []
    if task["type"] == "exact" and decision.status != "repair":
        return False, f"Expected a usable formula. Model said: {decision.reason}", []
    if task["type"] == "unanswerable" and decision.status != "needs_info":
        return False, "The workbook cannot answer this request as given.", []
    original = load_workbook(source)
    repaired = load_workbook(output)
    before, after = snapshot(original), snapshot(repaired)
    original.close()
    target = (task["sheet"], task["cell"])
    changes = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    if task["type"] == "unanswerable":
        missing = [rule for rule in task["evidence_patterns"] if not re.search(rule, decision.reason, re.I)]
        if changes:
            return False, "The workbook changed even though information was missing.", []
        if missing:
            return False, "The clarification missed a required rubric criterion.", []
        return True, "Identified the missing information and preserved the workbook.", []
    if changes - {target}:
        return False, f"Unexpected changes outside the target: {sorted(changes - {target})}", []
    if repaired[task["sheet"]][task["cell"]].data_type != "f":
        return False, "The target does not contain an Excel formula.", []
    checks = [{"input": "visible", "expected": task["expected"], **visible}]
    for index, check in enumerate(task["checks"], start=1):
        hidden = load_workbook(output)
        for address, value in check["edits"].items():
            name, sep, cell = address.rpartition("!")
            set_literal(hidden[name if sep else task["sheet"]], cell if sep else address, value)
        path = scratch / f"hidden_{index}.xlsx"
        hidden.save(path)
        hidden.close()
        result, = engine.calculate(path, [target])
        checks.append({"input": f"hidden_{index}", "expected": check["expected"],
                       "edits": check["edits"], **result.as_dict()})
    repaired.close()
    for check in checks:
        if check["error"] or not same_value(check["value"], check["expected"]):
            observed = check["error"] or repr(check["value"])
            return False, f"{check['input']} returned {observed}, expected {check['expected']!r}.", checks
    return True, "Output matched the expected result on all inputs.", checks


def execute(task, task_dir, method, phase, api, engine, limits, run_dir):
    events = []
    start = time.monotonic()
    request = Request(task["question"], task_dir / task["workbook"], task["sheet"], task["cell"],
                      task["runtime_error"])
    with temporary_workdir("eval") as scratch:
        directory = Path(scratch)
        output = run_dir / "workbooks" / method / phase / f"{task['id']}.xlsx"
        visible = None
        if method in SESSIONS:
            options = {"read_sheets": task.get("read_sheets", ())} if method != "sheetagent" else {}
            session = SESSIONS[method](request, engine, directory, **options)
            try:
                output.parent.mkdir(parents=True, exist_ok=True)
                decision, visible, events = session.resolve(
                    api, output, max_turns=limits.max_turns, max_seconds=limits.max_seconds
                )
            finally:
                session.book.close()
        else:
            session = RepairSession(request, engine, directory)
            try:
                decision = run_repair(session, method, api, limits.max_turns, limits.max_seconds, events)
                if decision.status in ("repair", "needs_info"):
                    try:
                        output.parent.mkdir(parents=True, exist_ok=True)
                        visible = session.materialize(decision, output)
                        events.append({"kind": "apply", "result": visible})
                    except Exception as exc:
                        decision = Decision("invalid", reason=f"Workbook engine rejected the repair: {exc}")
                        events.append({"kind": "apply", "error": decision.reason})
            finally:
                session.book.close()
        latency = time.monotonic() - start
        scoring_start = time.monotonic()
        passed, reason, checks = grade(task, decision, request.workbook, output, visible, engine, directory)
        grading_latency = time.monotonic() - scoring_start
    turns = [event for event in events if event["kind"] == "model"]
    usage = [turn.get("usage") or {} for turn in turns]
    has_usage = bool(usage) and all("prompt_tokens" in u and "completion_tokens" in u for u in usage)
    return {
        "id": task["id"], "type": task["type"], "category": task["category"],
        "method": method, "phase": phase, "passed": passed, "grade_reason": reason, "checks": checks,
        "decision": asdict(decision), "turns": len(turns),
        "tool_calls": sum(event["kind"] == "tool" for event in events),
        "transport_errors": sum(event["kind"] == "transport_error" for event in events),
        "latency_s": round(latency, 5), "grader_latency_s": round(grading_latency, 5),
        "input_tokens": sum(u["prompt_tokens"] for u in usage) if has_usage else None,
        "output_tokens": sum(u["completion_tokens"] for u in usage) if has_usage else None,
        "workbook": output.relative_to(run_dir).as_posix() if output.exists() else None, "trace": events,
    }


def write_json(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(contents, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)


def task_fingerprint(path, tasks):
    digest = hashlib.sha256(path.read_bytes())
    for task in tasks:
        digest.update((path.parent / task["workbook"]).read_bytes())
    return digest.hexdigest()


def implementation_fingerprint():
    digest = hashlib.sha256()
    for filename in ("eval.py", "repair.py", "workbooks.py", "scoped_repair.py", "verified_repair.py",
                     "plan_repair.py", "sheetagent_adapter.py", "libreoffice_bridge.py"):
        digest.update(Path(__file__).with_name(filename).read_bytes())
    return digest.hexdigest()


@contextmanager
def engine_for_batch(args):
    if args.engine == "libreoffice":
        # Each conversion creates an independent profile. No COM thread is needed.
        with calculation_engine(args.engine, args.soffice) as engine:
            yield engine
        return
    # Excel COM objects stay on the single thread that opened Excel.
    with ThreadPoolExecutor(max_workers=1) as worker:
        context = calculation_engine(args.engine, args.soffice)
        engine = worker.submit(context.__enter__).result()

        class SharedEngine:
            version = engine.version

            def calculate(self, *args, **kwargs):
                return worker.submit(engine.calculate, *args, **kwargs).result()

        try:
            yield SharedEngine()
        finally:
            worker.submit(context.__exit__, None, None, None).result()


def save_result(result, record, index, total):
    if result["decision"]["status"] == "error":
        error_log = record.parents[3] / "errors" / result["method"] / result["phase"]
        write_json(error_log / f"{result['id']}-{time.time_ns()}.json", result)
        raise ModelError(f"Batch interrupted at {result['id']}: {result['decision']['reason']}")
    write_json(record, result)
    status = "PASS" if result["passed"] else "FAIL"
    print(f"{result['method']}/{result['phase']} {index}/{total} {result['id']} {status} "
          f"{result['turns']} turns, {result['latency_s']:.2f}s", flush=True)


def run(args, tasks, api, engine):
    target = urlsplit(args.base_url)
    config = {
        "tasks": args.tasks.name, "task_fingerprint": task_fingerprint(args.tasks, tasks),
        "task_ids": [task["id"] for task in tasks],
        "engine": args.engine, "engine_version": engine.version, "model": args.model,
        "api_host": target.hostname, "api_endpoint": api.endpoint,
        "reasoning_effort": api.reasoning_effort, "temperature": api.temperature, "max_turns": args.max_turns,
        "max_seconds": args.max_seconds, "max_tokens": args.max_tokens,
        "implementation": implementation_fingerprint(), "workers": args.workers,
        "agent_method": args.agent_method,
    }
    if args.phase == "final":
        config["comparison_methods"] = list(FINAL_METHODS)
    manifest = args.out / "manifest.json"
    if manifest.exists():
        if json.loads(manifest.read_text(encoding="utf-8")) != config:
            raise ValueError("This output folder contains a different configuration. Use a new folder.")
    else:
        write_json(manifest, config)
    main = (args.agent_method, "main")
    repeats = [(args.agent_method, phase) for _, phase in REPEATS]
    phases = {"all": [BASELINE_MAIN, main, *repeats], "main": [BASELINE_MAIN, main],
              "repeats": repeats, "final": [(method, "main") for method in FINAL_METHODS]}[args.phase]
    selected = [task for task in tasks if not args.task_id or task["id"] in args.task_id]
    if not selected or (args.task_id and set(args.task_id) != {task["id"] for task in selected}):
        raise ValueError("One or more selected task IDs are not in the dataset.")
    for method, phase in phases:
        pending = []
        for index, task in enumerate(selected, start=1):
            path = args.out / "records" / method / phase / f"{task['id']}.json"
            if not path.is_file():
                pending.append((index, task, path))
        if not pending:
            continue
        pool = ThreadPoolExecutor(max_workers=args.workers)
        try:
            futures = {
                pool.submit(execute, task, args.tasks.parent, method, phase, api, engine, args, args.out):
                (path, index)
                for index, task, path in pending
            }
            for future in as_completed(futures):
                path, index = futures[future]
                save_result(future.result(), path, index, len(selected))
        finally:
            pool.shutdown(wait=True, cancel_futures=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", default=Path("tasks.jsonl"), type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--phase", choices=("all", "main", "repeats", "final"), default="all")
    parser.add_argument("--agent-method", choices=("agent", *SESSIONS), default="agent")
    parser.add_argument("--task-id", action="append")
    parser.add_argument("--model", default=os.getenv("SHEETMEDIC_MODEL", DEFAULT_MODEL))
    parser.add_argument("--base-url", default=os.getenv("SHEETMEDIC_BASE_URL", "https://api.openai.com/v1"))
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--max-turns", type=int, default=6)
    parser.add_argument("--max-seconds", type=float, default=60)
    parser.add_argument("--max-tokens", type=int, default=600)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--engine", choices=("excel", "libreoffice"), default="excel")
    parser.add_argument("--soffice", default="soffice")
    args = parser.parse_args()
    if args.max_turns < 2 or args.max_seconds <= 0 or args.max_tokens <= 0 or args.workers < 1:
        parser.error("Invalid model turn, time or output-token limit.")
    try:
        tasks = load_tasks(args.tasks)
        if args.phase == "final" or args.agent_method == "sheetagent":
            upstream_prompts()
        if args.tasks.name == "tasks.jsonl":
            counts = Counter(task["category"] for task in tasks)
            if len(tasks) != 50 or counts["edge"] < 3 or counts["unanswerable"] < 2:
                raise ValueError("Week 6 needs 50 tasks, at least 3 edges and at least 2 unanswerable tasks.")
        key = project_key()
        with ChatAPI(args.base_url, args.model, key, args.temperature, args.max_tokens) as api:
            with engine_for_batch(args) as engine:
                run(args, tasks, api, engine)
    except (ModelError, OSError, ValueError) as exc:
        print(f"Evaluation stopped: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
