"""Rebuild the Seed50 Week 6 submission report from complete saved records."""

import argparse
from collections import Counter
import json
from pathlib import Path

from eval import write_json
from report import read_runs, summary


METHODS=("react","baseline","plan")
LABELS=("SheetMedic ReAct (primary)","Single-call baseline","Plan (additional variant)")
FAILURE=(
    "On official_seed_020 (ReAct main; [trace excerpt](evidence/week6_seed50_failure.json)), "
    "A3 contains '2175 - text is here 157FS', while the reference output is '157FS'. "
    "At turn 2, the agent chose the substring after the second hyphen, or after the first hyphen if there was no second one. "
    "The formula executed without an error but returned ' text is here 157FS', retaining unwanted text and a leading space. "
    "At turn 3, its probe changed A3 to a two-hyphen example and predicted ' 157FS', including a leading space; "
    "execution matched that self-supplied expectation. The first error was the extraction rule, and the probe repeated "
    "the same assumption instead of checking the intended final identifier on the one-hyphen case. This is a semantic "
    "repair failure: successful execution and a passing model-authored test did not establish agreement with the task oracle."
)


def generate(task_file,run_dir):
    root=task_file.parent
    tasks=[json.loads(l) for l in task_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    config=json.loads((run_dir/"manifest.json").read_text(encoding="utf-8"))
    completion=json.loads((run_dir/"completion.json").read_text(encoding="utf-8"))
    if len(tasks)!=50 or not completion["complete"]:raise ValueError("All 50 tasks and repeat records are required")
    ids=[t["id"] for t in tasks]
    if ids!=config["task_ids"]:raise ValueError("Task identities changed")
    main={m:read_runs(run_dir,ids,m,"main") for m in METHODS}
    repeats=[read_runs(run_dir,ids,"react",f"repeat{i}") for i in range(1,4)]
    outcomes={task_id:[repeats[i][n]["passed"] for i in range(3)] for n,task_id in enumerate(ids)}
    pass_at_3=sum(any(v) for v in outcomes.values());pass_all_3=sum(all(v) for v in outcomes.values())
    flips={i:"".join("P" if x else "F" for x in v) for i,v in outcomes.items() if 0<sum(v)<3}
    failure=next(r for r in main["react"] if r["id"]=="official_seed_020")
    if failure["passed"]:raise ValueError("Failure paragraph no longer matches the saved run")
    excerpt={"task_id":failure["id"],"method":"react","phase":"main","decision":failure["decision"],
        "checks":failure["checks"],"grade_reason":failure["grade_reason"],
        "tool_calls":[e for e in failure["trace"] if e["kind"] in ("tool","feedback")]}
    write_json(root/"evidence/week6_seed50_failure.json",excerpt)
    (root/"failure.md").write_text(FAILURE+"\n",encoding="utf-8",newline="\n")
    lines=["# SheetMedic Week 6 evaluation: Seed50 course adaptation", "",
        "This 50-task set was selected after observing the earlier 57-task official seed results. "
        "It is an exploratory, outcome-selected course subset, not a held-out estimate of general performance. "
        "The source IDs are retained; two cases were explicitly adapted into missing-information tasks to meet "
        "the course requirement. The set contains 45 regular tasks, three edge cases and two unanswerable tasks.", "",
        "Model: gpt-6.1-sol, Responses API, medium reasoning. Each response permits 1,400 output tokens, including reasoning. "
        "No temperature parameter is sent. Baseline uses one request; agents use at most 10 requests and 120 seconds "
        "per task, with six task workers. Engine: "+config["engine_version"]+".", "",
        "The 48 unchanged tasks reuse the saved main runs under the same frozen runtime and inputs. "
        "All methods were run afresh on the two adapted cases. The three independent primary-agent repeats "
        "below are new calls on all 50 course tasks; the main run is excluded. Plan is an additional main-only variant.", "",
        "## Main comparison", "",
        "Formula tasks pass when the saved target formula produces the known reference result on the provided workbook "
        "and other cells remain unchanged. Equivalent formulas are accepted with the existing numeric tolerance "
        "(relative 1e-9, absolute 1e-10). Unanswerable cases require needs_info, rubric evidence, a specific input request "
        "and an unchanged workbook. The same grader is used for all methods. "
        "No authored changed-input tests were added to the original formula-task scores.", "",
        "| Metric | "+" | ".join(LABELS)+" |","| --- | ---: | ---: | ---: |"]
    for n,label in enumerate(("Accuracy","Average turns","Mean latency (s)","p95 latency (s)","Average input + output tokens")):
        lines.append(f"| {label} | {' | '.join(summary(main[m])[n] for m in METHODS)} |")
    lines += ["", "A turn is a logical model request. Latency includes model and workbook operations but excludes "
        "offline grading. p95 uses nearest rank. Tokens sum input and output across turns; coverage is shown in the table. "
        "Reused and fresh main calls were not collected in one simultaneous batch, so latency is descriptive.", "",
        "## Primary-agent consistency", "", "Exactly three additional independent ReAct runs per task, from the same initial workbook "
        "with fresh model history. The main run does not contribute to these metrics.", "",
        "| Metric | SheetMedic ReAct |", "| --- | ---: |",
        f"| pass@3: at least one of three passes | {pass_at_3}/50 ({pass_at_3/50:.1%}) |",
        f"| pass^3: all three pass | {pass_all_3}/50 ({pass_all_3/50:.1%}) |",
        f"| Tasks that flip | {len(flips)}/50 |", "",
        "| Repeat | Passed |", "| --- | ---: |"]
    for i,rows in enumerate(repeats,1):lines.append(f"| repeat{i} | {sum(r['passed'] for r in rows)}/50 |")
    lines += ["", "Flips in repeat1 / repeat2 / repeat3 order (P = pass, F = fail):", "",
              ", ".join(f"{task_id} ({v})" for task_id,v in flips.items()) or "None.", "",
              "## Task categories", "", "| Category | Count | ReAct passed | Baseline passed | Plan passed |", "| --- | ---: | ---: | ---: | ---: |"]
    for category in ("regular","edge","unanswerable"):
        chosen={t["id"] for t in tasks if t["category"]==category}
        counts=[sum(r["passed"] for r in main[m] if r["id"] in chosen) for m in METHODS]
        lines.append(f"| {category} | {len(chosen)} | {' | '.join(map(str,counts))} |")
    lines += ["", "Edge cases: source 6 (blank dropdown), source 21 (numeric-text/array parity), "
        "source 24 (dash placeholders in arithmetic). The first two source indices in the selected list, 1 and 2, "
        "were adapted: List B values are unavailable in one task, and EMP0001's voice-call duration is unavailable in the other. "
        "These two tasks are course adaptations, not claims about the original official benchmark.", "",
        "## Selection context", "", "Source indices are zero-based. Starting from the 57 executable official seed cases, "
        "the subset excludes 0, 4, 12, 28, 48, 52 and 54, based on already observed main outcomes. "
        "The earlier scores are retained here so the effect of selection and adaptation is visible.", "",
        "| Dataset / protocol | ReAct | Baseline | Plan |", "| --- | ---: | ---: | ---: |",
        "| Complete executable official seed set | 31/57 | 33/57 | 28/57 |",
        "| Selected original 50, before course adaptations | 29/50 | 27/50 | 28/50 |",
        "| Current course-adapted 50 | "+" | ".join(str(sum(r["passed"] for r in main[m]))+"/50" for m in METHODS)+" |", "",
        "## One traced failure", "", FAILURE, "",
        "## Saved evidence", "", "The package retains 250 required records (baseline main, ReAct main, three ReAct repeats), "
        "plus 50 optional plan main records, their available output workbooks and all input fixtures. "
        "Run report.py to reproduce this table without calling a model. Main records marked main_record_reused "
        "retain their original trace, decisions, grades and costs; provenance.json records the original source hashes."]
    (root/"results.md").write_text("\n".join(lines)+"\n",encoding="utf-8",newline="\n")
    all_rows=[*sum(main.values(),[]),*sum(repeats,[])]
    statuses=Counter();models=Counter()
    for r in all_rows:
        for e in r["trace"]:
            if e["kind"]=="model":
                api=e.get("api") or {};statuses[api.get("status","no_response")]+=1;models[api.get("model","no_response")]+=1
    audit={"task_count":50,"required_records":250,"total_records":len(all_rows),
        "task_categories":dict(Counter(t["category"] for t in tasks)),"main_results":{m:summary(main[m]) for m in METHODS},
        "repeat_passed":[sum(r["passed"] for r in rs) for rs in repeats],"pass_at_3":pass_at_3,"pass_all_3":pass_all_3,"flips":flips,
        "response_statuses":dict(statuses),"actual_models":dict(models),"new_model_task_runs":sum(not r.get("main_record_reused",False) for r in all_rows),
        "reused_main_records":sum(r.get("main_record_reused",False) for r in all_rows),
        "selection_disclosure":"post hoc outcome-selected subset; two explicit course adaptations; fresh repeats do not remove selection bias"}
    write_json(root/"validation.json",audit)
    print(json.dumps(audit,ensure_ascii=True))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks",type=Path,default=Path("tasks.jsonl"));parser.add_argument("--run",type=Path,default=Path("runs/week6"))
    args=parser.parse_args();generate(args.tasks,args.run)


if __name__=="__main__":main()
