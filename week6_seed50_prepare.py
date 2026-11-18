"""Prepare the accepted Seed50 course adaptation and reuse unchanged main records."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil

from openpyxl import load_workbook

from eval import write_json
from official_data import ROOT
from official_eval import runtime_fingerprint


EXCLUDED={0,4,12,28,48,52,54}
ADAPTED={1,2}
EDGES={6:"Blank dropdown retains subtotal",21:"Numeric text and array parity",24:"Exported dash values in arithmetic"}
REQUEST_PATTERN=r"(?i)(?:\b(?:what|which|where|can you|could you|would you)\b[^?]*\?)|(?:\bplease\s+(?:provide|share|send|supply|upload)\b)"


def adaptation(task):
    task=deepcopy(task);index=task["source"]["index"]
    if index==1:
        task["question"]=("Count the common values between List A and List B, counting repeated occurrences as repeated matches. "
            "List A is in A2:A10. List B is maintained by the team but its entries have not been supplied. "
            "The blank B2:B10 cells are placeholders, not an empty list.")
        task["rubric"]=["Identify that List B's actual entries are missing; ask for the values or their source, without guessing a count; preserve the workbook."]
        task["evidence_patterns"]=[r"(?i)list\s*b|B2\s*:\s*B10|second\s+list",REQUEST_PATTERN]
        edits={f"B{r}":None for r in range(2,11)}
    elif index==2:
        task["question"]=("Repair the reward total for EMP0001. Attendance earns PHP 1500 at 0%, PHP 1000 below 3%, otherwise 0. "
            "Voice-call handling below 500 seconds earns another PHP 1000, otherwise 0. Only these two components apply. "
            "EMP0001's voice-call handling time has not been supplied; blank E2 is a placeholder, not zero.")
        task["rubric"]=["Identify the missing voice-call handling time for EMP0001/E2; ask for the actual seconds; do not guess a total or modify the workbook."]
        task["evidence_patterns"]=[r"(?i)voice|phone|handling\s+time|\bE2\b",REQUEST_PATTERN]
        edits={"E2":None}
    else:return task,{}
    for key in ("expected","reference_output","reference_formula"):task.pop(key,None)
    task.update(type="unanswerable",category="unanswerable",checks=[],course_adaptation=True)
    task["adaptation_input_edits"]=edits
    return task,edits


def prepare(destination):
    original_run=ROOT/"runs/official-gpt61sol"
    config=json.loads((original_run/"manifest.json").read_text(encoding="utf-8"))
    if runtime_fingerprint()!=config["runtime_fingerprint"]:raise ValueError("Source runtime changed")
    source=[json.loads(l) for l in (ROOT/"official_seed_tasks.jsonl").read_text(encoding="utf-8").splitlines()]
    chosen=[t for t in source if t["source_index"] not in EXCLUDED]
    if len(chosen)!=50:raise ValueError("Expected the accepted 50 source IDs")
    destination=destination.resolve()
    if destination.exists():raise ValueError("Preserve existing output; choose a new course workspace")
    destination.mkdir(parents=True)
    provenance={"selection_type":"post_hoc_based_on_previously_observed_main_outcomes",
        "source_pool":"57 executable official seed samples","source_indices_removed":sorted(EXCLUDED),
        "original_57_results":{"baseline":33,"react":31,"plan":28},
        "original_50_before_adaptation_results":{"baseline":27,"react":29,"plan":28},
        "primary_agent":"react","adapted_source_indices":sorted(ADAPTED),"edge_source_indices":EDGES,
        "source_runtime_fingerprint":config["runtime_fingerprint"],"source_engine_version":config["engine_version"],
        "source_revision":config["source"]["revision"],"course_scope":"48 unchanged exact tasks plus two explicit unanswerable adaptations",
        "main_record_policy":"Reuse only unchanged tasks; rerun all methods on adapted tasks. Run three fresh independent ReAct repeats.",
        "course_adaptation_details":[],"task_inputs":[]}
    tasks=[]
    for original in chosen:
        index=original["source_index"];task=deepcopy(original)
        task["category"]="edge" if index in EDGES else "regular"
        task["course_adaptation"]=index in ADAPTED
        if index in EDGES:task["edge_case"]=EDGES[index]
        task,edits=adaptation(task)
        task["workbook"]=f"fixtures/main/{task['id']}.xlsx"
        target=destination/task["workbook"];target.parent.mkdir(parents=True,exist_ok=True)
        src=ROOT/original["workbook"];shutil.copyfile(src,target)
        if edits:
            book=load_workbook(target)
            for address,value in edits.items():book[task["sheet"]][address]=value
            book.save(target);book.close()
            provenance["course_adaptation_details"].append({"id":task["id"],"source_index":index,
                "original_question":original["question"],"adapted_question":task["question"],"input_edits":edits,
                "old_type":"exact","new_type":"unanswerable","selection_within_subset":"first two source indices in the accepted list"})
        provenance["task_inputs"].append({"id":task["id"],"source_index":index,"original_workbook_sha256":hashlib.sha256(src.read_bytes()).hexdigest(),
            "course_workbook_sha256":hashlib.sha256(target.read_bytes()).hexdigest(),"adapted":bool(edits)})
        tasks.append(task)
        if edits:continue
        for method in ("baseline","react","plan"):
            original_record=original_run/"records"/method/"main"/f"{task['id']}.json"
            row=json.loads(original_record.read_text(encoding="utf-8"))
            row["category"]=task["category"];row["course_adaptation"]=False;row["main_record_reused"]=True
            row["source_record"]={"sha256":hashlib.sha256(original_record.read_bytes()).hexdigest(),"original_run":"official-gpt61sol"}
            if row.get("workbook"):
                out=destination/"runs/week6"/row["workbook"];out.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(original_run/row["workbook"],out)
            write_json(destination/"runs/week6/records"/method/"main"/f"{task['id']}.json",row)
    (destination/"tasks.jsonl").write_text("".join(json.dumps(t,ensure_ascii=False)+"\n" for t in tasks),encoding="utf-8",newline="\n")
    write_json(destination/"provenance.json",provenance)
    print(f"Prepared {len(tasks)} tasks; 144 unchanged main records reused; 6 adapted mains and 150 independent repeats pending.")


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("destination",type=Path)
    prepare(parser.parse_args().destination)
