"""Evaluate all compatible official rows, retaining a record for every source row."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import time

from eval import SESSIONS, execute, implementation_fingerprint, task_fingerprint, write_json
from official_data import ROOT, SOURCES, enable_functions, output_oracle
from official_engine import OfficialArrayEngine
from repair import ChatAPI, DEFAULT_MODEL
from report import read_runs, summary
from scoped_repair import REFERENCE, ScopeError
from verified_repair import VerifiedPlannedSession, VerifiedRepairSession
from workbooks import FUNCTIONS, calculation_engine, check_formula, same_value, temporary_workdir


METHODS=("baseline","react","plan")


class OfficialCandidateMixin:
    def check_candidate(self,formula):
        # The public benchmark includes a dormant self-reference inside IF.
        # Use execution to reject active cycles, matching the baseline engine,
        # rather than rejecting any textual mention of the output address.
        allowed={s.casefold() for s in self.read_sheets}
        for token in check_formula(formula):
            if token.subtype!="RANGE":continue
            name,sep,address=token.value.rpartition("!")
            sheet=name.removeprefix("'").removesuffix("'").replace("''", "'") if sep else self.request.sheet
            if sheet.casefold() not in allowed:raise ScopeError("Reference outside official workbook scope")
            if not REFERENCE.fullmatch(address):raise ScopeError("Use a direct reference in the official workbook")


class OfficialReActSession(OfficialCandidateMixin,VerifiedRepairSession):
    pass


class OfficialPlannedSession(OfficialCandidateMixin,VerifiedPlannedSession):
    pass


def read_inputs():
    audit=[json.loads(line) for line in (ROOT/"evidence/official_compatibility.jsonl").read_text(encoding="utf-8").splitlines()]
    counts={cohort:sum(r["cohort"]==cohort for r in audit) for cohort in SOURCES}
    if counts!={cohort:n for cohort,(filename,n) in SOURCES.items()}: raise ValueError("Incomplete official compatibility audit")
    tasks={}
    for cohort in SOURCES:
        path=ROOT/f"official_{cohort}_tasks.jsonl"
        tasks[cohort]=[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        if {t["id"] for t in tasks[cohort]}!={r["id"] for r in audit if r["cohort"]==cohort and r["runnable"]}:
            raise ValueError("Runnable IDs do not match compatibility records")
    return audit,tasks


def runtime_fingerprint():
    digest=hashlib.sha256(implementation_fingerprint().encode())
    for name in ("official_data.py","official_engine.py","official_eval.py"):
        digest.update(Path(__file__).with_name(name).read_bytes())
    return digest.hexdigest()


def exact_value(actual,expected):
    if expected is None or expected=="": return actual is None or actual==""
    if isinstance(actual,bool) or isinstance(expected,bool): return type(actual) is type(expected) and actual==expected
    return actual==expected


class TrackedAPI:
    def __init__(self,api): self.api=api;self.traces=[]
    def call(self,messages,tools,remaining,trace):
        if not any(t is trace for t in self.traces):self.traces.append(trace)
        return self.api.call(messages,tools,remaining,trace)
    def events(self):
        seen=set();events=[]
        for trace in self.traces:
            for event in trace:
                if id(event) not in seen:events.append(event);seen.add(id(event))
        return events


def execute_official(task,method,api,engine,args):
    tracked=TrackedAPI(api);start=time.monotonic()
    try:
        row=execute(task,ROOT,method,"main",tracked,engine,args,args.out)
        row.update(evaluated=True,compatible=True,cohort=task["cohort"],source_index=task["source_index"])
        visible=next((check for check in row["checks"] if check["input"]=="visible"),None)
        row["exact_match"]=bool(row["passed"] and visible and exact_value(visible["value"],task["expected"]))
        if row["passed"] and task["reference_output"]["shape"]!=[1,1]:
            import shutil
            with temporary_workdir("official-output-grade") as scratch:
                path=Path(scratch)/"output.xlsx";shutil.copyfile(args.out/row["workbook"],path)
                engine.calculate(path,[(task["sheet"],task["cell"])],save=True)
                observed=output_oracle(path,task["sheet"],task["cell"])
            expected=task["reference_output"]
            matched=observed["shape"]==expected["shape"] and all(same_value(a,b) for ar,br in zip(observed["values"],expected["values"]) for a,b in zip(ar,br))
            row["checks"].append({"input":"array_output","expected":expected,"actual":observed,"matched":matched})
            if not matched: row.update(passed=False,exact_match=False,grade_reason="Array output shape or values differed from the original reference.")
            else: row["exact_match"] &= all(exact_value(a,b) for ar,br in zip(observed["values"],expected["values"]) for a,b in zip(ar,br))
        return row
    except Exception as exc:
        events=tracked.events();turns=[e for e in events if e["kind"]=="model"]
        usage=[e.get("usage") or {} for e in turns]
        reason=f"Runtime exception retained as failure: {type(exc).__name__}: {exc}"
        return {"id":task["id"],"type":"exact","category":"official","cohort":task["cohort"],
                "source_index":task["source_index"],"method":method,"phase":"main","evaluated":True,"compatible":True,
                "passed":False,"exact_match":False,"grade_reason":reason,"checks":[],
                "decision":{"status":"error","formula":None,"reason":reason},"turns":len(turns),
                "tool_calls":sum(e["kind"]=="tool" for e in events),"transport_errors":sum(e["kind"]=="transport_error" for e in events),
                "latency_s":round(time.monotonic()-start,5),"grader_latency_s":0,
                "input_tokens":sum(u["prompt_tokens"] for u in usage) if usage and all("prompt_tokens" in u for u in usage) else None,
                "output_tokens":sum(u["completion_tokens"] for u in usage) if usage and all("completion_tokens" in u for u in usage) else None,
                "workbook":None,"trace":events}


def run(args):
    from repair import project_key
    enable_functions();SESSIONS.update(react=OfficialReActSession,plan=OfficialPlannedSession)
    audit,tasks=read_inputs()
    compatibility=json.loads((ROOT/"evidence/official_compatibility_summary.json").read_text(encoding="utf-8"))
    if sorted(FUNCTIONS)!=compatibility["public_supported_functions"]: raise ValueError("Public function contract changed after the audit")
    config={"model":DEFAULT_MODEL,"api_endpoint":"responses","reasoning_effort":"medium","max_tokens":args.max_tokens,
            "max_turns":args.max_turns,"max_seconds":args.max_seconds,"workers":args.workers,"methods":list(METHODS),
            "task_ids":[r["id"] for r in audit],"cohorts":compatibility["cohorts"],"source":compatibility["source"],
            "task_fingerprints":{c:task_fingerprint(ROOT/f"official_{c}_tasks.jsonl",ts) for c,ts in tasks.items()},
            "compatibility_sha256":hashlib.sha256((ROOT/"evidence/official_compatibility.jsonl").read_bytes()).hexdigest(),
            "runtime_fingerprint":runtime_fingerprint(),"public_supported_functions":sorted(FUNCTIONS),
            "grading":"Original execution grader, official workbook only; rel_tol=1e-9 abs_tol=1e-10; exact result reported separately"}
    started=time.monotonic()
    with calculation_engine("libreoffice",args.soffice) as base_engine:
        engine=OfficialArrayEngine(base_engine)
        config["engine_version"]=engine.version
        if engine.version!=compatibility["engine"]:raise ValueError("Engine differs from compatibility audit")
        manifest=args.out/"manifest.json"
        if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8"))!=config:
            raise ValueError("Configuration changed; use a fresh run directory")
        write_json(manifest,config)
        for source in audit:
            if source["runnable"]:continue
            for method in METHODS:
                path=args.out/"records"/method/"main"/f"{source['id']}.json"
                if not path.exists():
                    write_json(path,{"id":source["id"],"cohort":source["cohort"],"source_index":source["source_index"],
                        "method":method,"phase":"main","evaluated":False,"compatible":False,"passed":False,"exact_match":False,
                        "grade_reason":"Not evaluated: "+"; ".join(source["reasons"]),"trace":[],"checks":[],
                        "decision":{"status":"not_evaluated","formula":None,"reason":"; ".join(source["reasons"])},
                        "turns":0,"tool_calls":0,"transport_errors":0,"latency_s":0,"grader_latency_s":0,
                        "input_tokens":0,"output_tokens":0,"workbook":None})
        with ChatAPI("https://api.openai.com/v1",DEFAULT_MODEL,project_key(),0.2,args.max_tokens) as api:
            for cohort,group in tasks.items():
                for method in METHODS:
                    pending=[]
                    for t in group:
                        path=args.out/"records"/method/"main"/f"{t['id']}.json"
                        if not path.exists():pending.append((t,path))
                    completed=len(group)-len(pending)
                    with ThreadPoolExecutor(max_workers=args.workers) as pool:
                        futures={pool.submit(execute_official,t,method,api,engine,args):path for t,path in pending}
                        for future in as_completed(futures):
                            path=futures[future];row=future.result();write_json(path,row);completed+=1
                            if completed%20==0 or completed==len(group):
                                print(f"{cohort}/{method}: {completed}/{len(group)} saved",flush=True)
                    rows=read_runs(args.out,[t["id"] for t in group],method,"main")
                    print(cohort,method,summary(rows),flush=True)
        for method in METHODS:read_runs(args.out,config["task_ids"],method,"main")
        if runtime_fingerprint()!=config["runtime_fingerprint"]:raise RuntimeError("Runtime changed during the experiment")
        write_json(args.out/"completion.json",{"complete":True,"record_count":3*len(audit),
                  "evaluated_count":3*sum(len(ts) for ts in tasks.values()),"elapsed_s":round(time.monotonic()-started,3)})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--soffice",required=True);parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--workers",type=int,default=6);parser.add_argument("--max-turns",type=int,default=10)
    parser.add_argument("--max-seconds",type=float,default=120);parser.add_argument("--max-tokens",type=int,default=1400)
    run(parser.parse_args())
