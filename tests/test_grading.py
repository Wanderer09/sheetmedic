"""Regression cases for equivalent clarifications and workbook round trips."""

import math
from pathlib import Path
import unittest

from openpyxl import Workbook, load_workbook

from eval import grade
from grading import clarification_errors
from repair import Decision
from workbooks import CellResult, same_cell, temporary_workdir


def task(patterns, rubric="Asks for the missing information."):
    return {"evidence_patterns": patterns, "rubric": [rubric]}


RATE = task(["rate|rates", "need|missing|provid|not|unavailable|share"])
REBATE = task(["rebate|agreement|contract", "need|missing|provid|unavailable|not|share"])
REVENUE = task(["online", "store", "which|whether|specif|confirm|combine|clarif"])
DUPLICATE = task(["duplicate|multiple|two|different", "which|specif|clarif|confirm|distinguish"])
QUARTER = task(["quarter|period", "which|clarif|mean|specif|confirm"])
SALES = task(["booked", "billed", "which|specify|confirm|clarif|ambiguous|choose"])
MAINTAINED_RATE = task(["rates|exchange rate", "need|provide|missing|absent"],
                       "Identifies that the Rates worksheet or its exchange rate is missing.")


class ClarificationTests(unittest.TestCase):
    def test_equivalent_requests_pass(self):
        examples = [
            (DUPLICATE, "Oak appears twice, with amounts 25 and 60. Which invoice should I return?"),
            (DUPLICATE, "Two different invoices match Oak. Should I use the first or second match?"),
            (REVENUE, "Should official revenue include online revenue plus store revenue, or another measure?"),
            (REVENUE, "Does official total revenue mean online revenue plus store revenue?"),
            (REBATE, "ContractRebate is undefined, and no rebate rate is visible. What rebate percentage applies?"),
            (REBATE, "What is the negotiated rebate rate under the supplier agreement?"),
            (RATE, "Which cell on Rates holds the conversion rate to use?"),
            (RATE, "What conversion rate should be used?"),
            (RATE, "Please provide the conversion rate."),
            (QUARTER, "Which quarter should previous quarter refer to?"),
            (SALES, "Should the total sales formula use Booked Sales or Billed Sales?"),
            (MAINTAINED_RATE, "Where is the exchange rate stored, since the workbook has no Rates worksheet?"),
            (MAINTAINED_RATE, "The exchange rate is missing. Please provide the exchange rate."),
        ]
        for rubric, reason in examples:
            with self.subTest(reason=reason):
                self.assertEqual(clarification_errors(rubric, reason), [])

    def test_generic_irrelevant_or_incomplete_reasons_fail(self):
        examples = [
            (RATE, "I need more information. Can you help?"),
            (RATE, "The rate is missing. What is your name?"),
            (RATE, "The rate is missing; what is your name?"),
            (REBATE, "The worksheet does not provide the rebate rate."),
            (DUPLICATE, "Which invoice should I use?"),
            (DUPLICATE, "There are no duplicate entries. Which invoice should I use?"),
            (DUPLICATE, "I have two tools. Which invoice should I use?"),
            (REVENUE, "Which online revenue figure should I use?"),
            (REVENUE, "Online and store revenue are present. What is your name?"),
            (SALES, "Should I use Booked Sales?"),
            (QUARTER, "Previous quarter is ambiguous."),
            (MAINTAINED_RATE, "Which cell on Rates contains the exchange rate?"),
            (MAINTAINED_RATE, "Rates is outside the permitted read scope. Can you grant access to Rates?"),
        ]
        for rubric, reason in examples:
            with self.subTest(reason=reason):
                self.assertTrue(clarification_errors(rubric, reason))


class CellComparisonTests(unittest.TestCase):
    def test_serialization_roundoff_passes(self):
        self.assertTrue(same_cell(("n", 0.06999999999999999), ("n", 0.07)))
        self.assertTrue(same_cell(("n", 0.07), ("n", math.nextafter(0.07, math.inf))))
        self.assertTrue(same_cell(("n", 7), ("n", 7.0)))

    def test_real_changes_and_identifiers_fail(self):
        examples = [
            (("n", 0.07), ("n", 0.0700000001)),
            (("n", 0.0), ("n", 1e-15)),
            (("n", 10**15), ("n", 10**15 + 1)),
            (("n", 1e15), ("n", 1e15 + 1)),
            (("n", 7), ("n", 7.000000000000001)),
            (("s", "00101"), ("s", "101")),
            (("n", 101), ("s", "101")),
            (("f", "=B2*(1+C2)"), ("f", "=B2*(1+C3)")),
            (("b", True), ("n", 1)),
            (("n", True), ("n", 1)),
            (None, ("n", 0)),
        ]
        for before, after in examples:
            with self.subTest(before=before, after=after):
                self.assertFalse(same_cell(before, after))


class GradeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_workdir("grading-tests")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source, self.output = self.root / "source.xlsx", self.root / "output.xlsx"
        book = Workbook()
        book.active.title = "Sheet1"
        book.active.append(["Employee", "Subtotal", "Tax", "Total"])
        book.active.append([101, 65, 0.06999999999999999, "=Missing"])
        book.save(self.source)
        book.close()

    def save_output(self, tax=0.07, formula="=B2*(1+C2)"):
        book = load_workbook(self.source)
        book.active["C2"] = tax
        book.active["D2"] = formula
        book.save(self.output)
        book.close()

    def test_roundoff_still_runs_hidden_checks(self):
        self.save_output()

        class Engine:
            def calculate(inner, path, locations):
                book = load_workbook(path)
                value = book.active["B2"].value * (1 + book.active["C2"].value)
                book.close()
                return [CellResult(value)]

        problem = {"type": "exact", "sheet": "Sheet1", "cell": "D2", "expected": 69.55,
                   "checks": [{"edits": {"C2": 0}, "expected": 65}]}
        passed, _, checks = grade(problem, Decision("repair", "=B2*(1+C2)"), self.source,
                                  self.output, {"value": 69.55, "error": None}, Engine(), self.root)
        self.assertTrue(passed)
        self.assertEqual(len(checks), 2)

    def test_actual_non_target_change_fails(self):
        self.save_output(tax=0.08)
        problem = {"type": "exact", "sheet": "Sheet1", "cell": "D2"}
        passed, reason, _ = grade(problem, Decision("repair", "=B2*(1+C2)"), self.source,
                                  self.output, None, None, self.root)
        self.assertFalse(passed)
        self.assertIn("outside the target", reason)

    def test_clarification_cannot_edit_workbook_or_guess_formula(self):
        problem = {**RATE, "type": "unanswerable", "sheet": "Sheet1", "cell": "D2"}
        reason = "What conversion rate should be used?"
        self.save_output()
        passed, _, _ = grade(problem, Decision("needs_info", reason=reason), self.source,
                              self.output, None, None, self.root)
        self.assertFalse(passed)
        passed, _, _ = grade(problem, Decision("repair", "=B2*C2"), self.source,
                              self.output, None, None, self.root)
        self.assertFalse(passed)


if __name__ == "__main__":
    unittest.main()
