"""Finish only missing seed records under an existing frozen official manifest."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import time

from eval import SESSIONS, write_json
from official_data import ROOT, enable_functions
from official_engine import OfficialArrayEngine
from official_eval import METHODS, OfficialPlannedSession, OfficialReActSession, execute_official, read_inputs, runtime_fingerprint
from repair import ChatAPI, project_key
from report import read_runs, summary
from workbooks import calculation_engine


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True);parser.add_argument("--soffice",required=True)
    args=parser.parse_args();config=json.loads((args.out/"manifest.json").read_text(encoding="utf-8"))
    if runtime_fingerprint()!=config["runtime_fingerprint"]:raise ValueError("Frozen runtime changed")
    enable_functions();SESSIONS.update(react=OfficialReActSession,plan=OfficialPlannedSession)
    audit,tasks=read_inputs()
    args.max_turns=config["max_turns"];args.max_seconds=config["max_seconds"];args.max_tokens=config["max_tokens"]
    before={m:[t["id"] for t in tasks["seed"] if (args.out/"records"/m/"main"/f"{t['id']}.json").exists()] for m in METHODS}
    missing={m:[t["id"] for t in tasks["seed"] if t["id"] not in before[m]] for m in METHODS}
    started=time.monotonic()
    write_json(args.out/"seed_resume_control.json",{"scope":"seed_only","missing_before_resume":missing,
        "completed_records_unchanged":True,"interrupted_attempt_usage":"Unknown for incomplete tasks; not included in saved-run cost metrics",
        "resume_script_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    with calculation_engine("libreoffice",args.soffice) as base:
        engine=OfficialArrayEngine(base)
        if engine.version!=config["engine_version"]:raise ValueError("Engine changed")
        with ChatAPI("https://api.openai.com/v1",config["model"],project_key(),0.2,args.max_tokens) as api:
            for method in METHODS:
                selected=[t for t in tasks["seed"] if t["id"] in missing[method]]
                with ThreadPoolExecutor(max_workers=min(config["workers"],max(1,len(selected)))) as pool:
                    pending={pool.submit(execute_official,t,method,api,engine,args):t for t in selected}
                    for future in as_completed(pending):
                        row=future.result();write_json(args.out/"records"/method/"main"/f"{row['id']}.json",row)
                        print(method,row["id"],"PASS" if row["passed"] else "FAIL",flush=True)
                rows=read_runs(args.out,[t["id"] for t in tasks["seed"]],method,"main")
                print("seed",method,summary(rows),flush=True)
    write_json(args.out/"seed_completion.json",{"complete":True,"scope":"seed_only","source_count":59,
        "evaluated_per_method":len(tasks["seed"]),"record_count":59*3,"resume_elapsed_s":round(time.monotonic()-started,3),
        "synthetic_evaluation":"paused_by_user"})


if __name__=="__main__":main()
