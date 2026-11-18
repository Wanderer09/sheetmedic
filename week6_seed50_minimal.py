"""Build the small Week 6 upload while retaining the original evaluation code."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import zipfile

from week6_seed50_export import RUNTIME


ROOT = Path(__file__).resolve().parent
ENTRY = '''"""Run the Week 6 evaluation; use --check to validate inputs without model calls."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "eval_scripts"))
from submission_support import ROOT, check_inputs, configure_storage, prepare_inputs

if __name__ == "__main__":
    configure_storage()
    if sys.argv[1:] == ["--check"]:
        prepare_inputs()
        check_inputs()
    else:
        if not any(arg in ("--help", "-h") for arg in sys.argv[1:]):
            prepare_inputs()
            check_inputs()
        from week6_seed50_eval import main
        sys.argv[1:1] = ["--tasks", str(ROOT / "tasks.jsonl"), "--out", str(ROOT / "runs/week6")]
        main()
'''

SUPPORT = '''"""Input preparation and report links for the compact submission."""
import hashlib
import json
import os
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent.parent


def configure_storage():
    scratch = ROOT / ".scratch"
    temporary = scratch / "temp"
    temporary.mkdir(parents=True, exist_ok=True)
    os.environ["SHEETMEDIC_SCRATCH_PATH"] = str(scratch)
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = str(temporary)
    os.environ["PIP_CACHE_DIR"] = str(scratch / "pip")


def prepare_inputs():
    tasks = [json.loads(line) for line in (ROOT / "tasks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    expected = {task["workbook"] for task in tasks} | {"provenance.json"}
    with zipfile.ZipFile(ROOT / "eval_scripts/inputs.zip") as archive:
        if set(archive.namelist()) != expected:
            raise ValueError("Input archive does not match the task list")
        for name in sorted(expected):
            target = (ROOT / name).resolve()
            target.relative_to(ROOT)
            data = archive.read(name)
            if target.exists():
                if target.read_bytes() != data:
                    raise ValueError(f"Input differs from the delivered file: {name}")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)


def check_inputs():
    from eval import task_fingerprint
    from official_eval import runtime_fingerprint
    from week6_seed50_eval import load_course_tasks

    task_file = ROOT / "tasks.jsonl"
    tasks = load_course_tasks(task_file)
    config = json.loads((ROOT / "eval_scripts/config.json").read_text(encoding="utf-8"))
    provenance = json.loads((ROOT / "provenance.json").read_text(encoding="utf-8"))
    if runtime_fingerprint() != config["source_runtime_fingerprint"]:
        raise ValueError("Evaluation implementation changed")
    if task_fingerprint(task_file, tasks) != config["task_fingerprint"]:
        raise ValueError("Task inputs changed")
    for name, field in (("eval_scripts/week6_seed50_eval.py", "course_driver_sha256"), ("provenance.json", "provenance_sha256")):
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != config[field]:
            raise ValueError(f"Configuration mismatch: {name}")
    if provenance["source_runtime_fingerprint"] != config["source_runtime_fingerprint"]:
        raise ValueError("Source runtime differs")
    print("Inputs checked: 50 tasks, 3 edge cases, 2 unanswerable; evaluation code unchanged.")


def format_reports():
    for name in ("results.md", "failure.md"):
        path = ROOT / name
        text = path.read_text(encoding="utf-8")
        text = text.replace("(evidence/week6_seed50_failure.json)", "(eval_scripts/failure_trace.json)")
        text = text.replace("Source indices are zero-based; full details are in `provenance.json`.", "Source indices are zero-based.")
        text = text.replace(
            "Run `python report.py` in the submission folder to rebuild this report from the saved records without model calls.",
            "Run `python eval_scripts/make_report.py` after evaluation to build the report from the new records.",
        )
        path.write_text(text, encoding="utf-8", newline="\\n")
'''

MAKE_REPORT = '''"""Summarize a new evaluation; original full run logs are kept outside this upload."""
import argparse
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
from submission_support import ROOT, configure_storage, format_reports, prepare_inputs
from week6_seed50_report import generate

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "runs/week6")
    args = parser.parse_args()
    configure_storage()
    prepare_inputs()
    if not (args.run / "completion.json").is_file():
        parser.error("No completed evaluation found. Run eval.py first, or pass --run path/to/saved/run.")
    generate(ROOT / "tasks.jsonl", args.run)
    shutil.copyfile(ROOT / "evidence/week6_seed50_failure.json", ROOT / "eval_scripts/failure_trace.json")
    format_reports()
'''

README = '''# Week 6 evaluation scripts

The four main files are `tasks.jsonl`, `eval.py`, `results.md` and `failure.md`. This folder contains the evaluation implementation, dependencies, one failure trace and the 50 input workbooks in `inputs.zip`. Full model logs and output workbooks are omitted from this upload.

Run commands from the submission folder. Use Python 3.11+ with the packages in `eval_scripts/requirements.txt`, LibreOffice 26.2.4.2 and your own OpenAI credential. All model calls use GPT-6.1 Sol.

