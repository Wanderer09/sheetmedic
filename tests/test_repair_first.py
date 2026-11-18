from pathlib import Path
import unittest

from openpyxl import Workbook, load_workbook

from repair import Decision, Request
from repair_first import RepairFirstPlannedSession, RepairFirstSession, formula_components, normalized
from workbooks import CellResult, temporary_workdir


class ArithmeticEngine:
    version = "arithmetic test double"

    def calculate(self, path, locations):
        book = load_workbook(path)
        a, b = book.active["A1"].value, book.active["B1"].value
        book.close()
        return [CellResult(a/b if b else "")]


class RepairFirstTests(unittest.TestCase):
    def test_component_calculator_excludes_whole_formula_and_preserves_text(self):
        formula = '=SUM(A1:A4)/MAX(1,SUM(B1:B4))'
        components = formula_components(formula)
        self.assertIn(normalized('SUM(A1:A4)'), components)
        self.assertIn(normalized('MAX(1,SUM(B1:B4))'), components)
        self.assertNotIn(normalized(formula), components)
        self.assertNotEqual(normalized('EXACT(A1,"Name")'), normalized('EXACT(A1,"NAME")'))

    def session(self, cls, root):
        path = root / "input.xlsx"
        book = Workbook()
        book.active.title = "Sheet1"
        book.active["A1"] = 10
        book.active["B1"] = 0
        book.active["D1"] = "=A1/B1"
        book.save(path)
        book.close()
        return cls(Request("Avoid the division error", path, "Sheet1", "D1", "#DIV/0!"), ArithmeticEngine(), root)

    def test_blank_guard_requires_nonblank_branch_test(self):
        with temporary_workdir("repair-first-tests") as directory:
            s = self.session(RepairFirstSession, Path(directory))
            try:
                formula = '=IFERROR(A1/B1,"")'
                s.tool("test_formula", {"formula": formula, "expected": "", "explanation": "B1 is zero; show blank"})
                with self.assertRaises(ValueError):
                    s.validate_decision(Decision("repair", formula))
                s.tool("probe_formula", {"formula": formula, "edits": [{"sheet": "Sheet1", "cell": "B1", "value": 2}], "expected": 5})
                s.validate_decision(Decision("repair", formula))
                self.assertEqual(s.book["Sheet1"]["B1"].value, 0)
            finally:
                s.book.close()

    def test_wrong_prediction_rejected_even_if_formula_executes(self):
        with temporary_workdir("repair-first-tests") as directory:
            s = self.session(RepairFirstPlannedSession, Path(directory))
            try:
                formula = '=IFERROR(A1/B1,"")'
                observed = s.tool("test_formula", {"formula": formula, "expected": 10, "explanation": "An incorrect expectation"})
                self.assertFalse(observed["matches_model_expectation"])
                self.assertTrue(s.must_revise)
                self.assertNotIn(formula, s.tested)
                with self.assertRaises(ValueError):
                    s.validate_decision(Decision("repair", formula))
            finally:
                s.book.close()

    def test_final_formula_must_be_the_exact_tested_candidate(self):
        with temporary_workdir("repair-first-tests") as directory:
            s = self.session(RepairFirstSession, Path(directory))
            try:
                s.tool("test_formula", {"formula": '=IFERROR(A1/B1,"")', "expected": "", "explanation": "Undefined quotient"})
                with self.assertRaises(ValueError):
                    s.validate_decision(Decision("repair", "=A1+B1"))
                with self.assertRaises(ValueError):
                    s.tool("probe_formula", {"formula": '=IFERROR(A1/B1,"")', "edits": [{"sheet": "Sheet1", "cell": "D1", "value": 2}], "expected": 5})
            finally:
                s.book.close()


if __name__ == "__main__":
    unittest.main()
