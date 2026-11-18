"""Write separate official-cohort results and per-source-row diagnostics."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from official_data import ROOT, SOURCE, SOURCES
from official_eval import METHODS, read_inputs
from report import read_runs, summary
from eval import write_json


LABELS=("单次 baseline","ReAct","plan-test-replan")


def exclusion_explanation(row):
    error=row.get("reference_result",{}).get("error","")
    formula=row["raw_reference_formula"]
    if any("tokenizer" in w for w in row["warnings"]):return "参考公式语法/括号无法解析；引擎也返回错误。"
    if error=="Err:502" and "VALUE(" in formula.upper():return "参考公式的 VALUE 数值转换/参数在本引擎中失败。"
    if error=="#N/A":
        return "参考公式在当前输入上主动返回 NA() 错误。" if re.search(r"\bNA\s*\(",formula,re.I) else "参考公式的查找在当前数据中未找到匹配。"
    if error=="#DIV/0!":return "参考公式在当前数据上仍出现零分母/空数据聚合错误。"
    if error=="#NAME?":return "参考公式含本工作簿无法解析的名称或函数。"
    if error=="#VALUE!":return "参考公式在当前数据上仍出现类型、文本处理或算术错误。"
    if error=="Err:504":return "参考公式的函数参数调用被本引擎拒绝。"
    return "; ".join(row["reasons"])


def compatibility_report(audit,meta):
    lines=["# 官方 FoRepBench 全量兼容性检查", "", "检查对象为官方 59 条种子样本和 618 条合成样本，共 677 条。"
           "原始问题与公式保留，不修补参考答案，不添加自编替代题。源索引均从 0 开始，种子集另保留原始 seed ID。", "",
           f"固定源提交：{meta['source']['revision']}。计算环境：{meta['engine']}。", "",
           "| 集合 | 官方总数 | 参考公式可执行 | 不能执行 | 有警告的样本 |", "| --- | ---: | ---: | ---: | ---: |"]
    for cohort,label in (("seed","真实种子集"),("synthetic","合成集")):
        c=meta["cohorts"][cohort]
        lines.append(f"| {label} | {c['total']} | {c['runnable']} | {c['excluded']} | {c['warnings']} |")
    lines += ["", "首先检查了常规标量导入，然后发现种子集中的数组表达式会受到隐式交叉影响。"
              "最终统一使用单格数组执行方式，公式文本逻辑不变；该方式同样用于原坏公式、参考公式、模型试算和最终判分。"
              "例如 SUM(COUNTIF(...数组...)) 和 TEXTJOIN(IF(...)) 在数组方式下能够正常执行。原标量诊断另存，未据此排除这些题。", "",
              "这里的可执行表示能在当前环境运行官方参考表达式并得到可比较的结果，不表示人工证明了该答案符合业务意图。"
              "错误码未复现和官方缓存答案与当前计算不同的情况均单独记录；只要参考公式能执行，样本仍进入模型评测。", "",
              "## 逐题不能执行的原因", "", "| 集合 | 源索引 | 原 seed ID | 引擎结果 | 原因 |", "| --- | ---: | --- | --- | --- |"]
    for r in audit:
        if r["runnable"]:continue
        lines.append(f"| {r['cohort']} | {r['source_index']} | {r.get('original_seed_id') if r.get('original_seed_id') is not None else '—'} | {r.get('reference_result',{}).get('error','导入失败')} | {exclusion_explanation(r)} |")
    lines += ["", "所有 677 条记录（包括原始问题、原始及规范化公式、目标位置推断、单元格类型、坏公式结果、参考结果和警告）"
              "见 [JSONL](evidence/official_compatibility.jsonl)，便于筛选的明细见 [CSV](evidence/official_compatibility.csv)。", "",
              "## 官方缓存结果与引擎差异", "", "| 集合 | 源索引 | 官方缓存结果 | 当前执行结果 |", "| --- | ---: | --- | --- |"]
    for r in audit:
        if r.get("cached_reference_agrees") is False:
            cached=str(r["published_cached_reference"]).replace("|","\\|")
            actual=str(r["reference_result"]["value"]).replace("|","\\|")
            lines.append(f"| {r['cohort']} | {r['source_index']} | {cached!r} | {actual!r} |")
    lines += ["", "主评测以原始参考公式在当前引擎上的执行结果为 oracle；没有把缓存值替换成新的参考公式。"
              "缓存差异样本可单独分层解读，不能据此声称完整复现了论文的 Calc.ts 分数。"]
    (ROOT/"OFFICIAL_COMPATIBILITY.md").write_text("\n".join(lines)+"\n",encoding="utf-8",newline="\n")


def results_report(run_dir,audit,meta,*,seed_only=False):
    config=json.loads((run_dir/"manifest.json").read_text(encoding="utf-8"))
    selected={"seed":SOURCES["seed"]} if seed_only else SOURCES
    audit=[r for r in audit if r["cohort"] in selected]
    completion=json.loads((run_dir/("seed_completion.json" if seed_only else "completion.json")).read_text(encoding="utf-8"))
    if not completion["complete"] or completion["record_count"]!=3*len(audit):raise ValueError("The selected official run is incomplete")
    rows={m:read_runs(run_dir,[r["id"] for r in audit],m,"main") for m in METHODS}
    ids={r["id"]:r for r in audit};details=[];api_status=Counter();model_names=Counter();incomplete=[]
    lines=["# 官方 FoRepBench：GPT-6.1 Sol 三方案评测"+("（种子集）" if seed_only else ""), "",
           (("本报告保留官方 59 条种子样本阶段的固定结果。后续另测的合成 200 题见 [独立报告](OFFICIAL_SYNTHETIC200_RESULTS.md)，种子结果未重跑或混合计分。"
             if (run_dir/"synthetic200_completion.json").exists() else "本报告只包含官方 59 条种子样本。合成集只完成兼容性检查，模型评测按用户要求暂停。") if seed_only
            else "此次只使用官方原始数据，种子集与合成集分别统计。")+
           "模型为 GPT-6.1 Sol，Responses API、medium reasoning，每次响应上限 1,400 token。baseline 每题一次请求，"
           "ReAct 和计划式每题最多 10 次请求、120 秒，计划阶段计入预算；并发为 6。", "",
           "使用同一个执行评分器，对照官方参考公式在原始工作簿上的结果。数值容差保持 rel=1e-9、abs=1e-10，"
           "另报告精确结果相等的数量；此项未加入自编变动输入。Agent 自建 probe 的输入与预期来自模型，"
           "评分器的参考结果和官方正确公式未传给任何模型。", "",
           f"引擎：{config['engine_version']}。兼容性检查覆盖全部 677 条，详见 [逐题兼容性报告](OFFICIAL_COMPATIBILITY.md)。", "",
           "## 准确率和覆盖率", "",
           "准确率的分母是该集合中参考公式可执行的样本。覆盖口径保留官方原始总数，不能执行的样本不调用模型，"
           "每种方法仍保存 not_evaluated 记录及原因。它们没有从兼容性报告中删除。", "",
           "| 集合 | 官方总数 | 可评测数 | 方法 | 通过数 | 可评测准确率 | 通过数 / 官方总数 | 精确结果相等数 |",
           "| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |"]
    for cohort,(filename,total) in selected.items():
        for method,label in zip(METHODS,LABELS):
            group=[r for r in rows[method] if r["cohort"]==cohort and r["evaluated"]]
            passed=sum(r["passed"] for r in group);exact=sum(r["exact_match"] for r in group)
            lines.append(f"| {cohort} | {total} | {len(group)} | {label} | {passed} | {passed/len(group):.1%} | {passed}/{total}（{passed/total:.1%}） | {exact} |")
    lines += ["", "## 最终输出状态", "", "可用公式指系统接受并保存的最终公式；不是论文 Calc.ts 编译器的 Syntax Validity。"
              "可执行指该最终公式在原始工作簿上没有返回运行错误，结果仍可能与参考不符。", "",
              "| 集合 | 方法 | 最终提供可用公式 | 最终公式可执行 | 请求补充信息 | 未解决/无效/错误 |",
              "| --- | --- | ---: | ---: | ---: | ---: |"]
    for cohort in selected:
        for method,label in zip(METHODS,LABELS):
            group=[r for r in rows[method] if r["cohort"]==cohort and r["evaluated"]]
            usable=sum(r["decision"]["status"]=="repair" for r in group)
            executable=sum(r["decision"]["status"]=="repair" and any(c["input"]=="visible" and not c.get("error") for c in r["checks"]) for r in group)
            needs=sum(r["decision"]["status"]=="needs_info" for r in group)
            lines.append(f"| {cohort} | {label} | {usable} | {executable} | {needs} | {len(group)-usable-needs} |")
    lines += ["", "## 运行代价", "", "未执行的兼容性失败不作为零耗时混入均值；模型/预算失败保留在已执行样本中。"
              "延迟包含模型、读取和公式试算，不含独立离线评分；p95 使用 nearest-rank。", "",
              "| 集合 | 方法 | 平均轮数 | 平均延迟 / 秒 | p95 / 秒 | 平均 token |", "| --- | --- | ---: | ---: | ---: | ---: |"]
    for cohort in selected:
        for method,label in zip(METHODS,LABELS):
            group=[r for r in rows[method] if r["cohort"]==cohort and r["evaluated"]]
            metrics=summary(group)
            lines.append(f"| {cohort} | {label} | {' | '.join(metrics[1:])} |")
    lines += ["", "## 与 baseline 的逐题对应", "", "| 集合 | Agent | 双方通过 | 仅 Agent 通过 | 仅 baseline 通过 | 双方失败 |",
              "| --- | --- | ---: | ---: | ---: | ---: |"]
    paired={}
    for cohort in selected:
        base={r["id"]:r for r in rows["baseline"] if r["cohort"]==cohort and r["evaluated"]}
        for method,label in zip(METHODS[1:],LABELS[1:]):
            counts={k:[] for k in ("both_pass","agent_only","baseline_only","both_fail")}
            for r in rows[method]:
                if r["id"] not in base:continue
                b=base[r["id"]]
                key=("both_pass" if b["passed"] else "agent_only") if r["passed"] else ("baseline_only" if b["passed"] else "both_fail")
                counts[key].append(r["id"])
            paired[f"{cohort}/{method}"]=counts
            lines.append(f"| {cohort} | {label} | {' | '.join(str(len(v)) for v in counts.values())} |")
    for method,group in rows.items():
        for r in group:
            for e in r["trace"]:
                if e["kind"]=="model":
                    api=e.get("api") or {};api_status[api.get("status","no_response")]+=1;model_names[api.get("model","no_response")]+=1
                    if api.get("status")=="incomplete":incomplete.append({"id":r["id"],"method":method,"turn":e.get("turn"),"details":api.get("incomplete_details")})
            details.append({k:r.get(k) for k in ("id","cohort","source_index","method","evaluated","passed","exact_match","grade_reason","decision","turns","latency_s","input_tokens","output_tokens","transport_errors")})
    lines += ["",f"留存记录共含 {sum(api_status.values())} 次模型响应，状态为 {dict(api_status)}。"
              "未完成响应保留在相应任务轨迹中，不从分母删除。"]
    if incomplete:
        lines += ["", "未完成响应明细："+"；".join(f"{r['method']} / {r['id']} / 第 {r['turn']} 轮：{r['details']}" for r in incomplete)+"。"]
    lines += ["", "## 官方缓存一致性分层", "", "种子集有些缓存输出与原参考公式在本引擎上的计算不同，"
              "下面按兼容性检查时已确定的标记分层；不据此删除或改判主表样本。", "",
              "| 分层 | 题数 | 单次 baseline 通过 | ReAct 通过 | plan 通过 |", "| --- | ---: | ---: | ---: | ---: |"]
    for state,label in ((True,"种子：官方缓存与当前参考执行一致"),(False,"种子：官方缓存与当前参考执行不同"),(None,"种子：无可比较的官方缓存")):
        group_ids={r["id"] for r in audit if r["cohort"]=="seed" and r["runnable"] and r.get("cached_reference_agrees") is state}
        counts=[sum(r["passed"] for r in rows[m] if r["id"] in group_ids) for m in METHODS]
        lines.append(f"| {label} | {len(group_ids)} | {' | '.join(map(str,counts))} |")
    lines += ["", "## 解释边界", "",
              "这是在 LibreOffice 上移植的执行评测，不是论文原始 Calc.ts 运行。数组执行、目标位置推断和缓存差异均已记录。"
              "每题每方案只运行一次，没有把这些结果当作 pass@3 或稳定性实验，也没有与自编 205 题或挑战题混合计分。"
              "保留所有质量失败和 API 错误，没有复跑后挑选更好答案。", "",
              f"共保存 {completion['record_count']} 条方法记录，其中实际执行 {3*sum(r['runnable'] for r in audit)} 条。"]
    if seed_only:
        lines += ["", "收窄运行范围时种子集 plan 尚有两条未完成，已在同一固定实现下仅补齐这两条，已完成结果没有重跑。"
                  "表中耗时和 token 仅统计留存的完整运行；被中断尝试的未知用量没有计入，不能当作全部 API 账单。"
                  "种子阶段结束时合成集尚未调用模型。所有响应状态、失败原因和逐题对应见 [种子结果审计](evidence/official_seed_results_audit.json)。"]
    else:
        lines += ["",f"批处理墙钟时间为 {completion['elapsed_s']:.1f} 秒。见 [结果审计](evidence/official_results_audit.json)。"]
    lines += ["", "完整模型轨迹和工作簿位于本地 runs/official-gpt61sol。"]
    (ROOT/("OFFICIAL_SEED_RESULTS.md" if seed_only else "OFFICIAL_RESULTS.md")).write_text("\n".join(lines)+"\n",encoding="utf-8",newline="\n")
    write_json(ROOT/("evidence/official_seed_results_audit.json" if seed_only else "evidence/official_results_audit.json"),{"config":config,"completion":completion,"response_statuses":dict(api_status),
               "actual_models":dict(model_names),"incomplete_responses":incomplete,"paired":paired,"records":details})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--run",type=Path);parser.add_argument("--seed-only",action="store_true")
    args=parser.parse_args();audit,tasks=read_inputs()
    meta=json.loads((ROOT/"evidence/official_compatibility_summary.json").read_text(encoding="utf-8"))
    compatibility_report(audit,meta)
    if args.run:results_report(args.run,audit,meta,seed_only=args.seed_only)
