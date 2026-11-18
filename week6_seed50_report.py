"""Rebuild the Seed50 Week 6 submission report from complete saved records."""

import argparse
from collections import Counter
import json
from pathlib import Path

from eval import write_json
from report import read_runs, summary


METHODS=("react","baseline","plan")
LABELS=("SheetMedic ReAct","Single-call baseline","Plan")
FAILURE=(
    "In `official_seed_020`, ReAct should extract `157FS` from `2175 - text is here 157FS`. "
    "At turn 2, it took the text after a hyphen and returned ` text is here 157FS`. "
    "At turn 3, it tested a two-hyphen example using an expected answer that still included a leading space. "
    "That test passed, so the agent kept the wrong formula. The mistake was the extraction rule; "
    "the test repeated it instead of checking the required identifier. "
    "[Trace](evidence/week6_seed50_failure.json)."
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
    lines=["# SheetMedic Evaluation Results", "",
        "Team: Steven Wang (NetID: zywang26); Cris Liang (NetID: lb5601146)", "",
        "We selected 50 tasks after reviewing the earlier results on 57 executable FoRepBench seed cases. "
        "Two tasks were adapted by removing necessary inputs. The set contains 45 regular tasks, three edge cases "
        "and two unanswerable tasks. These scores describe this selected course set.", "",
        "All methods use GPT-6.1 Sol (medium reasoning) and LibreOffice 26.2.4.2. "
        "ReAct is our main agent; Plan is an additional variant. Baseline makes one model call. "
        "Agents can make up to 10 calls per task, with a 120-second limit.", "",
        "We reused the main runs for the 48 unchanged tasks and reran all methods on the two adapted tasks. "
        "The three ReAct repeats are fresh runs on all 50 tasks.", "",
        "## Main results", "",
        "All methods use the same grader. A repair must match the reference output and leave other cells unchanged. "
        "Unanswerable tasks require a specific request for missing information without editing the workbook.", "",
        "| Metric | "+" | ".join(LABELS)+" |","| --- | ---: | ---: | ---: |"]
    for n,label in enumerate(("Accuracy","Average turns","Mean latency (s)","p95 latency (s)","Average input + output tokens")):
        lines.append(f"| {label} | {' | '.join(summary(main[m])[n].split(' (50/50 with usage)')[0] for m in METHODS)} |")
    lines += ["", "One turn means one model request. Latency includes workbook operations and excludes grading; "
        "p95 uses nearest rank. Tokens include input and output across all turns. "
        "Main runs were collected in separate batches, so timing comparisons are approximate.", "",
        "## Three ReAct repeats", "", "Each repeat starts from the original workbook with a fresh conversation. "
        "The main run is excluded from pass@3 and pass^3.", "",
        "| Metric | SheetMedic ReAct |", "| --- | ---: |",
        f"| pass@3: at least one of three passes | {pass_at_3}/50 ({pass_at_3/50:.1%}) |",
        f"| pass^3: all three pass | {pass_all_3}/50 ({pass_all_3/50:.1%}) |",
        f"| Tasks that flip | {len(flips)}/50 |"]
    for i,rows in enumerate(repeats,1):lines.append(f"| Repeat {i} accuracy | {sum(r['passed'] for r in rows)}/50 |")
    lines += ["", "Flips, in repeat 1 / 2 / 3 order (P = pass, F = fail): "
              +(", ".join(f"`{task_id}` ({v})" for task_id,v in flips.items()) or "none")+".", "",
        "## Task selection", "",
        "Edge cases cover a blank dropdown (source 6), numbers stored as text (21), and dash placeholders (24). "
        "The two adapted tasks omit List B (1) and an employee's voice-call duration (2). "
        "Source indices are zero-based; full details are in `provenance.json`.", "",
        "For context, the earlier scores before these adaptations were:", "",
        "| Dataset | ReAct | Baseline | Plan |", "| --- | ---: | ---: | ---: |",
        "| Complete executable official seed set | 31/57 | 33/57 | 28/57 |",
        "| Selected original 50 | 29/50 | 27/50 | 28/50 |", "",
        "## Failure example", "", FAILURE, "",
        "Run `python report.py` in the submission folder to rebuild this report from the saved records without model calls."]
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
