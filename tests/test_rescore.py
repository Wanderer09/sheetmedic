"""Verify frozen-artifact rescoring, model-call blocking and provenance checks."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

import httpx
from openpyxl import Workbook, load_workbook

from eval import FINAL_METHODS, task_fingerprint, write_json
from rescore import offline_only, rescore
from workbooks import CellResult, temporary_workdir


class Engine:
    version = "test-engine"

    def __init__(self):
        self.calls = 0

    def calculate(self, path, locations):
        self.calls += 1
        book = load_workbook(path)
        value = book.active["B2"].value * (1 + book.active["C2"].value)
        book.close()
        return [CellResult(value)]


class RescoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_workdir("rescore-tests")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source, self.out = self.root / "old", self.root / "new"
        book = Workbook()
        book.active.title = "Sheet1"
        book.active.append(["ID", "Subtotal", "Tax", "Total"])
        book.active.append([101, 65, 0.06999999999999999, "=Missing"])
        self.input = self.root / "input.xlsx"
        book.save(self.input)
        book.close()
        self.tasks = [
            {"id": "one", "type": "exact", "workbook": "input.xlsx", "sheet": "Sheet1", "cell": "D2",
             "expected": 69.55, "checks": [{"edits": {"C2": 0}, "expected": 65}]},
            {"id": "two", "type": "unanswerable", "workbook": "input.xlsx", "sheet": "Sheet1", "cell": "D2",
             "rubric": ["Asks for the missing rate."], "evidence_patterns": ["rate|rates", "need|missing"]},
        ]
        self.taskfile = self.root / "tasks.jsonl"
        self.taskfile.write_text("\n".join(json.dumps(t) for t in self.tasks), encoding="utf-8")
        self.config = {"task_ids": ["one", "two"], "comparison_methods": list(FINAL_METHODS),
                       "task_fingerprint": task_fingerprint(self.taskfile, self.tasks),
                       "model": "saved-model", "engine_version": Engine.version}
        write_json(self.source / "manifest.json", self.config)
        self.original = {}
        for method in FINAL_METHODS:
            for task in self.tasks:
                output = self.source / "workbooks" / method / f"{task['id']}.xlsx"
                output.parent.mkdir(parents=True, exist_ok=True)
                book = load_workbook(self.input)
                if task["type"] == "exact":
                    book.active["C2"], book.active["D2"] = 0.07, "=B2*(1+C2)"
                book.save(output)
                book.close()
                row = {"id": task["id"], "type": task["type"], "method": method, "phase": "main",
                       "passed": False, "grade_reason": "old failure", "checks": [], "grader_latency_s": 0.1,
                       "latency_s": 2.5, "input_tokens": 100, "output_tokens": 30, "turns": 1,
                       "trace": [{"kind": "model", "content": "frozen response"}],
                       "decision": {"status": "repair" if task["type"] == "exact" else "needs_info",
                                    "formula": "=B2*(1+C2)" if task["type"] == "exact" else None,
                                    "reason": "What conversion rate should be used?"},
                       "workbook": output.relative_to(self.source).as_posix()}
                write_json(self.source / "records" / method / "main" / f"{task['id']}.json", row)
                self.original[method, task["id"]] = deepcopy(row)

    def test_all_four_methods_use_same_grader_and_preserve_original_runs(self):
        engine = Engine()
        audit = rescore(self.source, self.out, self.taskfile, engine)
        self.assertEqual(engine.calls, 8)  # Visible + hidden for each formula.
        self.assertTrue(audit["rescoring"]["original_artifacts_unchanged"])
        self.assertEqual(audit["rescoring"]["new_model_calls"], 0)
        self.assertEqual(audit["rescoring"]["record_count"], 8)
        for method in FINAL_METHODS:
            self.assertEqual(audit["methods"][method]["passed"], 2)
            for task in self.tasks:
                tail = Path("records", method, "main", f"{task['id']}.json")
                original = json.loads((self.source / tail).read_text(encoding="utf-8"))
                revised = json.loads((self.out / tail).read_text(encoding="utf-8"))
                self.assertEqual(original, self.original[method, task["id"]])
                self.assertTrue(revised["passed"])
                self.assertFalse(revised["original_grading"]["passed"])
                self.assertTrue((self.out / revised["workbook"]).is_file())
                for key in ("trace", "decision", "turns", "latency_s", "input_tokens", "output_tokens", "grader_latency_s"):
                    self.assertEqual(original[key], revised[key])
        with self.assertRaisesRegex(ValueError, "empty output"):
            rescore(self.source, self.out, self.taskfile, engine)

    def test_changed_tasks_and_engine_are_rejected(self):
        engine = Engine()
        engine.version = "another-engine"
        with self.assertRaisesRegex(ValueError, "engine version"):
            rescore(self.source, self.out, self.taskfile, engine)
        self.taskfile.write_text(self.taskfile.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "differ"):
            rescore(self.source, self.out, self.taskfile, Engine())
        self.assertFalse(self.out.exists())

    def test_api_requests_are_blocked_before_network(self):
        with offline_only(), httpx.Client() as client:
            with self.assertRaisesRegex(RuntimeError, "forbidden"):
                client.get("https://example.invalid/")


if __name__ == "__main__":
    unittest.main()