```powershell
python eval.py --check
$env:SHEETMEDIC_API_KEY_FILE = 'path/to/project-key.txt'
python eval.py --soffice 'path/to/LibreOffice/program/soffice.com'
python eval_scripts/make_report.py
```

`--check` extracts and verifies the inputs without calling the model or starting LibreOffice. `eval.py` runs the baseline, ReAct and Plan main comparisons, then three independent ReAct repeats on all 50 tasks. A new evaluation makes model calls and saves its records in `runs/week6`. The report script summarizes those new records and replaces the report files. Temporary files stay in the submission folder's `.scratch` directory.

The delivered scores use 48 saved unchanged main cases and fresh runs for two adapted cases. All three ReAct repeats were fresh. The tasks were selected using earlier results; sources 1 and 2 were then adapted into missing-information tasks. `inputs.zip` includes `provenance.json` with the source IDs, changes and hashes. `config.json` records the settings used for the delivered results.
'''


def run_checked(arguments, directory):
    result = subprocess.run([sys.executable, *arguments], cwd=directory, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return result.stdout


def export(source, destination, archive_name=None):
    source, destination = source.resolve(), destination.resolve()
    if archive_name and (Path(archive_name).name != archive_name or not archive_name.endswith(".zip")):
        raise ValueError("Archive name must be a ZIP filename")
    archive = destination.parent / archive_name if archive_name else destination.with_suffix(".zip")
    if destination.exists() or archive.exists():
        raise ValueError("Choose a new destination to preserve existing submissions")
    scripts = destination / "eval_scripts"
    scripts.mkdir(parents=True)
    for name in ("tasks.jsonl", "results.md", "failure.md"):
        shutil.copyfile(source / name, destination / name)
    for name in RUNTIME:
        shutil.copyfile(source / "runtime" / name, scripts / name)
    shutil.copyfile(source / "requirements.txt", scripts / "requirements.txt")
    shutil.copyfile(source / "runs/week6/manifest.json", scripts / "config.json")
    shutil.copyfile(source / "evidence/week6_seed50_failure.json", scripts / "failure_trace.json")
    for name, content in ((destination / "eval.py", ENTRY), (scripts / "submission_support.py", SUPPORT),
                          (scripts / "make_report.py", MAKE_REPORT), (scripts / "README.md", README)):
        name.write_text(content, encoding="utf-8", newline="\n")
    tasks = [json.loads(line) for line in (source / "tasks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    with zipfile.ZipFile(scripts / "inputs.zip", "w", zipfile.ZIP_DEFLATED) as inputs:
        for name in sorted({task["workbook"] for task in tasks} | {"provenance.json"}):
            inputs.write(source / name, name)
    # Use the delivered formatting helper without importing any model code.
    namespace = {"__file__": str(scripts / "submission_support.py")}
    exec(compile(SUPPORT, "submission_support.py", "exec"), namespace)
    namespace["format_reports"]()
    paths = sorted(p for p in destination.rglob("*") if p.is_file())
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as package:
        for path in paths:
            package.write(path, path.relative_to(destination).as_posix())
    # Verify in a separate H-drive directory, keeping the upload folder uncluttered.
    check_dir = ROOT / ".scratch" / f"week6-minimal-check-{uuid.uuid4().hex[:8]}"
    check_dir.mkdir(parents=True)
    with zipfile.ZipFile(archive) as package:
        if package.testzip():
            raise ValueError("Corrupt submission archive")
        package.extractall(check_dir)
    run_checked(["eval.py", "--help"], check_dir)
    check_output = run_checked(["eval.py", "--check"], check_dir)
    run_checked(["eval_scripts/make_report.py", "--help"], check_dir)
    before = {name: (check_dir / name).read_bytes() for name in ("results.md", "failure.md")}
    run_checked(["eval_scripts/make_report.py", "--run", str(source / "runs/week6")], check_dir)
    for name, data in before.items():
        if (check_dir / name).read_bytes() != data:
            raise ValueError(f"Report differs after regeneration: {name}")
    old_metrics = json.loads((source / "validation.json").read_text(encoding="utf-8"))
    if json.loads((check_dir / "validation.json").read_text(encoding="utf-8")) != old_metrics:
        raise ValueError("Evaluation metrics changed")
    for name in ("results.md", "failure.md"):
        if "(eval_scripts/failure_trace.json)" not in (destination / name).read_text(encoding="utf-8"):
            raise ValueError("Failure trace link is missing")
    metadata = {
        "archive": "../" + archive.name,
        "archive_bytes": archive.stat().st_size,
        "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "top_level_files": sorted(p.name for p in destination.iterdir() if p.is_file()),
        "top_level_folders": ["eval_scripts"],
        "archive_file_count": len(paths),
        "input_workbooks": len(tasks),
        "evaluation_code_unchanged": True,
        "offline_input_check": check_output.strip(),
        "report_reproduced_from_original_records": True,
        "metrics_unchanged": True,
        "full_run_logs_included": False,
        "output_workbooks_included": False,
    }
    return metadata


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--archive-name", help="ZIP filename, for example Name_NetID.zip")
    args = parser.parse_args()
    result = export(args.source, args.destination, args.archive_name)
    (ROOT / "evidence/week6_seed50_minimal_package.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(result))
