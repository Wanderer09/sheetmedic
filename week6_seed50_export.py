"""Export a self-contained, credential-free Week 6 Seed50 submission directory."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile


ROOT=Path(__file__).resolve().parent
RUNTIME=("eval.py","repair.py","workbooks.py","scoped_repair.py","plan_repair.py","verified_repair.py",
         "sheetagent_adapter.py","libreoffice_bridge.py","prepare_tasks.py","official_data.py","official_engine.py",
         "official_eval.py","report.py","week6_seed50_eval.py","week6_seed50_report.py")

README="""# SheetMedic Week 6 submission: Seed50 course adaptation

The primary course agent is SheetMedic ReAct. Plan-test-replan is an additional main-only comparison. All model records use GPT-6.1 Sol; the 150 primary-agent repeats are independent new calls. The original GPT-4.1-mini submission is a separate historical artifact.

## Required files

| Course requirement | Included evidence |
| --- | --- |
| 50 tasks with known answers or rubrics | tasks.jsonl: 48 exact tasks and 2 unanswerable tasks |
| At least three edge cases | source 6: blank dropdown; source 21: numeric text/array parity; source 24: dash placeholders |
| At least two unanswerable cases | source 1: missing List B entries; source 2: missing employee voice-call duration |
| One script for agent and non-agentic baseline | eval.py, with the included runtime modules |
| Accuracy, turns, mean/p95 latency and tokens side by side | results.md |
| Three agent repeats, pass@3, pass^3 and flipping IDs | results.md; runs/week6/records/react/repeat1 through repeat3 |
| One paragraph tracing an actual failure | failure.md and the same paragraph in results.md; evidence/week6_seed50_failure.json |

## Source and selection

These 50 source IDs were selected after examining the previous 57-task official seed results. The removed zero-based indices are 0, 4, 12, 28, 48, 52 and 54. This is an exploratory, outcome-selected subset and is not an unbiased held-out benchmark. The complete 57-task results and the selected original 50-task results are retained alongside the current scores in results.md.

The first two source indices in this subset, 1 and 2, were then explicitly adapted into missing-information tasks with new questions, removed input values, and rubrics. They were rerun for all methods. The other 48 main cases reuse their existing outputs under the same inputs and frozen runtime. provenance.json records the changes and input hashes. Three fresh independent ReAct repeats cover all 50 final course tasks; the main run is excluded from pass@3 and pass^3. Task or model outcomes were not replaced to improve repeat scores.

## Inspect or regenerate without model calls

The package includes all inputs, 250 required records, 50 optional plan main records, available output workbooks, configuration and runtime code. No credential or LibreOffice binary is included. From this directory:

    python -m pip install -r requirements.txt
    python report.py

report.py reads saved records and regenerates results.md, failure.md and validation.json. It does not call the model or launch LibreOffice. SHA256SUMS.txt covers the delivered files before local regeneration.

## Reproduce the evaluation

The saved experiment uses LibreOffice 26.2.4.2 through a persistent UNO process and uniform single-cell array evaluation. A matching engine and your own project credential are needed for a new run. Use a fresh output directory to avoid mixing runs:

    . .\\Use-ProjectStorage.ps1
    $env:SHEETMEDIC_API_KEY_FILE = 'path/to/your/project-key.txt'
    $lo = 'path/to/LibreOffice/program/soffice.com'
    python eval.py --tasks tasks.jsonl --out runs/reproduction --soffice $lo
    python report.py --tasks tasks.jsonl --run runs/reproduction

eval.py runs baseline, ReAct and optional plan main comparisons, followed by three independent ReAct repeats. Each agent has 10 model requests and 120 seconds per task; response limit is 1,400 tokens including reasoning; six task workers. The script resumes only missing records under an identical configuration and retains failed outputs. --phase main or --phase repeats runs only that part.

Use-ProjectStorage.ps1 points temporary files and caches into this directory's .scratch folder. This submission was generated on H, and the local credentials remain outside the archive. A new run's report overwrites the report in the current directory, so keep a copy of the delivered archive if preserving the original scores.
"""


def export(workspace,destination):
    workspace=workspace.resolve();destination=destination.resolve()
    if destination.exists() or destination.with_suffix(".zip").exists():raise ValueError("Preserve existing submissions; use a new destination")
    if not json.loads((workspace/"runs/week6/completion.json").read_text(encoding="utf-8"))["complete"]:raise ValueError("Evaluation is incomplete")
    shutil.copytree(workspace,destination,ignore=shutil.ignore_patterns(".scratch","__pycache__"))
    runtime=destination/"runtime";runtime.mkdir()
    for filename in RUNTIME:shutil.copyfile(ROOT/filename,runtime/filename)
    prefix='from pathlib import Path\nimport sys\nsys.path.insert(0,str(Path(__file__).resolve().parent/"runtime"))\n'
    for entry,module in (("eval.py","week6_seed50_eval"),("report.py","week6_seed50_report")):
        (destination/entry).write_text(prefix+f'from {module} import main\n\nif __name__=="__main__":main()\n',encoding="utf-8",newline="\n")
    # The report module is also executable through its own CLI.
    # Source modules use the same byte-for-byte runtime as the stored records.
    for filename in ("requirements.txt","Use-ProjectStorage.ps1"):shutil.copyfile(ROOT/filename,destination/filename)
    (destination/"README.md").write_text(README,encoding="utf-8",newline="\n")
    before=(destination/"results.md").read_text(encoding="utf-8")
    subprocess.run(["python","eval.py","--help"],cwd=destination,capture_output=True,check=True)
    subprocess.run(["python","report.py"],cwd=destination,capture_output=True,check=True)
    if (destination/"results.md").read_text(encoding="utf-8")!=before:raise ValueError("Exported report is not reproducible")
    paths=sorted(p for p in destination.rglob("*") if p.is_file() and "__pycache__" not in p.relative_to(destination).parts)
    sums="".join(hashlib.sha256(p.read_bytes()).hexdigest()+"  "+p.relative_to(destination).as_posix()+"\n" for p in paths)
    (destination/"SHA256SUMS.txt").write_text(sums,encoding="utf-8",newline="\n")
    paths.append(destination/"SHA256SUMS.txt")
    archive=destination.with_suffix(".zip")
    with zipfile.ZipFile(archive,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for path in paths:z.write(path,path.relative_to(destination).as_posix())
    with zipfile.ZipFile(archive) as z:
        if z.testzip():raise ValueError("Corrupt archive")
        for line in z.read("SHA256SUMS.txt").decode("utf-8").splitlines():
            expected,name=line.split("  ",1)
            if hashlib.sha256(z.read(name)).hexdigest()!=expected:raise ValueError(f"Hash mismatch: {name}")
    print(archive,archive.stat().st_size,"bytes",hashlib.sha256(archive.read_bytes()).hexdigest())


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("workspace",type=Path);parser.add_argument("destination",type=Path)
    args=parser.parse_args();export(args.workspace,args.destination)
