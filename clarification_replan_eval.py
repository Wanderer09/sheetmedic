"""Add a plan-test-replan arm to the GPT-6.1 Sol clarification pilot."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path

from clarification_eval import (
    ASK_USER, CASES, INTERACTION_PROMPT, MODELS, ScriptedReActSession, check_references, load_cases,
)
from clarification_report import QUOTED_SCRIPT, apply_script_grade, check_asks, read_group
from eval import SESSIONS, write_json
from evidence_repair import CHECK_POLICY, CURRENT_OUTPUT_POLICY, EVIDENCE_TOOLS, EvidencePlannedSession
from intent_dev_eval import file_hash
from intent_dev_split import ROOT
from intent_repair import INTENT_POLICY, INTENT_PROMPT
from official_data import enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official
from plan_repair import PLAN_PROMPT, REVISE_PLAN, PlannedRepairSession
from repair import ChatAPI, project_key
from report import read_runs, summary
from workbooks import calculation_engine


METHOD = "interactive_replan"
MODEL = MODELS["sol"]


class ScriptedReplanSession(ScriptedReActSession, EvidencePlannedSession):
    """Use the same user simulator as ReAct in the existing planned session."""

    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120):
        return PlannedRepairSession.resolve(
            self, api, target_path, max_turns=max_turns, max_seconds=max_seconds,
            system_prompt=INTENT_PROMPT + CURRENT_OUTPUT_POLICY + CHECK_POLICY + INTERACTION_PROMPT
                + "\nFollow the plan and revise it when a test or the user's reply changes the plan.",
            tools=[*EVIDENCE_TOOLS, REVISE_PLAN, ASK_USER],
            plan_prompt=PLAN_PROMPT + INTENT_POLICY + CURRENT_OUTPUT_POLICY
                + "\nIn hypothesis state the requested output and any practical assumption."
                + " In invariant state the valid references or contributions to preserve."
                + " Note any specific question the execution stage should ask before repairing.",
        )


def compare(args):
    tasks, cases, control = load_cases()
    quoted = json.loads(QUOTED_SCRIPT.read_text(encoding="utf-8"))
    corrected_id = quoted["id"]
    if quoted != {**cases[corrected_id], "reply": quoted["reply"]}:
        raise ValueError("The 185 correction may only change the reply")
    cases[corrected_id] = quoted
    history, react_questions, _, _ = read_group("sol", tasks, cases, corrected_id)
    ids = [task["id"] for task in tasks]
    scopes = ("max_turns", "max_seconds", "max_tokens", "workers")
    for key in scopes:
        setattr(args, key, control[key])
    config = {
        "model": MODEL, "method": METHOD, "task_ids": ids, "engine_version": control["engine_version"],
        "grading": control["grading"], "grader_runtime": control["grader_runtime"],
        "implementation": control["implementation"], "locked_split_sha256": control["split_sha256"],
        "runner_sha256": file_hash(Path(__file__)),
        "scripts_sha256": {path.name: file_hash(path) for path in (CASES, QUOTED_SCRIPT)},
        "interaction_sha256": file_hash(ROOT / "clarification_eval.py"),
        **{key: control[key] for key in scopes},
    }
    manifest = args.out / "manifest.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != config:
        raise ValueError("The run directory belongs to a different protocol")

    enable_functions()
    records = args.out / "records" / METHOD / "main"
    pending = [task for task in tasks if not (records / f"{task['id']}.json").is_file()]
    if pending:
        workbook_scripts = {(ROOT / task["workbook"]).as_posix(): cases[task["id"]] for task in tasks}
        SESSIONS[METHOD] = partial(ScriptedReplanSession, scripts=workbook_scripts)
        with calculation_engine("libreoffice", args.soffice) as base:
            engine = OfficialArrayEngine(base)
            if engine.version != config["engine_version"]:
                raise ValueError("Use the same LibreOffice engine as the other arms")
            check_references(engine, tasks, cases)
            write_json(manifest, config)
            with ChatAPI("https://api.openai.com/v1", MODEL, project_key(), control["temperature"], args.max_tokens) as api:
                run_task = partial(execute_official, method=METHOD, api=api, engine=engine, args=args)
                with ThreadPoolExecutor(max_workers=args.workers) as pool:
                    for row in pool.map(run_task, pending):
                        write_json(records / f"{row['id']}.json", row)
                        print(METHOD, row["id"], row["passed"], flush=True)

    replan = read_runs(args.out, ids, METHOD, "main")
    replan_questions = {}
    for task, row in zip(tasks, replan, strict=True):
        if apply_script_grade(task, row, args.out)["passed"] != row["passed"]:
            raise ValueError(f"Saved grade differs from the shared grader for {row['id']}")
        asks, answered = check_asks(row, cases[row["id"]])
        replan_questions[row["id"]] = {"asks": asks, "received_reply": answered}
        models = {event["api"]["model"] for event in row["trace"] if (event.get("api") or {}).get("model")}
        if models != {MODEL}:
            raise ValueError(f"Expected recorded {MODEL} calls for {row['id']}, found {models}")

    lines = [
        "# SheetMedic 三组交互对照", "",
        "同一 GPT‑6.1 Sol、12 份初始任务、LibreOffice 和评分器。两种 agent 共用一套脚本化回复。"
        "单次 baseline 从已有运行取原问题的输出，按相同场景重评。ReAct 沿用上一轮记录。Replan 新跑一次。", "",
        "| 方案 | 需澄清题通过 | 明确对照通过 | 总通过 | 平均轮数 | 平均耗时（秒） | p95（秒） | 平均 tokens | 得到回复后通过 | 明确题仍提问 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, rows, questions in (
        ("单次 baseline · 原问题", history["evidence_baseline"], {}),
        ("ReAct · 按需问用户", history["interactive_react"], react_questions),
        ("Replan · 按需问用户", replan, replan_questions),
    ):
        ambiguous = [r for r in rows if cases[r["id"]]["type"] == "clarify"]
        clear = [r for r in rows if cases[r["id"]]["type"] == "clear"]
        answered = [r for r in ambiguous if questions.get(r["id"], {}).get("received_reply")]
        unnecessary = sum(bool(questions.get(r["id"], {}).get("asks")) for r in clear)
        interaction = [f"{sum(r['passed'] for r in answered)}/{len(answered)}", str(unnecessary)] if questions else ["—", "—"]
        columns = [label, f"{sum(r['passed'] for r in ambiguous)}/{len(ambiguous)}",
            f"{sum(r['passed'] for r in clear)}/{len(clear)}", *summary(rows), *interaction]
        lines.append("| " + " | ".join(columns) + " |")
    lines.extend(["", "## Replan 逐题记录", "",
        "| 题号 | 结果 | 是否收到用户回复 | 是否调用 revise_plan |", "| --- | --- | --- | --- |"])
    for row in replan:
        revised = any(event.get("name") == "revise_plan" and (event.get("result") or {}).get("recorded")
            for event in row["trace"] if event["kind"] == "tool")
        lines.append(f"| `{row['id']}` | {'通过' if row['passed'] else '失败'} | "
            f"{'是' if replan_questions[row['id']]['received_reply'] else '否'} | {'是' if revised else '否'} |")
    lines.extend(["", "12 题来自回看原实验后的定向选取。每种方案只有一次结果，适合展示澄清行为。"
        "课件要求的 200 题准确率和重复运行指标需另纳入最终评测。耗时未计入真人回复等待。", ""])
    args.report.write_text("\n".join(lines), encoding="utf-8")
    write_json(args.out / "completion.json", {"complete": True, "records": len(replan)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--soffice", required=True)
    compare(parser.parse_args())
