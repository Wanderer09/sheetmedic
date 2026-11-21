"""Score user clarification experiments and existing no-clarification controls."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from clarification_eval import CASES, METHODS, MODELS, load_cases
from eval import grade, write_json
from intent_dev_eval import file_hash
from intent_dev_report import describe
from intent_dev_split import ROOT
from mini_validation_eval import CONTROL_RUN
from report import read_runs, summary
from repair import Decision


NO_REPLY_RUNS = {"sol": CONTROL_RUN, "mini": ROOT / "runs/evidence-validation-gpt41mini-01"}
QUOTED_SCRIPT = ROOT / "evidence/clarification_case_185_quoted.jsonl"
LABELS = {"evidence_baseline": "单次 baseline · 原问题", "evidence_react": "ReAct · 原问题",
    "clarified_baseline": "单次 baseline · 预先给澄清", "interactive_react": "ReAct · 按需问用户"}


def apply_script_grade(task, row, directory):
    observed = next((c for c in row["checks"] if c["input"] == "visible"), None)
    # Saved check rows also contain the reference from that run. Pass only the
    # observed value and error so the grader uses this scenario's expected value.
    visible = {"value": observed["value"], "error": observed["error"]} if observed else None
    workbook = directory / (row["workbook"] or "missing.xlsx")
    passed, reason, checks = grade(task, Decision(**row["decision"]), ROOT / task["workbook"],
        workbook, visible, None, directory)
    return {**row, "passed": passed, "grade_reason": reason, "checks": checks}


def check_asks(row, case):
    asks = [{"turn": e["turn"], "question": e.get("arguments", {}).get("question"),
        "result": e["result"]} for e in row["trace"] if e["kind"] == "tool" and e["name"] == "ask_user"]
    replies = [ask for ask in asks if ask["result"].get("status") == "answered"]
    assert len(replies) <= 1 and (case["type"] == "clarify" or not replies)
    for reply in replies:
        assert re.search(case["accept_question"], reply["question"], re.I)
        assert reply["result"]["user_reply"] == case["reply"]
    return asks, bool(replies)


def read_group(key, tasks, cases, corrected_id):
    directory = ROOT / f"runs/clarification-{key}-01"
    ids = [t["id"] for t in tasks]
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    completion = json.loads((directory / "completion.json").read_text(encoding="utf-8"))
    assert manifest["task_ids"] == ids and manifest["methods"] == list(METHODS)
    assert manifest["model"] == MODELS[key] and manifest["scripts_sha256"] == file_hash(CASES)
    assert manifest["runner_sha256"] == file_hash(ROOT / "clarification_eval.py")
    assert completion["complete"] and completion["records"] == len(tasks) * len(METHODS)
    previous = NO_REPLY_RUNS[key]
    previous_manifest = json.loads((previous / "manifest.json").read_text(encoding="utf-8"))
    assert previous_manifest["model"] == manifest["model"]
    assert previous_manifest["engine_version"] == manifest["engine_version"]
    assert previous_manifest["grading"] == manifest["grading"]
    assert set(ids) <= set(previous_manifest["task_ids"])
    reinvoked = ROOT / f"runs/clarification-{key}-185-quoted"
    revised = json.loads((reinvoked / "manifest.json").read_text(encoding="utf-8"))
    revised_done = json.loads((reinvoked / "completion.json").read_text(encoding="utf-8"))
    assert revised == {**manifest, "task_ids": [corrected_id], "scripts_sha256": file_hash(QUOTED_SCRIPT)}
    assert revised_done["complete"] and revised_done["records"] == len(METHODS)
    rows = {}
    for method in ("evidence_baseline", "evidence_react"):
        rows[method] = [apply_script_grade(t, r, previous)
            for t, r in zip(tasks, read_runs(previous, ids, method, "main"), strict=True)]
    models = Counter()
    reply_ids = set()
    ask_log = {}
    earlier_case_results = {}
    for method in ("clarified_baseline", "interactive_react"):
        rows[method] = read_runs(directory, ids, method, "main")
        index = ids.index(corrected_id)
        earlier_case_results[method] = rows[method][index]["decision"]
        rows[method][index], = read_runs(reinvoked, [corrected_id], method, "main")
        for task, row in zip(tasks, rows[method], strict=True):
            provenance = reinvoked if task["id"] == corrected_id else directory
            assert apply_script_grade(task, row, provenance)["passed"] == row["passed"]
            if method == "clarified_baseline":
                assert row["turns"] == 1 and row["tool_calls"] == 0
            if method == "interactive_react":
                asks, answered = check_asks(row, cases[task["id"]])
                ask_log[task["id"]] = {"asks": asks, "received_reply": answered}
            for call in (e for e in row["trace"] if e["kind"] == "model"):
                api = call.get("api") or {}
                model = api.get("model") or "no response"
                assert model in (MODELS[key], "no response")
                models[model] += 1
                if api.get("response_id"):
                    assert api["response_id"] not in reply_ids
                    reply_ids.add(api["response_id"])
    assert models[MODELS[key]] > 0
    return rows, ask_log, dict(models), earlier_case_results


def short(text):
    return text.replace("|", "\\|").replace("\n", " ").replace("`", "'")


def generate(report_path):
    tasks, cases, _ = load_cases()
    quoted = json.loads(QUOTED_SCRIPT.read_text(encoding="utf-8"))
    corrected_id = quoted["id"]
    assert quoted == {**cases[corrected_id], "reply": quoted["reply"]}
    cases[corrected_id] = quoted
    lines = ["# SheetMedic 脚本化用户澄清实验", "",
        "从原 96 题中定向选取 8 道需要补充身份、计算规则或显示约定的案例，加上 4 道题意较明确的对照。"
        "这是回看失败后设计的交互案例，结果适用于这批任务。用户回答和场景判分规则在模型调用前一并提交。", "",
        "同策略单次 baseline 一次收到原问题和预写回复。交互 ReAct 用 `ask_user` 提问，命中该案例的提问条件后收到同一回复。"
        "对照题使用原问题。原 96 题中相应的 baseline 和 ReAct 记录按本场景的目标重算得分，耗时和 tokens 取已有记录。", "",
        "公式仍由原执行评分器和同一 LibreOffice 判分。四题的场景结果与原 FoRepBench 参考不同："
        "185 显示指定消息、459 按用户要求留空、196 按题意查部门、452 按题意扣折扣。原 96 题的分数单列保存。", "",
        "首轮 185 的脚本未明确句号是否属于消息。加引号并说明标点规则后，只复跑了该题。"
        "表中两种新方案对 185 采用修订后的一次运行，其余题沿用首轮记录。", ""]
    result = {"cases": cases, "models": {}}
    for key in MODELS:
        rows, ask_log, models, earlier_case_results = read_group(key, tasks, cases, corrected_id)
        lines += [f"## {MODELS[key]}", "",
            "| 方案 | 需澄清题通过 | 明确对照通过 | 平均轮数 | 平均耗时（秒） | p95（秒） | 平均 tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        counts = {}
        for method, records in rows.items():
            a = sum(r["passed"] for r in records if cases[r["id"]]["type"] == "clarify")
            b = sum(r["passed"] for r in records if cases[r["id"]]["type"] == "clear")
            counts[method] = {"clarify_passed": a, "clear_passed": b, "overall": summary(records)}
            lines.append(f"| {LABELS[method]} | {a}/8 | {b}/4 | {' | '.join(summary(records)[1:])} |")
        interactive = rows["interactive_react"]
        questions = sum(len(log["asks"]) for log in ask_log.values())
        answered = sum(log["received_reply"] for log in ask_log.values())
        repaired_after_reply = sum(row["passed"] and ask_log[row["id"]]["received_reply"] for row in interactive)
        unnecessary = sum(bool(log["asks"]) for case_id, log in ask_log.items() if cases[case_id]["type"] == "clear")
        lines += ["", f"共提问 {questions} 次。8 道需澄清题中 {answered} 道获得脚本回复，"
            f"{repaired_after_reply} 道完成了提问、接收回复和正确修复的全过程。"
            f"4 道明确对照中 {unnecessary} 道仍提出了澄清。", "",
            "| 题号 | 用户脚本回复 | Agent 提问 | 原单次输出 | 原 ReAct 输出 | 给回复的单次输出 | 交互 ReAct 输出 |",
            "| --- | --- | --- | --- | --- | --- | --- |"]
        per_case = {}
        for index, task in enumerate(tasks):
            case = cases[task["id"]]
            log = ask_log[task["id"]]
            ask_text = "／".join(ask["question"] or "未解析" for ask in log["asks"]) or "—"
            observations = []
            detail = {}
            for method, rs in rows.items():
                row = rs[index]
                output = describe(row)
                observations.append(f"`{short(output)}` {'✓' if row['passed'] else '×'}")
                detail[method] = {"passed": row["passed"], "decision": row["decision"],
                    "grade_reason": row["grade_reason"], "observed": output}
            lines.append(f"| `{task['id']}` | {short(case.get('reply', '—'))} | {short(ask_text)} | "
                + " | ".join(observations) + " |")
            per_case[task["id"]] = {**detail, **log}
        lines.append("")
        result["models"][key] = {"api_models": models, "scores": counts, "questions": questions,
            "answered": answered, "passed_after_reply": repaired_after_reply,
            "clear_cases_asked": unnecessary, "rows": per_case, "pre_correction_185_decisions": earlier_case_results}
    lines += ["耗时包含模型与工具执行。脚本立即响应，因此这里测得的是系统耗时。"
        "需要人工回答时的等待时间应另计。", ""]
    report_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    write_json(report_path.with_suffix(".json"), result)
    print(json.dumps({k: {"scores": v["scores"], "questions": v["questions"], "answered": v["answered"],
        "passed_after_reply": v["passed_after_reply"], "clear_cases_asked": v["clear_cases_asked"]}
        for k, v in result["models"].items()}, ensure_ascii=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    generate(parser.parse_args().report)
