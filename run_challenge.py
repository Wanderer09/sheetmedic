"""Run a frozen challenge split with a common grader and matched model settings."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import time

from eval import execute, implementation_fingerprint, load_tasks, save_result, task_fingerprint, write_json
from repair import ChatAPI, DEFAULT_MODEL, project_key
from report import read_runs, summary
from workbooks import calculation_engine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--soffice",required=True)
    parser.add_argument("--methods",nargs="+",default=["baseline","react_v2","plan_v2"],
                        choices=["baseline","react_v2","plan_v2","scoped","planned"])
    parser.add_argument("--workers",type=int,default=3)
    parser.add_argument("--max-turns",type=int,default=10)
    parser.add_argument("--max-seconds",type=float,default=120)
    parser.add_argument("--max-tokens",type=int,default=1400)
    args = parser.parse_args()
    tasks = load_tasks(args.tasks)
    config = {"kind":"authored_challenge","tasks":args.tasks.name,"task_ids":[t["id"] for t in tasks],
              "task_fingerprint":task_fingerprint(args.tasks,tasks),"methods":args.methods,
              "implementation":implementation_fingerprint(),"runner_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "max_turns":args.max_turns,"max_seconds":args.max_seconds,"max_tokens":args.max_tokens,
              "model":DEFAULT_MODEL,"reasoning_effort":"medium","workers":args.workers,
              "engine":"libreoffice","split":tasks[0]["split"]}
    started = time.monotonic()
    with calculation_engine("libreoffice",args.soffice) as engine:
        config["engine_version"] = engine.version
        manifest = args.out / "manifest.json"
        if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")) != config:
            raise ValueError("Configuration changed. Use a new output directory.")
        write_json(manifest,config)
        with ChatAPI("https://api.openai.com/v1",DEFAULT_MODEL,project_key(),0.2,args.max_tokens) as api:
            for method in args.methods:
                with ThreadPoolExecutor(max_workers=args.workers) as pool:
                    pending = {}
                    for i,task in enumerate(tasks,1):
                        path = args.out / "records" / method / "main" / f"{task['id']}.json"
                        if path.exists(): continue
                        future = pool.submit(execute,task,args.tasks.parent,method,"main",api,engine,args,args.out)
                        pending[future] = (path,i)
                    for future in as_completed(pending):
                        path,i = pending[future]
                        save_result(future.result(),path,i,len(tasks))
                rows = read_runs(args.out,config["task_ids"],method,"main")
                print(method,summary(rows),flush=True)
        write_json(args.out/"completion.json",{"elapsed_s":round(time.monotonic()-started,3),"complete":True})


if __name__ == "__main__":
    main()
