"""Report the preselected official synthetic subset without pooling it with seeds."""

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

from eval import task_fingerprint, write_json
from official_data import ROOT, SOURCE
from official_eval import METHODS, read_inputs, runtime_fingerprint
from official_synthetic200 import SELECTION
from report import read_runs, summary


LABELS=("单次 baseline","ReAct","plan-test-replan")


def generate(run_dir):
    selection=json.loads(SELECTION.read_text(encoding="utf-8"))
    config=json.loads((run_dir/"manifest.json").read_text(encoding="utf-8"))
    control=json.loads((run_dir/"synthetic200_control.json").read_text(encoding="utf-8"))
    completion=json.loads((run_dir/"synthetic200_completion.json").read_text(encoding="utf-8"))
    if not completion["complete"] or completion["record_count"]!=600:raise ValueError("The selected evaluation is incomplete")
    if runtime_fingerprint()!=config["runtime_fingerprint"]:raise ValueError("Runtime changed since evaluation")
    if hashlib.sha256(SELECTION.read_bytes()).hexdigest()!=control["selection_sha256"]:raise ValueError("Selection changed")
    ids=[r["id"] for r in selection["selected"]]
    if len(ids)!=200 or len(set(ids))!=200 or ids!=control["task_ids"]:raise ValueError("Selection identity mismatch")
    audit,tasks=read_inputs()
    for cohort,group in tasks.items():
        if task_fingerprint(ROOT/f"official_{cohort}_tasks.jsonl",group)!=config["task_fingerprints"][cohort]:
            raise ValueError("Official inputs changed")
    selected_meta={r["id"]:r for r in selection["selected"]}
    rows={m:read_runs(run_dir,ids,m,"main") for m in METHODS}
    source=json.loads((SOURCE/"FoRepBenchmarks.json").read_text(encoding="utf-8"))
    statuses=Counter();models=Counter();incomplete=[];all_rows=[]
    for method,group in rows.items():
        if any(not r["evaluated"] or r["cohort"]!="synthetic" for r in group):raise ValueError("Unexpected cohort or non-evaluation")
        for r in group:
            for e in r["trace"]:
                if e["kind"]!="model":continue
                api=e.get("api") or {};statuses[api.get("status","no_response")]+=1;models[api.get("model","no_response")]+=1
                if api.get("status")=="incomplete":incomplete.append({"id":r["id"],"method":method,"turn":e.get("turn"),"details":api.get("incomplete_details")})
            all_rows.append({k:r.get(k) for k in ("id","source_index","method","passed","exact_match","grade_reason","decision",
                            "turns","tool_calls","transport_errors","latency_s","grader_latency_s","input_tokens","output_tokens")})
    if any(model not in ("gpt-6.1-sol","no_response") for model in models):raise ValueError("Unexpected response model")
    unselected={}
    for method in METHODS:
        other=[]
        for p in (run_dir/"records"/method/"main").glob("official_synthetic_*.json"):
            r=json.loads(p.read_text(encoding="utf-8"))
            if r["id"] not in selected_meta and r.get("evaluated"):other.append(r["id"])
        unselected[method]=other
    if any(unselected.values()):raise ValueError("Unselected synthetic samples were evaluated")
    seed_audit=json.loads((ROOT/"evidence/official_seed_results_audit.json").read_text(encoding="utf-8"))
    for old in seed_audit["records"]:
        current=json.loads((run_dir/"records"/old["method"]/"main"/f"{old['id']}.json").read_text(encoding="utf-8"))
        if any(current.get(k)!=v for k,v in old.items()):raise ValueError("Published seed result changed")
    counts={m:sum(r["passed"] for r in rows[m]) for m in METHODS}
    lines=["# 官方合成集：优先难度的 200 题评测", "",
           "本次从已完成兼容性检查的 583 条可运行官方合成样本中，按预先固定的难度规则选取 200 条。"
           "不含种子集或自编题。其余 383 条可运行合成样本保持暂停，35 条参考公式不可执行的原因保留在原兼容性明细。", "",
           "官方 difficulty_level_human 字段中，全部可运行样本为 medium 215 条、easy 368 条，没有 hard；"
           "difficulty_level_LLM 字段全部为 easy。选中 200 条全部为 medium，同级按错误公式的函数嵌套、函数数量、"
           "长度和不同引用数量排序，最后按源索引破同分。名单在任何合成样本模型调用前固定，"
           "见 [200 题名单与规则](OFFICIAL_SYNTHETIC200_SELECTION.md)。这些字段是原文件标签，不证明每道题都需要多步推理。", "",
           "## 实现和评分", "",
           "沿用种子集的固定实现与配置：GPT-6.1 Sol、Responses API、medium reasoning，单次响应上限 1,400 token。"
           "baseline 每题一次请求，ReAct 与 plan 每题最多 10 次请求、120 秒，计划阶段计入轮数，并发为 6。"
           "baseline 获得完整工作簿，Agent 可读取全部声明的支持工作表。", "",
           "三种方法使用同一 LibreOffice 数组执行方式和评分器，对照原参考公式在原始工作簿上的结果。"
           "数值容差保持 rel=1e-9、abs=1e-10，精确结果相等数另列。未修改用户问题、参考公式逻辑或评分规则，"
           "不增加自编评分题，不根据结果重选样本或复跑质量失败。Agent 自建 probe 与评分侧 oracle 分离。", "",
           "## 200 题结果", "", "| 方法 | 通过数 | 本子集准确率 | 精确结果相等数 |", "| --- | ---: | ---: | ---: |"]
    for method,label in zip(METHODS,LABELS):
        lines.append(f"| {label} | {counts[method]}/200 | {counts[method]/200:.1%} | {sum(r['exact_match'] for r in rows[method])} |")
    lines += ["", "该表只描述选中的 200 题，不是全部 618 条合成样本的准确率。种子集报告保留不变，两个集合不混合计分。"
              "每题每方案仅运行一次，未计算重复运行的 pass@3 或 pass^3。", "",
              "## 原始错误类型分布与结果", "", "| 错误类型 | 本次数量 | baseline 通过 | ReAct 通过 | plan 通过 |", "| --- | ---: | ---: | ---: | ---: |"]
    for error,n in sorted(selection["selected_error_counts"].items()):
        error_ids={i for i,meta in selected_meta.items() if error in meta["published_errors"]}
        values=[sum(r["passed"] for r in rows[m] if r["id"] in error_ids) for m in METHODS]
        lines.append(f"| {error} | {n} | {' | '.join(map(str,values))} |")
    lines += ["", "## 最终状态与运行代价", "", "| 方法 | 最终提交公式 | 请求澄清 | 未解决 / 无效 / 错误 | 平均轮数 | 平均延迟 / 秒 | p95 / 秒 | 平均 token |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    decision_counts={}
    for method,label in zip(METHODS,LABELS):
        decision_counts[method]=dict(Counter(r["decision"]["status"] for r in rows[method]))
        formula=sum(r["decision"]["status"]=="repair" for r in rows[method])
        needs=sum(r["decision"]["status"]=="needs_info" for r in rows[method])
        metrics=summary(rows[method])
        lines.append(f"| {label} | {formula} | {needs} | {200-formula-needs} | {' | '.join(metrics[1:])} |")
    lines += ["", "延迟包含模型与工具执行，不含独立评分；p95 为 nearest-rank。所有选中样本都计入分母。"
              "失败、请求澄清、预算耗尽和服务异常均保留。平均 token 使用日志中有完整用量的运行，覆盖数列于表中。", "",
              "## 与 baseline 的逐题对应", "", "| Agent | 双方通过 | 仅 Agent 通过 | 仅 baseline 通过 | 双方失败 |", "| --- | ---: | ---: | ---: | ---: |"]
    pairs={}
    for method,label in zip(METHODS[1:],LABELS[1:]):
        paired={k:[] for k in ("both_pass","agent_only","baseline_only","both_fail")}
        for b,r in zip(rows["baseline"],rows[method],strict=True):
            key=("both_pass" if b["passed"] else "agent_only") if r["passed"] else ("baseline_only" if b["passed"] else "both_fail")
            paired[key].append(r["id"])
        pairs[method]=paired;lines.append(f"| {label} | {' | '.join(str(len(v)) for v in paired.values())} |")
    lines += ["", "## 如何解释低通过率", "",
              "当前输出协议允许在必要信息缺失时返回 needs_info，而官方样本的评分目标是一次提交参考结果一致的公式。"
              "不少题目只说避免除零或修复查找错误，没有明确指定异常时返回空白、0 或文字。请求澄清在当前交互产品中可以合理，"
              "但在本次固定单轮公式指标下仍为失败。不能将这些记录从分母移除，也没有把任何一种 fallback 事后都算通过。", "",
              "原数据也可能存在参考公式与文字需求不一致的情况。例：官方源索引 14 的问题要求查找产品 E 的价格，"
              "原表价格列为 B、数量列为 C，但参考公式返回 C 列的 2；baseline 返回 B 列的 20，按参考执行指标被判失败。"
              "此例只用于说明评价边界，没有修改主表分数或参考答案。原始字段摘录见结果审计。", "",
              "因此，本次结果衡量的是当前交互式修复协议与官方参考输出的吻合度，不能直接等同于真实业务修复正确率，"
              "也不是论文原始 Calc.ts 与原始提示词的完整复现。该子集有 156 道除零题，不能泛化为各种公式错误的均衡表现。", "",
              f"留存日志包含 {sum(statuses.values())} 次模型响应：{dict(statuses)}。实际响应模型：{dict(models)}。"
              f"整个选中子集运行耗时 {completion['elapsed_s']:.1f} 秒，保存 600 条方法记录。", "",
              "完整逐题明细见 [CSV](evidence/official_synthetic200_results.csv) 和 [JSON 审计](evidence/official_synthetic200_results_audit.json)。"
              "原始模型轨迹和输出工作簿保留在本地 runs/official-gpt61sol，未选中样本没有调用模型。"]
    example=source[14]
    excerpt={k:example[k] for k in ("utterance","faulty_formula","correct_formula","data")}
    write_json(ROOT/"evidence/official_synthetic200_results_audit.json",{"selection":selection,"config":config,
        "completion":completion,"counts":counts,"decision_statuses":decision_counts,"response_statuses":dict(statuses),
        "actual_models":dict(models),"incomplete_responses":incomplete,"paired":pairs,"records":all_rows,
        "unselected_evaluations":unselected,"seed_results_match_previous_audit":True,"reference_example_source_index_14":excerpt})
    with (ROOT/"evidence/official_synthetic200_results.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        fields=["id","source_index","method","passed","exact_match","decision_status","grade_reason","turns","latency_s","input_tokens","output_tokens"]
        writer=csv.DictWriter(stream,fieldnames=fields,lineterminator="\n");writer.writeheader()
        for r in all_rows:writer.writerow({k:r["decision"]["status"] if k=="decision_status" else r.get(k) for k in fields})
    (ROOT/"OFFICIAL_SYNTHETIC200_RESULTS.md").write_text("\n".join(lines)+"\n",encoding="utf-8",newline="\n")
    print(json.dumps({"counts":counts,"response_statuses":dict(statuses),"models":dict(models)},ensure_ascii=True))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--run",type=Path,required=True)
    generate(parser.parse_args().run)
