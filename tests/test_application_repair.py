from io import BytesIO
import json
import os
import hashlib
from pathlib import Path
import unittest

from openpyxl import Workbook, load_workbook

from application_repair import ApplicationRepairSession
from repair import Request
from scoped_repair import ScopeError
from workbooks import temporary_workdir


class ApplicationTests(unittest.TestCase):
    def test_application_keeps_strict_scope_and_self_reference_checks(self):
        with temporary_workdir("application-tests") as directory:
            root = Path(directory);source = root / "input.xlsx"
            book = Workbook();book.active.title = "Sheet1"
            book.active["A1"] = 10;book.active["B1"] = "=Missing"
            book.create_sheet("Other")["A1"] = "private"
            book.save(source);book.close()
            class Engine:
                version = "scope test"
            session = ApplicationRepairSession(Request("Repair", source, "Sheet1", "B1", "#NAME?"), Engine(), root)
            try:
                for formula in ("=Other!A1", "=B1+1", "=7"):
                    with self.subTest(formula=formula), self.assertRaises(ScopeError):
                        session.check_candidate(formula)
                prompt = json.loads(session.prompt(False))
                self.assertNotIn("Other", prompt["worksheet_ranges"])
                self.assertNotIn("private", json.dumps(prompt))
                self.assertFalse({"expected", "reference_formula", "checks"} & prompt.keys())
            finally:
                session.book.close()

    @unittest.skipUnless(os.environ.get("SHEETMEDIC_TEST_SOFFICE"), "Set the local LibreOffice test path")
    def test_calculation_components_use_engine_without_modifying_inputs(self):
        from workbooks import calculation_engine
        with temporary_workdir("component-integration-test") as directory:
            root = Path(directory); source = root / "input.xlsx"
            book = Workbook();book.active.title = "Sheet1"
            book.active["A1"] = 10;book.active["A2"] = 20
            book.active["B1"] = 0;book.active["B2"] = 0
            book.active["D1"] = "=SUM(A1:A2)/SUM(B1:B2)"
            book.save(source);book.close()
            before = hashlib.sha256(source.read_bytes()).hexdigest()
            with calculation_engine("libreoffice", os.environ["SHEETMEDIC_TEST_SOFFICE"]) as engine:
                s = ApplicationRepairSession(Request("Repair", source, "Sheet1", "D1", "#DIV/0!"), engine, root)
                try:
                    value = s.tool("inspect_calculation", {"expression": "=SUM(A1:A2)", "purpose": "Calculate the numerator"})
                    self.assertEqual(value["value"], 30)
                    with self.assertRaises(ValueError):
                        s.tool("inspect_calculation", {"expression": "=SUM(A1:A2)/SUM(B1:B2)", "purpose": "Whole formula is not a component"})
                finally:
                    s.book.close()
            self.assertEqual(before, hashlib.sha256(source.read_bytes()).hexdigest())

    @unittest.skipUnless(os.environ.get("SHEETMEDIC_TEST_SOFFICE"), "Set the local LibreOffice test path")
    def test_local_app_uses_predicted_output_tool_and_saves_only_formula(self):
        from app import DEMOS, demo_bytes, repair_workbook
        original = demo_bytes(DEMOS["salary"])
        formula = "=SUMIF(A2:A3,101,C2:C3)"
        class ScriptedAPI:
            def __init__(self):self.calls = 0
            def __enter__(self):return self
            def __exit__(self, *args):pass
            def call(self, messages, tools, remaining, trace):
                self.calls += 1
                if self.calls == 1:
                    return {"content": None, "tool_calls": [{"id": "test1", "function": {"name": "test_formula", "arguments": json.dumps({"formula": formula, "expected": 50000, "explanation": "Employee 101 has salary 50000 in C2"})}}]}, {"prompt_tokens": 1, "completion_tokens": 1}
                return {"content": json.dumps({"status": "repair", "formula": formula, "reason": "Use the salary range C2:C3."}), "tool_calls": []}, {"prompt_tokens": 1, "completion_tokens": 1}
        output, record = repair_workbook(original, "Payroll", "E2", DEMOS["salary"]["question"], [], [], True,
            engine_name="libreoffice", soffice=os.environ["SHEETMEDIC_TEST_SOFFICE"], make_api=ScriptedAPI)
        self.assertTrue(record["verified"])
        self.assertEqual(record["value"], 50000)
        self.assertEqual(record["steps"][0]["name"], "test_formula")
        book = load_workbook(BytesIO(output));self.assertEqual(book["Payroll"]["E2"].value, formula)
        self.assertEqual(book["Payroll"]["C2"].value, 50000);book.close()


if __name__ == "__main__":unittest.main()
