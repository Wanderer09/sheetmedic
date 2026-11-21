"""Evaluate the remaining executable FoRepBench synthetic tasks using ChatGPT Codex."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Event
import time

from clarification_eval import ScriptedReActSession
from clarification_replan_eval import ScriptedReplanSession
from clarification_report import check_asks
from codex_benchmark_transport import BenchmarkCodexServer
from codex_repair_backend import CodexTrial, CodexUnavailable, EFFORT, ENDPOINT, MODEL
from codex_synthetic_annotations import ANN_PATH, PILOT_INDICES, freeze
from eval import SESSIONS, write_json
from evidence_repair import EvidenceBaselineSession
from intent_dev_eval import file_hash
from official_data import ROOT, enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official, read_inputs
from official_interactive_eval import METHODS, load_protocol, record_directory, workbook_scripts
from official_interactive_report import LABELS, bucket_rows, result_columns
from official_synthetic200 import SELECTION
from report import summary
from workbooks import FUNCTIONS, calculation_engine


PILOT_RUNNER_SHA256 = "96890772e38a7df26fac7abb73db7b67c555954eeb1b72acdf658e70d92c8b9b"
IDLE_SECONDS = 55
TRIALS_PER_CONNECTION = 4


class ReconnectingCodexServer(BenchmarkCodexServer):
    def request(self, method, params, deadline):
        try:
            return super().request(method, params, deadline)
        except CodexUnavailable as exc:
            if method != "account/read" or "routing discovery timed out" not in str(exc):
                raise
            return super().request(method, params, time.monotonic() + 25)


def same_implementation(saved, current):
    previous_runner = {**current, Path(__file__).name: PILOT_RUNNER_SHA256}
    return saved in (current, previous_runner)


def reconnectable(error):
    return any(text in error.casefold() for text in (
        "turn budget", "timed out", "temporar", "disconnect", "overload", "deadline", "502", "503", "504",
        "pipe closed", "server exited",
    ))


def remaining_protocol():
    _, _, _, meta, original = load_protocol()
    audit, cohorts = read_inputs()
    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    used = {row["id"] for row in selection["selected"]}
    tasks = [task for task in cohorts["synthetic"] if task["id"] not in used]
    rows = [row for row in audit if row["cohort"] == "synthetic" and row["id"] not in used]
    runnable = [row for row in rows if row["runnable"]]
    exclusions = [{k: row[k] for k in ("id", "source_index", "reasons")} for row in rows if not row["runnable"]]
    if len(tasks) != 383 or len(exclusions) != 35 or [t["id"] for t in tasks] != [r["id"] for r in runnable]:
        raise ValueError("The frozen remaining synthetic cohort differs")
    freeze(runnable)
    annotations = [json.loads(line) for line in ANN_PATH.read_text(encoding="utf-8").splitlines()]
    return tasks, {row["id"]: row for row in annotations}, exclusions, meta, original


def result_path(out, round_number, method, task):
    return record_directory(out, round_number) / "records" / method / "main" / f"{task['id']}.json"


def run_batch(jobs, args, engine):
    pending = Queue()
    for job in jobs:
        pending.put((job, 0))
    stop = Event()

    def worker(server):
        completed = 0
        try:
            while not stop.is_set():
                try:
                    job, retry = pending.get_nowait()
                except Empty:
                    break
                number, task, method, path = job
                trial = CodexTrial(server)
                limits = argparse.Namespace(**{**vars(args), "out": record_directory(args.out, number)})
                row = execute_official(task, method, trial, engine, limits)
                error = trial.infrastructure_error
                if error:
                    write_json(args.out / "interrupted" / f"run-{number}" / method / task["id"] /
                        f"attempt-{time.time_ns()}.json", row)
                    server.discard(trial.thread_id)
                    if retry < 2 and reconnectable(error):
                        pending.put((job, retry + 1))
                        continue
                    if not reconnectable(error):
                        stop.set()
                    return completed, error
                row["codex_thread_id"] = trial.thread_id
                write_json(path, row)
                completed += 1
                trial.close()
        except CodexUnavailable as error:
            if not reconnectable(str(error)):
                stop.set()
            return completed, str(error)
        return completed, None

    count = min(args.workers, len(jobs))
    slots = []
    startup_error = None
    with ExitStack() as stack:
        for start in range(0, count, TRIALS_PER_CONNECTION):
            try:
                server = stack.enter_context(ReconnectingCodexServer(args.codex, IDLE_SECONDS))
            except CodexUnavailable as error:
                startup_error = str(error)
                if not reconnectable(startup_error):
                    return 0, startup_error
            else:
                slots.extend([server] * min(TRIALS_PER_CONNECTION, count - start))
        if not slots:
            return 0, startup_error
        with ThreadPoolExecutor(max_workers=len(slots)) as pool:
            results = list(pool.map(worker, slots))
    completed = sum(n for n, _ in results)
    return completed, next((error for _, error in results if error), None) if completed < len(jobs) else None


def load_scored(out, tasks, annotations, rounds):
    scored = {method: {number: {} for number in rounds} for method in METHODS}
    threads, turns = set(), set()
    interaction = Counter()
    for number in rounds:
        for method in METHODS:
            for task in tasks:
                path = result_path(out, number, method, task)
                if not path.is_file():
                    continue
                row = json.loads(path.read_text(encoding="utf-8"))
                if (row["id"], row["method"], row["phase"]) != (task["id"], method, "main"):
                    raise ValueError(f"Record identity changed for {path.name}")
                thread = row["codex_thread_id"]
                requests = [e for e in row["trace"] if e["kind"] == "model"]
                if not thread or thread in threads or not requests:
                    raise ValueError(f"Missing or reused Codex thread for {path.name}")
                threads.add(thread)
                if method == METHODS[0] and (row["turns"] != 1 or row["tool_calls"] != 0):
                    raise ValueError(f"The baseline exceeded its one-turn budget on {path.name}")
                if method == METHODS[2] and requests[0].get("stage") != "plan":
                    raise ValueError(f"Replan skipped planning for {path.name}")
                for event in requests:
                    api = event.get("api") or {}
                    if (api.get("thread_id"), api.get("model"), api.get("endpoint")) != (thread, MODEL, ENDPOINT):
                        raise ValueError(f"Model context changed for {path.name}")
                    turn = api["response_id"]
                    if turn in turns:
                        raise ValueError(f"Reused Codex turn for {path.name}")
                    turns.add(turn)
                asks, replied = check_asks(row, annotations[task["id"]])
                interaction[method, "asked"] += bool(asks)
                interaction[method, "replied"] += replied
                scored[method][number][task["id"]] = {**row, "asked": bool(asks), "answered": replied}
    return scored, len(threads), len(turns), interaction


def report(args, tasks, annotations, rounds, error, elapsed_s):
    scored, count, turns, interaction = load_scored(args.out, tasks, annotations, rounds)
    total = len(tasks) * len(METHODS) * len(rounds)
    complete = count == total
    pairs = [task["id"] for task in tasks if all(task["id"] in scored[m][rounds[0]] for m in METHODS)]
    repeats = [task_id for task_id in pairs if len(rounds) == 3
               and all(task_id in scored[m][number] for m in METHODS for number in rounds)]
    lines = ["# SheetMedic Codex 合成集补充评测", "",
        f"**{'10 题试跑' if args.mode == 'pilot' else '剩余 383 题'}**。使用 Codex App Server 的 GPT‑6.1 Sol（medium）。"
        f"已记录 {count:,}/{total:,} 个独立临时会话、{turns:,} 个 Codex 模型轮次。",
        "每题每组每轮单独开线程，关闭记忆与环境工具。Codex 通过 JSON 请求 SheetMedic 工具，只有按需提问才可能得到预写回复。"
        "工作簿、参考输出和评分器沿用原 FoRepBench 运行口径。Codex 用量包含运行层输入。", "",
        "| 方法 | 各轮已记录数 | 已提问会话 | 获得回复会话 |", "| --- | ---: | ---: | ---: |"]
    for method in METHODS:
        coverage = " / ".join(str(len(scored[method][number])) for number in rounds)
        lines.append(f"| {LABELS[method]} | {coverage} | {interaction[method, 'asked']} | {interaction[method, 'replied']} |")
    if pairs:
        lines.extend(["", f"首轮三组均有记录的 {len(pairs)} 题。", "",
            "| 方法 | 准确率 | 平均轮数 | 平均秒数 | p95 秒 | 平均 tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: |"])
        for method in METHODS:
            values = summary([scored[method][rounds[0]][task_id] for task_id in pairs])
            lines.append("| " + " | ".join([LABELS[method], *values]) + " |")
    if repeats:
        lines.extend(["", f"三组均完成三轮的 {len(repeats)} 题。", "",
            "| 方法 | 首轮准确率 | pass@3 | pass^3 | 翻转题 | 平均轮数 | 平均秒数 | p95 秒 | 平均 tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
        for method in METHODS:
            trials = {task_id: [scored[method][n][task_id] for n in rounds] for task_id in repeats}
            lines.append("| " + " | ".join([LABELS[method], *result_columns(bucket_rows(trials, repeats))]) + " |")
    lines.extend(["", f"本次进程运行 {elapsed_s / 60:.1f} 分钟。"])
    interruptions = sum(1 for _ in (args.out / "interrupted").rglob("*.json"))
    if interruptions:
        lines.extend(["", f"{interruptions} 次运行层中断保存在补跑记录中。计分结果来自完成的会话。"])
    if error:
        lines.extend(["", f"运行中断原因：{error}"])
    if args.mode == "full":
        lines.extend(["", "另有 35 道官方合成题的参考无法在统一环境执行。见 [官方兼容性检查](OFFICIAL_COMPATIBILITY.md)。"])
    args.report.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    write_json(args.out / "progress.json", {"complete": complete, "expected_sessions": total,
        "evaluated_sessions": count, "model_turns": turns, "matched_first_round_tasks": len(pairs),
        "matched_three_round_tasks": len(repeats), "interrupted_attempts": interruptions, "error": error})
    return complete


def run(args):
    tasks, annotations, exclusions, meta, original = remaining_protocol()
    scripts = workbook_scripts(tasks, annotations)
    hashes = {name: file_hash(ROOT / name) for name in (
        "official_codex_synthetic_eval.py", "codex_repair_backend.py", "codex_synthetic_annotations.py",
        "clarification_eval.py", "clarification_replan_eval.py", "evidence_repair.py", "intent_repair.py", "repair_first.py")}
    rounds = (1,) if args.mode == "pilot" else (1, 2, 3)
    if args.mode == "pilot":
        tasks = [task for task in tasks if task["source_index"] in PILOT_INDICES]
        if len(tasks) != 10:
            raise ValueError("The pilot requires its frozen ten executable tasks")
    else:
        pilot = json.loads((args.pilot_run / "manifest.json").read_text(encoding="utf-8"))
        ready = json.loads((args.pilot_run / "progress.json").read_text(encoding="utf-8"))
        if not same_implementation(pilot["implementation"], hashes) or not ready["complete"] or ready["evaluated_sessions"] != 30:
            raise ValueError("Complete the pilot using the same implementation before starting the full batch")
    for key in ("max_turns", "max_seconds"):
        setattr(args, key, original[key])
    enable_functions()
    if sorted(FUNCTIONS) != original["public_supported_functions"]:
        raise ValueError("Official function configuration changed")
    SESSIONS.update(evidence_baseline=EvidenceBaselineSession,
        interactive_react=partial(ScriptedReActSession, scripts=scripts),
        interactive_replan=partial(ScriptedReplanSession, scripts=scripts))
    config = {"mode": args.mode, "model": MODEL, "reasoning_effort": EFFORT, "endpoint": ENDPOINT,
        "methods": list(METHODS), "repetitions": list(rounds), "task_ids": [t["id"] for t in tasks],
        "excluded": exclusions, "annotations_sha256": file_hash(ANN_PATH), "implementation": hashes,
        "engine_version": meta["engine"], "runtime_fingerprint": original["runtime_fingerprint"],
        "grading": original["grading"], "max_turns": args.max_turns, "max_seconds": args.max_seconds}
    manifest = args.out / "manifest.json"
    if manifest.is_file():
        saved = json.loads(manifest.read_text(encoding="utf-8"))
        if ({**saved, "implementation": hashes} != config
            or not same_implementation(saved["implementation"], hashes)):
            raise ValueError("Resume requires the same model, tasks, scorer and implementation")
    started = time.monotonic()
    error = None
    with calculation_engine("libreoffice", args.soffice) as base:
        engine = OfficialArrayEngine(base)
        if engine.version != config["engine_version"]:
            raise ValueError("Use the original LibreOffice engine")
        if not manifest.is_file():
            write_json(manifest, config)
        write_json(args.out / "transport.json", {"runner_sha256": hashes[Path(__file__).name],
            "transport_sha256": file_hash(ROOT / "codex_benchmark_transport.py"),
            "idle_seconds": IDLE_SECONDS, "trials_per_connection": TRIALS_PER_CONNECTION,
            "workers": args.workers, "batch_size": args.batch_size})
        for number in rounds:
            for start in range(0, len(tasks), args.batch_size):
                group = tasks[start:start + args.batch_size]
                jobs = [(number, task, method, result_path(args.out, number, method, task))
                    for task in group for method in METHODS]
                pending = [job for job in jobs if not job[3].is_file()]
                if pending:
                    done, error = run_batch(pending, args, engine)
                    print(f"round {number}/{len(rounds)}, tasks {start + 1}-{start + len(group)}: "
                          f"{done + len(jobs) - len(pending)}/{len(jobs)} saved", flush=True)
                if error:
                    break
            if error:
                break
    complete = report(args, tasks, annotations, rounds, error, time.monotonic() - started)
    if not complete:
        print(error or "Evaluation incomplete", flush=True)
    return complete


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("pilot", "full"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--pilot-run", type=Path)
    parser.add_argument("--soffice", required=True)
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=32)
    args = parser.parse_args()
    if min(args.workers, args.batch_size) < 1 or (args.mode == "full" and args.pilot_run is None):
        parser.error("Use positive batch sizes and supply a completed --pilot-run for full evaluation")
    raise SystemExit(0 if run(args) else 1)
