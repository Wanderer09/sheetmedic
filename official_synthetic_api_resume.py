"""Finish a stopped Codex synthetic evaluation with the original Responses API setup."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial
import json
from pathlib import Path
from threading import Event
import time

from clarification_eval import ScriptedReActSession
from clarification_replan_eval import ScriptedReplanSession
from clarification_report import check_asks
from codex_repair_backend import MODEL
from eval import SESSIONS, write_json
from evidence_repair import EvidenceBaselineSession
from intent_dev_eval import file_hash
from official_data import ROOT, enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official
from official_interactive_eval import METHODS, record_directory, workbook_scripts
from official_interactive_report import LABELS, bucket_rows, result_columns
from official_codex_synthetic_eval import ANN_PATH, load_scored, remaining_protocol, result_path
from repair import ChatAPI, project_key
from report import summary
from workbooks import FUNCTIONS, calculation_engine


ROUNDS = (1, 2, 3)


def model_error(row):
    return next((event["error"] for event in row["trace"]
                 if event["kind"] == "model" and event.get("error") and not event.get("api")), None)


def run_pending(args, jobs, api, engine):
    halted = Event()

    def execute(job):
        if halted.is_set():
            return False, None
        number, task, method = job
        limits = argparse.Namespace(**{**vars(args), "out": record_directory(args.out, number)})
        row = execute_official(task, method, api, engine, limits)
        error = model_error(row)
        if error:
            write_json(args.out / "interrupted" / f"run-{number}" / method / task["id"] /
                       f"attempt-{time.time_ns()}.json", row)
            if any(f"HTTP {status}" in error for status in (401, 402, 403, 404, 429)):
                halted.set()
            return False, error
        row["model_backend"] = "responses-api"
        write_json(result_path(args.out, number, method, task), row)
        return True, None

    count = min(args.workers, len(jobs))
    saved = 0
    errors = Counter()
    with ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(execute, job) for job in jobs]
        for future in as_completed(futures):
            success, error = future.result()
            saved += success
            if error:
                errors[error] += 1
                if errors[error] == 1:
                    print(f"API attempt interrupted: {error}", flush=True)
            elif success and (saved % 25 == 0 or saved == len(jobs)):
                print(f"Saved {saved}/{len(jobs)} pending Responses API sessions", flush=True)
    return errors


def load_api_records(out, jobs, annotations):
    rows = {}
    response_ids = set()
    for number, task, method in jobs:
        path = result_path(out, number, method, task)
        if not path.is_file():
            continue
        row = json.loads(path.read_text(encoding="utf-8"))
        task_id = task["id"]
        if (row["id"], row["method"], row["phase"], row["model_backend"]) != (task_id, method, "main", "responses-api"):
            raise ValueError(f"Unexpected API result identity for {task_id}")
        turns = [event for event in row["trace"] if event["kind"] == "model"]
        if not turns or model_error(row) or (method == METHODS[0] and (len(turns) != 1 or row["tool_calls"])):
            raise ValueError(f"Unexpected API model trace for {task_id}")
        if method == METHODS[2] and turns[0].get("stage") != "plan":
            raise ValueError(f"Missing Replan planning stage for {task_id}")
        for event in turns:
            meta = event.get("api") or {}
            response = meta.get("response_id")
            if (meta.get("model"), meta.get("endpoint")) != (MODEL, "responses") or not response or response in response_ids:
                raise ValueError(f"Unexpected API response provenance for {task_id}")
            response_ids.add(response)
        asks, replied = check_asks(row, annotations[task_id])
        rows[number, method, task_id] = {**row, "asked": bool(asks), "answered": replied}
    return rows


def report(args, tasks, codex, api_rows, errors):
    ids = [t["id"] for t in tasks]
    merged = {method: {number: dict(codex[method][number]) for number in ROUNDS} for method in METHODS}
    for (number, method, task_id), row in api_rows.items():
        if task_id in merged[method][number]:
            raise ValueError(f"Codex and API both recorded {number}/{method}/{task_id}")
        merged[method][number][task_id] = row
    complete_ids = [i for i in ids if all(i in merged[m][n] for m in METHODS for n in ROUNDS)]
    codex_count = sum(len(codex[m][n]) for m in METHODS for n in ROUNDS)
    total = len(ids) * len(METHODS) * len(ROUNDS)
    completed = codex_count + len(api_rows)
    lines = ["# SheetMedic 剩余合成集补充评测", "",
        f"383 道官方合成题，三组各三轮。已完成 {completed:,}/{total:,} 条计分记录，"
        f"其中 Codex App Server {codex_count:,} 条，Responses API {len(api_rows):,} 条。",
        "两种后端均使用 GPT‑6.1 Sol（medium）、原工作簿和原评分器。Baseline 保持单次请求，"
        "ReAct 和 Replan 沿用同一套按需澄清脚本。", "",
        "## 每轮记录来源", "",
        "| 轮次 | 方法 | Codex | API | 剩余 |", "| ---: | --- | ---: | ---: | ---: |"]
    for number in ROUNDS:
        for method in METHODS:
            local = len(codex[method][number])
            remote = len(merged[method][number]) - local
            lines.append(f"| {number} | {LABELS[method]} | {local} | {remote} | {len(ids) - local - remote} |")
    lines.extend(["", "## 首轮 Codex 结果", "",
        "| 方法 | 准确率 | 平均轮数 | 平均秒数 | p95 秒 | 平均 tokens |",
        "| --- | ---: | ---: | ---: | ---: | ---: |"])
    for method in METHODS:
        lines.append("| " + " | ".join([LABELS[method], *summary([codex[method][1][i] for i in ids])]) + " |")
    if complete_ids:
        lines.extend(["", "## 三轮稳定性", "",
            f"三组均完成三轮的 {len(complete_ids)} 题。第三轮包含 Responses API 补跑，"
            "所以这些是跨后端重复运行的稳定性。准确率和成本仍按首轮 Codex 记录计算。", "",
            "| 方法 | 首轮准确率 | pass@3 | pass^3 | 翻转题 | 平均轮数 | 平均秒数 | p95 秒 | 平均 tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
        for method in METHODS:
            group = {i: [merged[method][n][i] for n in ROUNDS] for i in complete_ids}
            lines.append("| " + " | ".join([LABELS[method], *result_columns(bucket_rows(group, complete_ids))]) + " |")
    if errors:
        lines.extend(["", "最近一次 API 批跑中断，未完成位置保留为待跑。", ""])
        lines.extend(f"- {reason}（{count} 次）" for reason, count in errors.items())
    lines.extend(["", "[10 题试跑](OFFICIAL_CODEX_SYNTHETIC_PILOT.md) · [官方兼容性检查](OFFICIAL_COMPATIBILITY.md)", ""])
    args.report.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    write_json(args.out / "progress.json", {"complete": completed == total, "expected_sessions": total,
        "evaluated_sessions": completed, "codex_sessions": codex_count, "api_sessions": len(api_rows),
        "remaining_sessions": total - completed, "matched_three_round_tasks": len(complete_ids), "api_errors": dict(errors)})
    print(f"Combined coverage: {completed}/{total} sessions, {len(complete_ids)}/{len(ids)} three-round tasks", flush=True)
    return completed == total


def run(args):
    tasks, annotations, _, meta, original = remaining_protocol()
    source = args.codex_run / "manifest.json"
    codex_manifest = json.loads(source.read_text(encoding="utf-8"))
    if (codex_manifest["task_ids"] != [t["id"] for t in tasks] or codex_manifest["model"] != MODEL
        or codex_manifest["annotations_sha256"] != file_hash(ANN_PATH)
        or codex_manifest["runtime_fingerprint"] != original["runtime_fingerprint"]):
        raise ValueError("The Codex source does not match the original task set, model and grader")
    codex, _, _, _ = load_scored(args.codex_run, tasks, annotations, ROUNDS)
    jobs = [(number, task, method) for number in ROUNDS for task in tasks for method in METHODS
            if task["id"] not in codex[method][number]]
    for key in ("max_turns", "max_seconds", "max_tokens"):
        setattr(args, key, original[key])
    config = {"model": MODEL, "endpoint": "responses", "reasoning_effort": "medium", "engine_version": meta["engine"],
        "source_manifest_sha256": file_hash(source), "annotations_sha256": file_hash(ANN_PATH),
        "runtime_fingerprint": original["runtime_fingerprint"],
        "jobs": [[n, t["id"], m] for n, t, m in jobs],
        **{key: getattr(args, key) for key in ("max_turns", "max_seconds", "max_tokens")}}
    manifest = args.out / "manifest.json"
    if manifest.is_file() and json.loads(manifest.read_text(encoding="utf-8")) != config:
        raise ValueError("Resume requires the same handoff and original API settings")
    write_json(manifest, config)
    errors = Counter()
    if not args.report_only:
        pending = [job for job in jobs if not result_path(args.out, job[0], job[2], job[1]).is_file()]
        if pending:
            enable_functions()
            if sorted(FUNCTIONS) != original["public_supported_functions"]:
                raise ValueError("Official function configuration changed")
            scripts = workbook_scripts(tasks, annotations)
            SESSIONS.update(evidence_baseline=EvidenceBaselineSession,
                interactive_react=partial(ScriptedReActSession, scripts=scripts),
                interactive_replan=partial(ScriptedReplanSession, scripts=scripts))
            print(f"Starting {len(pending)} pending Responses API sessions", flush=True)
            with calculation_engine("libreoffice", args.soffice) as base:
                engine = OfficialArrayEngine(base)
                if engine.version != config["engine_version"]:
                    raise ValueError("Use the original LibreOffice engine")
                with ChatAPI("https://api.openai.com/v1", MODEL, project_key(), 0.2, args.max_tokens) as api:
                    errors = run_pending(args, pending, api, engine)
    return report(args, tasks, codex, load_api_records(args.out, jobs, annotations), errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex-run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--soffice", required=True)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("Use a positive worker count")
    raise SystemExit(0 if run(args) else 1)
