"""Freeze a difficulty-prioritized 200-row official synthetic subset and evaluate it."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from openpyxl.formula import Tokenizer

from eval import SESSIONS, task_fingerprint, write_json
from official_data import ROOT, SOURCE, enable_functions
from official_engine import OfficialArrayEngine
from official_eval import METHODS, OfficialPlannedSession, OfficialReActSession, execute_official, read_inputs, runtime_fingerprint
from repair import ChatAPI, project_key
from report import read_runs, summary
from workbooks import FUNCTIONS, calculation_engine


SELECTION = ROOT/"evidence/official_synthetic200_selection.json"
LEVELS={"hard":2,"medium":1,"easy":0}


def complexity(expression):
    depth=maximum=calls=0;refs=set();parse_error=None
    try:
        for token in Tokenizer(expression).items:
            if token.type=="FUNC" and token.subtype=="OPEN":
                depth+=1;maximum=max(maximum,depth);calls+=1
            elif token.type=="FUNC" and token.subtype=="CLOSE":depth-=1
            elif token.subtype=="RANGE":refs.add(token.value)
    except Exception as exc:parse_error=str(exc)
    return {"function_nesting_depth":maximum,"function_calls":calls,"distinct_references":len(refs),
            "formula_length":len(expression),"tokenizer_error":parse_error}


def ranking(row):
    c=row["complexity"]
    return (LEVELS[row["difficulty_field_value"]],c["function_nesting_depth"],c["function_calls"],
            c["formula_length"],c["distinct_references"],-row["source_index"])


def make_selection(run_dir):
    original=json.loads((run_dir/"manifest.json").read_text(encoding="utf-8"))
    audit,tasks=read_inputs()
    source=SOURCE/"FoRepBenchmarks.json";raw=json.loads(source.read_text(encoding="utf-8"))
    expected=next(f["sha256"] for f in original["source"]["files"] if f["file"]==source.name)
    if hashlib.sha256(source.read_bytes()).hexdigest()!=expected:raise ValueError("Official synthetic source changed")
    eligible={r["source_index"]:r for r in audit if r["cohort"]=="synthetic" and r["runnable"]}
    candidates=[]
    for i,r in eligible.items():
        level=str(raw[i].get("difficulty_level_human","")).strip().lower()
        if level not in LEVELS:raise ValueError(f"Unknown difficulty label at source row {i}")
        candidates.append({"id":r["id"],"source_index":i,"difficulty_field_value":level,
            "difficulty_level_LLM":raw[i].get("difficulty_level_LLM"),"published_errors":raw[i]["runtime_errors"],
            "complexity":complexity(r["faulty_expression"]),"compatibility_warnings":r["warnings"]})
    selected=sorted(candidates,key=ranking,reverse=True)[:200]
    if len(selected)!=200:raise ValueError("Fewer than 200 compatible official samples")
    if SELECTION.exists():
        frozen=json.loads(SELECTION.read_text(encoding="utf-8"))
        if frozen["selected"]!=selected or frozen["source_sha256"]!=expected:raise ValueError("Frozen selection changed")
        return frozen
    # Fix the subset before looking at any synthetic model outcome.
    for method in METHODS:
        for path in (run_dir/"records"/method/"main").glob("official_synthetic_*.json"):
            if json.loads(path.read_text(encoding="utf-8")).get("evaluated"):
                raise ValueError("Synthetic outcomes already exist; do not create a retrospective selection")
    frozen={"created_at":datetime.now(timezone.utc).isoformat(),"source_revision":original["source"]["revision"],
        "source_sha256":expected,"official_synthetic_count":len(raw),"compatible_pool_count":len(candidates),
        "difficulty_field":"difficulty_level_human","difficulty_priority":["hard","medium","easy"],
        "tie_break":"descending faulty-formula function nesting, function calls, formula length, distinct references; ascending source index",
        "compatible_difficulty_counts":dict(Counter(r["difficulty_field_value"] for r in candidates)),
        "selected_difficulty_counts":dict(Counter(r["difficulty_field_value"] for r in selected)),
        "selected_error_counts":dict(Counter(e for r in selected for e in r["published_errors"])),
        "count":200,"selected":selected,"other_compatible_samples":"remain paused"}
    write_json(SELECTION,frozen)
    lines=["# 官方合成集：优先难度的 200 题名单", "", "名单在任何合成样本的模型调用之前固定。"
           "官方文件没有 hard 样本；可运行集合中 medium 有 215 条、easy 有 368 条。"
           "difficulty_level_LLM 全部为 easy，本次使用 difficulty_level_human 字段排序，不假定两个字段等价。", "",
           "全部选中样本均为 medium。同级按错误公式的函数嵌套深度、函数数量、公式长度、不同引用数量降序，"
           "最后按原始索引升序。结构指标只用于同标签排序，不等同于人工证明的语义难度。未读取任何模型评测结果来选择样本。", "",
           "选中样本的错误类型分布："+str(frozen["selected_error_counts"])+"。本子集不是对全部 618 题的随机抽样。", "",
           "| 排名 | 官方源索引（从0计） | 任务 ID | 难度字段 | 函数嵌套 | 函数数 | 公式长度 |", "| ---: | ---: | --- | --- | ---: | ---: | ---: |"]
    for i,r in enumerate(selected,1):
        c=r["complexity"]
        lines.append(f"| {i} | {r['source_index']} | {r['id']} | {r['difficulty_field_value']} | {c['function_nesting_depth']} | {c['function_calls']} | {c['formula_length']} |")
    (ROOT/"OFFICIAL_SYNTHETIC200_SELECTION.md").write_text("\n".join(lines)+"\n",encoding="utf-8",newline="\n")
    return frozen


def run(args,selection):
    config=json.loads((args.out/"manifest.json").read_text(encoding="utf-8"))
    if runtime_fingerprint()!=config["runtime_fingerprint"]:raise ValueError("Frozen runtime changed since the seed evaluation")
    enable_functions();SESSIONS.update(react=OfficialReActSession,plan=OfficialPlannedSession)
    if sorted(FUNCTIONS)!=config["public_supported_functions"]:raise ValueError("Public function contract changed")
    audit,tasks=read_inputs()
    for cohort,group in tasks.items():
        if task_fingerprint(ROOT/f"official_{cohort}_tasks.jsonl",group)!=config["task_fingerprints"][cohort]:
            raise ValueError("Official tasks or input fixtures changed")
    lookup={t["id"]:t for t in tasks["synthetic"]};selected=[lookup[r["id"]] for r in selection["selected"]]
    args.max_turns=config["max_turns"];args.max_seconds=config["max_seconds"];args.max_tokens=config["max_tokens"]
    control={"scope":"official_synthetic_selected_200","selection_sha256":hashlib.sha256(SELECTION.read_bytes()).hexdigest(),
        "task_ids":[t["id"] for t in selected],"runtime_fingerprint":config["runtime_fingerprint"],
        "runner_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),"workers":config["workers"],
        "other_synthetic_samples":"remain paused","seed_results":"preserved"}
    path=args.out/"synthetic200_control.json"
    if path.exists() and json.loads(path.read_text(encoding="utf-8"))!=control:raise ValueError("Subset run configuration changed")
    write_json(path,control);started=time.monotonic()
    with calculation_engine("libreoffice",args.soffice) as base:
        engine=OfficialArrayEngine(base)
        if engine.version!=config["engine_version"]:raise ValueError("Calculation engine changed")
        with ChatAPI("https://api.openai.com/v1",config["model"],project_key(),0.2,args.max_tokens) as api:
            for method in METHODS:
                missing=[t for t in selected if not (args.out/"records"/method/"main"/f"{t['id']}.json").exists()]
                done=len(selected)-len(missing)
                with ThreadPoolExecutor(max_workers=config["workers"]) as pool:
                    pending={pool.submit(execute_official,t,method,api,engine,args):t for t in missing}
                    for future in as_completed(pending):
                        row=future.result();write_json(args.out/"records"/method/"main"/f"{row['id']}.json",row);done+=1
                        if done%20==0 or done==200:print(f"synthetic200/{method}: {done}/200 saved",flush=True)
                rows=read_runs(args.out,control["task_ids"],method,"main")
                print(method,summary(rows),flush=True)
    if runtime_fingerprint()!=config["runtime_fingerprint"]:raise RuntimeError("Runtime changed during this run")
    write_json(args.out/"synthetic200_completion.json",{"complete":True,"scope":control["scope"],"selected_count":200,
        "record_count":600,"elapsed_s":round(time.monotonic()-started,3),"other_synthetic_samples":"remain paused"})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True);parser.add_argument("--soffice")
    parser.add_argument("--select-only",action="store_true");args=parser.parse_args()
    selection=make_selection(args.out)
    print("Frozen selection:",selection["selected_difficulty_counts"],selection["selected_error_counts"],flush=True)
    if not args.select_only:
        if not args.soffice:parser.error("--soffice is required for model evaluation")
        run(args,selection)
