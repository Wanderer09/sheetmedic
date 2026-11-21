"""Evaluate scripted user clarifications without changing the locked official run."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial
import json
from pathlib import Path
import re
import time

from eval import SESSIONS, write_json
from evidence_repair import CHECK_POLICY, CURRENT_OUTPUT_POLICY, EVIDENCE_TOOLS, EvidenceBaselineSession, EvidenceReActSession
from intent_dev_eval import file_hash
from intent_dev_split import ROOT
from intent_repair import INTENT_PROMPT
from mini_validation_eval import CONTROL_RUN, MODEL, configuration
from official_data import enable_functions
from official_engine import OfficialArrayEngine
from official_eval import execute_official
from repair import ChatAPI, Decision, RepairSession, Request, function, project_key, run_repair
from report import read_runs
from workbooks import calculation_engine, same_value, temporary_workdir


CASES = ROOT / "evidence/clarification_cases.jsonl"
MODELS = {"sol": "gpt-6.1-sol", "mini": MODEL}
METHODS = ("interactive_react", "clarified_baseline")
ASK_USER = function("ask_user", "Ask the user one question about a missing choice or input needed for the repair.", {
    "question": {"type": "string", "description": "A specific question about the unresolved choice or missing input."},
})
INTERACTION_PROMPT = """
The user is available through ask_user. If a required choice is unclear from the
request and workbook, ask one short question targeted at that choice. This includes
the intended record or reference, the wording of a requested custom message, and
the display convention for a missing lookup or an undefined ratio. Ask before
settling on a fallback when different plausible choices would change the current
result. If the request and table already support a clear answer, proceed.
Treat an answered reply as a user follow-up and use it when testing the formula.
If the choice is still necessary after an unresolved reply, ask a more specific
question or return needs_info. Never infer data the user has not provided.
"""


class ScriptedReActSession(EvidenceReActSession):
    def __init__(self, request, engine, scratch, *, scripts, **kwargs):
        super().__init__(request, engine, scratch, **kwargs)
        self.script = scripts[request.workbook.as_posix()]
        self.questions = 0
        self.answered = False

    def tool(self, name, args):
        if name != "ask_user":
            return super().tool(name, args)
        self.questions += 1
        if self.answered:
            return {"status": "already_answered"}
        question = args.get("question")
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 400:
            return {"status": "unresolved", "user_reply": "Please ask a short, specific question."}
        if self.script["type"] == "clear":
            return {"status": "no_additional_information",
                "user_reply": "The request and worksheet contain the information I have."}
        if self.questions > 2:
            return {"status": "unresolved", "user_reply": "I don't have anything else to add."}
        if not re.search(self.script["accept_question"], question, re.I):
            return {"status": "unresolved", "user_reply": "Which part of the calculation needs my input?"}
        self.answered = True
        return {"status": "answered", "user_reply": self.script["reply"]}

    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120):
        trace = []
        decision = run_repair(self, "agent", api, max_turns, max_seconds, trace,
            system_prompt=INTENT_PROMPT + CURRENT_OUTPUT_POLICY + CHECK_POLICY + INTERACTION_PROMPT,
            tools=[*EVIDENCE_TOOLS, ASK_USER])
        return self.finalize(decision, target_path, trace)


def load_cases():
    source, config = configuration()
    by_id = {t["id"]: t for t in source}
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids) or not set(ids) <= by_id.keys():
        raise ValueError("Scripts must refer to distinct tasks in the fixed 96")
    tasks = []
    for case in cases:
        task = by_id[case["id"]]
        if task["reference_output"]["shape"] != [1, 1] or task["checks"]:
            raise ValueError("Expected original single-cell tasks without hidden edits")
        if case["type"] == "clarify":
            re.compile(case["accept_question"])
            if not case["reply"].strip():
                raise ValueError("Scripted clarification must supply an answer")
        elif case["type"] != "clear":
            raise ValueError("Unknown scripted case type")
        tasks.append({**task, "expected": case["expected"], "reference_output":
            {**task["reference_output"], "values": [[case["expected"]]]}})
    return tasks, dict(zip(ids, cases, strict=True)), config


def check_references(engine, tasks, scripts):
    """Confirm each dialog's reference result before allowing model calls."""
    for task in tasks:
        case = scripts[task["id"]]
        with temporary_workdir("clarification-reference") as directory:
            scratch = Path(directory)
            request = Request(task["question"], ROOT / task["workbook"], task["sheet"], task["cell"], task["runtime_error"])
            session = RepairSession(request, engine, scratch)
            try:
                visible = session.materialize(Decision("repair", case["reference_formula"]), scratch / "checked.xlsx")
                if visible["error"] or not same_value(visible["value"], task["expected"]):
                    raise ValueError(f"Scripted reference does not match the expected output for {task['id']}")
            finally:
                session.book.close()


def run(args):
    tasks, scripts, control = load_cases()
    ids = [t["id"] for t in tasks]
    config = {"model": MODELS[args.model], "methods": list(METHODS), "task_ids": ids,
        "scripts_sha256": file_hash(CASES), "runner_sha256": file_hash(Path(__file__)),
        "locked_split_sha256": control["split_sha256"],
        "engine_version": control["engine_version"], "grader_runtime": control["grader_runtime"],
        "grading": control["grading"], "implementation": control["implementation"],
        **{k: control[k] for k in ("max_turns", "max_seconds", "max_tokens", "workers")}}
    for key in ("max_turns", "max_seconds", "max_tokens"):
        setattr(args, key, config[key])
    manifest = args.out / "manifest.json"
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != config:
        raise ValueError("Resume requires the same tasks, scripts, model and grade configuration")
    enable_functions()
    indexed_scripts = {(ROOT / t["workbook"]).as_posix(): scripts[t["id"]] for t in tasks}
    SESSIONS.update(interactive_react=partial(ScriptedReActSession, scripts=indexed_scripts),
        clarified_baseline=EvidenceBaselineSession)
    started = time.monotonic()
    with calculation_engine("libreoffice", args.soffice) as base:
        engine = OfficialArrayEngine(base)
        if engine.version != control["engine_version"]:
            raise ValueError("Use the original LibreOffice evaluation engine")
        check_references(engine, tasks, scripts)
        write_json(manifest, config)
        with ChatAPI("https://api.openai.com/v1", config["model"], project_key(), 0.2, args.max_tokens) as api:
            with ThreadPoolExecutor(max_workers=config["workers"]) as pool:
                pending = []
                for method in METHODS:
                    for task in tasks:
                        path = args.out / "records" / method / "main" / f"{task['id']}.json"
                        if path.is_file():
                            continue
                        reply = scripts[task["id"]].get("reply")
                        if method == "clarified_baseline" and reply:
                            task = {**task, "question": task["question"] + "\n\nUser's clarification: " + reply}
                        pending.append(pool.submit(execute_official, task, method, api, engine, args))
                for future in as_completed(pending):
                    row = future.result()
                    write_json(args.out / "records" / row["method"] / "main" / f"{row['id']}.json", row)
                    print(row["method"], row["id"], row["passed"], flush=True)
    for method in METHODS:
        read_runs(args.out, ids, method, "main")
    write_json(args.out / "completion.json", {"complete": True, "records": len(tasks)*len(METHODS),
        "elapsed_s": round(time.monotonic() - started, 3)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, default="sol")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--soffice", required=True)
    run(parser.parse_args())
