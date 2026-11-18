"""One-script Week 6 evaluation: matched mains and three independent ReAct repeats."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import time

from eval import SESSIONS, execute, task_fingerprint, write_json
from official_data import enable_functions
from official_engine import OfficialArrayEngine
from official_eval import OfficialPlannedSession, OfficialReActSession, TrackedAPI, runtime_fingerprint
from repair import ChatAPI, project_key
from report import read_runs, summary
from workbooks import calculation_engine


METHODS=("baseline","react","plan")
PHASES=[*( (m,"main") for m in METHODS),*(("react",f"repeat{i}") for i in range(1,4))]


def load_course_tasks(path):
    tasks=[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(tasks)!=50 or len({t["id"] for t in tasks})!=50:raise ValueError("Exactly 50 unique tasks are required")
    counts=Counter(t["category"] for t in tasks)
    if counts["edge"]<3 or sum(t["type"]=="unanswerable" for t in tasks)<2:raise ValueError("Need at least three edges and two unanswerable tasks")
    for t in tasks:
        if not (path.parent/t["workbook"]).is_file():raise ValueError(f"Missing workbook: {t['id']}")
        if t["type"]=="exact" and "expected" not in t:raise ValueError("Missing known answer")
        if t["type"]=="unanswerable" and not (t.get("rubric") and t.get("evidence_patterns")):raise ValueError("Missing rubric")
    return tasks


def run_task(task,task_dir,method,phase,api,engine,args):
    tracked=TrackedAPI(api);started=time.monotonic()
    try:row=execute(task,task_dir,method,phase,tracked,engine,args,args.out)
    except Exception as exc:
        events=tracked.events();turns=[e for e in events if e["kind"]=="model"]
        usage=[e.get("usage") or {} for e in turns]
        reason=f"Retained execution failure: {type(exc).__name__}: {exc}"
        row={"id":task["id"],"type":task["type"],"category":task["category"],"method":method,"phase":phase,
             "passed":False,"grade_reason":reason,"checks":[],"decision":{"status":"error","formula":None,"reason":reason},
             "turns":len(turns),"tool_calls":sum(e["kind"]=="tool" for e in events),
             "transport_errors":sum(e["kind"]=="transport_error" for e in events),"latency_s":round(time.monotonic()-started,5),
             "grader_latency_s":0,"input_tokens":sum(u["prompt_tokens"] for u in usage) if usage and all("prompt_tokens" in u for u in usage) else None,
             "output_tokens":sum(u["completion_tokens"] for u in usage) if usage and all("completion_tokens" in u for u in usage) else None,
             "workbook":None,"trace":events}
    row["source_index"]=task["source"]["index"]
    row["course_adaptation"]=task.get("course_adaptation",False)
    row["main_record_reused"]=False
    return row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks",type=Path,default=Path("tasks.jsonl"))
    parser.add_argument("--out",type=Path,default=Path("runs/week6"))
    parser.add_argument("--soffice",default="soffice")
    parser.add_argument("--phase",choices=("all","main","repeats"),default="all")
    parser.add_argument("--workers",type=int,default=6)
    parser.add_argument("--max-turns",type=int,default=10)
    parser.add_argument("--max-seconds",type=float,default=120)
    parser.add_argument("--max-tokens",type=int,default=1400)
    args=parser.parse_args()
    enable_functions();SESSIONS.update(react=OfficialReActSession,plan=OfficialPlannedSession)
    tasks=load_course_tasks(args.tasks);ids=[t["id"] for t in tasks]
    provenance=json.loads((args.tasks.parent/"provenance.json").read_text(encoding="utf-8"))
    expected_runtime=provenance["source_runtime_fingerprint"]
    if runtime_fingerprint()!=expected_runtime:raise ValueError("Frozen model runtime changed")
    config={"model":"gpt-6.1-sol","api_endpoint":"responses","reasoning_effort":"medium","temperature":None,
            "primary_agent":"react","methods":list(METHODS),"task_ids":ids,"tasks":args.tasks.name,
            "task_fingerprint":task_fingerprint(args.tasks,tasks),"source_runtime_fingerprint":expected_runtime,
            "course_driver_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "provenance_sha256":hashlib.sha256((args.tasks.parent/"provenance.json").read_bytes()).hexdigest(),
            "max_turns":args.max_turns,"max_seconds":args.max_seconds,"max_tokens":args.max_tokens,"workers":args.workers}
    start=time.monotonic()
    with calculation_engine("libreoffice",args.soffice) as base:
        engine=OfficialArrayEngine(base);config.update(engine="libreoffice",engine_version=engine.version)
        if engine.version!=provenance["source_engine_version"]:raise ValueError("Use the frozen calculation-engine version")
        manifest=args.out/"manifest.json"
        if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8"))!=config:raise ValueError("Output configuration differs; use a fresh directory")
        write_json(manifest,config)
        selected=[p for p in PHASES if args.phase=="all" or (p[1]=="main")== (args.phase=="main")]
        with ChatAPI("https://api.openai.com/v1",config["model"],project_key(),0.2,args.max_tokens) as api:
            for method,phase in selected:
                missing=[t for t in tasks if not (args.out/"records"/method/phase/f"{t['id']}.json").exists()]
                done=50-len(missing)
                with ThreadPoolExecutor(max_workers=args.workers) as pool:
                    pending={pool.submit(run_task,t,args.tasks.parent,method,phase,api,engine,args):t for t in missing}
                    for future in as_completed(pending):
                        row=future.result();write_json(args.out/"records"/method/phase/f"{row['id']}.json",row);done+=1
                        if done%10==0 or done==50:print(f"{method}/{phase}: {done}/50 saved",flush=True)
                rows=read_runs(args.out,ids,method,phase)
                print(method,phase,summary(rows),flush=True)
    if all((args.out/"records"/m/p/f"{i}.json").exists() for m,p in PHASES for i in ids):
        write_json(args.out/"completion.json",{"complete":True,"record_count":300,"primary_required_records":250,
            "extra_plan_main_records":50,"new_elapsed_s":round(time.monotonic()-start,3)})


if __name__=="__main__":main()
