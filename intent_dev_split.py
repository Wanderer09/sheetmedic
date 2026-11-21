"""Freeze an outcome-stratified development set and an untouched external check."""

from collections import Counter, defaultdict, deque
import hashlib
import json
import re

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils.cell import coordinate_from_string

from agent_failure_audit import ROOT, SOURCE_RUN, cohorts
from eval import task_fingerprint, write_json
from official_data import SOURCE
from report import read_runs


SPLIT = ROOT / "evidence/intent_dev_split.json"
V3_RUN = ROOT / "runs/agent-v3-full-01"
ANCHORS = {
    "seed": (14, 20, 28, 39, 48, 54),
    "synthetic200": (14, 67, 159, 174, 268, 323, 397),
}


def indexed_tasks(cohort):
    path = ROOT / f"official_{cohort}_tasks.jsonl"
    return path, [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def stable_order(task):
    return digest(["sheetmedic-intent-v1", task["id"]])


def signature(expression):
    try:
        return tuple(t.value.upper() if t.type != "OPERAND" else
            ("RANGE" if t.subtype == "RANGE" and ":" in t.value else t.subtype)
            for t in Tokenizer(expression).items if t.type != "WHITE-SPACE")
    except TokenizerError:
        return ()


def profile(row, expression):
    # Use only the original input cells, question and faulty expression.
    sheets = row["data"]["sheets"]
    headers = []
    for sheet in sheets.values():
        labels = []
        for address, cell in sheet["cells"].items():
            if coordinate_from_string(address)[1] == 1 and cell.get("t") == "s":
                labels.append((address, str(cell["v"]).strip().casefold()))
        headers.append(sorted(labels))
    words = re.findall(r"\w+", row["utterance"].casefold())
    shingles = set(zip(words, words[1:], words[2:], words[3:]))
    formula = signature(expression)
    template = digest([headers, formula]) if any(headers) and formula else None
    return digest(row["data"]), template, " ".join(words), formula, shingles


def overlaps(left, right):
    a_book, a_template, a_text, a_formula, a_shingles = left
    b_book, b_template, b_text, b_formula, b_shingles = right
    if a_book == b_book or (a_template and a_template == b_template) or (a_text and a_text == b_text):
        return True
    return bool(a_formula and a_formula == b_formula and a_shingles and b_shingles
        and len(a_shingles & b_shingles) / len(a_shingles | b_shingles) >= 0.82)


def round_robin(buckets, size):
    ordered = [deque(sorted(items, key=stable_order)) for _, items in sorted(buckets.items())]
    chosen = []
    while ordered and len(chosen) < size:
        chosen.extend(bucket.popleft() for bucket in ordered[:size-len(chosen)])
        ordered = [bucket for bucket in ordered if bucket]
    if len(chosen) != size:
        raise ValueError(f"Only {len(chosen)} candidates available for requested size {size}")
    return chosen


def freeze():
    if SPLIT.exists():
        raise FileExistsError(f"Split already frozen: {SPLIT}")
    history = cohorts()
    seed_path, seeds = indexed_tasks("seed")
    synth_path, synth = indexed_tasks("synthetic")
    original = json.loads((SOURCE_RUN / "manifest.json").read_text(encoding="utf-8"))
    input_hashes = {c: task_fingerprint(p, ts) for c, p, ts in
        (("seed", seed_path, seeds), ("synthetic", synth_path, synth))}
    if input_hashes != original["task_fingerprints"]:
        raise ValueError("Official inputs differ from the original experiment")
    audit = {a["id"]: a for a in map(json.loads,
        (ROOT / "evidence/official_compatibility.jsonl").read_text(encoding="utf-8").splitlines())}
    source_rows = {c: json.loads((SOURCE / filename).read_text(encoding="utf-8"))
        for c, filename in (("seed", "seed_data.json"), ("synthetic", "FoRepBenchmarks.json"))}
    profiles = {t["id"]: profile(source_rows[t["cohort"]][t["source_index"]], audit[t["id"]]["faulty_expression"])
        for t in [*seeds, *synth]}

    dev = []
    for cohort, tasks in history.items():
        ids = [t["id"] for t in tasks]
        runs = {m: read_runs(V3_RUN, ids, m, "main") for m in ("react_v3", "plan_v3")}
        anchors = [t for t in tasks if t["source_index"] in ANCHORS[cohort]]
        if len(anchors) != len(ANCHORS[cohort]):
            raise ValueError("Missing development anchor")
        buckets = defaultdict(list)
        for t, react, plan in zip(tasks, runs["react_v3"], runs["plan_v3"], strict=True):
            if t not in anchors:
                buckets[(react["passed"], plan["passed"], t["runtime_error"])].append(t)
        dev.extend([*anchors, *round_robin(buckets, 18 - len(anchors))])

    seen = {t["id"] for tasks in history.values() for t in tasks}
    blocked = [profiles[i] for i in seen]
    novel = []
    for task in sorted(synth, key=stable_order):
        if task["id"] in seen:
            continue
        existing_run = any(
            p.is_file() and json.loads(p.read_text(encoding="utf-8")).get("evaluated", True)
            for method in ("baseline", "react", "plan")
            for p in [SOURCE_RUN / "records" / method / "main" / f"{task['id']}.json"]
        )
        if existing_run or any(overlaps(profiles[task["id"]], old) for old in blocked):
            continue
        novel.append(task)

    buckets = defaultdict(list)
    for task in novel:
        buckets[tuple(audit[task["id"]]["published_errors"])].append(task)
    validation = []
    queues = [deque(sorted(items, key=stable_order)) for _, items in sorted(buckets.items())]
    accepted_profiles = []
    while queues and len(validation) < 96:
        for queue in queues:
            while queue:
                task = queue.popleft()
                p = profiles[task["id"]]
                if not any(overlaps(p, accepted) for accepted in accepted_profiles):
                    accepted_profiles.append(p)
                    validation.append(task)
                    break
            if len(validation) == 96:
                break
        queues = [queue for queue in queues if queue]
    if len(validation) < 80:
        raise ValueError(f"Only {len(validation)} distinct validation templates available")
    write_json(SPLIT, {
        "name": "intent-neighbor-evidence-v1",
        "model": "gpt-6.1-sol",
        "frozen_grader_runtime": original["runtime_fingerprint"],
        "task_input_fingerprints": input_hashes,
        "development_rule": "18 per existing cohort with named failure anchors, then fixed hash order round-robin by old ReAct/Plan outcome and error",
        "validation_rule": "Unrun official synthetic tasks, balanced by published error in fixed hash order. Exclude exact input workbooks, matching header/formula templates, identical questions and ≥0.82 question four-gram overlap within a faulty-formula signature. Check against all 257 seen tasks and within validation.",
        "validation_eligible_after_seen_overlap_filter": len(novel),
        "development": [t["id"] for t in dev],
        "validation": [t["id"] for t in validation],
        "validation_errors": dict(Counter(audit[t["id"]]["published_errors"][0] for t in validation)),
    })
    print(f"Frozen {len(dev)} development tasks and {len(validation)} validation tasks at {SPLIT.name}")


if __name__ == "__main__":
    freeze()
