"""Check that repair-first defaults still ask for genuinely missing inputs."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
from pathlib import Path
from types import SimpleNamespace
import json

from eval import SESSIONS, execute, write_json
from agent_v3_eval import fingerprint
from official_data import enable_functions
from official_engine import OfficialArrayEngine
from repair import ChatAPI, project_key
from repair_first import PolicyBaselineSession, RepairFirstPlannedSession, RepairFirstSession
from workbooks import calculation_engine


def run(out):
    root = Path(__file__).resolve().parent
    task_file = root / ".scratch/week6-refresh/workspace/tasks.jsonl"
    tasks = [t for t in map(json.loads, task_file.read_text(encoding="utf-8").splitlines()) if t["type"] == "unanswerable"]
    methods = {"policy_baseline": PolicyBaselineSession, "react_v3": RepairFirstSession, "plan_v3": RepairFirstPlannedSession}
    SESSIONS.update(methods)
    enable_functions()
    if out.exists():
        raise ValueError("Preserve earlier safety results")
    args = SimpleNamespace(out=out, max_turns=10, max_seconds=120, max_tokens=1400)
    with calculation_engine("libreoffice", root / ".scratch/libreoffice-portable/App/libreoffice/program/soffice.com") as base:
        engine = OfficialArrayEngine(base)
        with ChatAPI("https://api.openai.com/v1", "gpt-6.1-sol", project_key(), 0.2, 1400) as api:
            with ThreadPoolExecutor(max_workers=6) as pool:
                pending = {pool.submit(execute, t, task_file.parent, m, "main", api, engine, args, out): (m, t["id"]) for m in methods for t in tasks}
                rows = []
                for future in as_completed(pending):
                    row = future.result()
                    write_json(out / "records" / row["method"] / "main" / f"{row['id']}.json", row)
                    rows.append({"id": row["id"], "method": row["method"], "passed": row["passed"], "decision": row["decision"]})
    audit = {"tasks": 2, "records": len(rows), "passed": sum(r["passed"] for r in rows), "rows": rows,
        "runtime_fingerprint": fingerprint()}
    write_json(root / "evidence/agent_v3_safety.json", audit)
    print(json.dumps(audit, ensure_ascii=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
