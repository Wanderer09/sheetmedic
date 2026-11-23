from pathlib import Path
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.workbook.defined_name import DefinedName

from chain_repair import ChainRepairSession
from workbooks import CellResult, temporary_workdir


class ChainRepairTests(unittest.TestCase):
    def setUp(self):
        scratch = Path(self.enterContext(temporary_workdir("chain-tests")))
        self.source = scratch / "source.xlsx"
        book = Workbook()
        report = book.active
        report.title = "Report"
        report["A2"] = "=HelperTotal+10"
        calc = book.create_sheet("Shipping Calc")
        calc["A2"] = 5
        calc["B2"] = "=A2*2"
        calc["C2"] = "=SUM(B2:B3)"
        calc["D2"] = "=A2+1"
        book.defined_names.add(DefinedName("HelperTotal", attr_text="'Shipping Calc'!$C$2"))
        book.save(self.source)
        book.close()

        class Engine:
            def calculate(self, path, locations):
                cells = {("Report", "A2"): 20, ("Shipping Calc", "C2"): 10, ("Shipping Calc", "B2"): 10}
                if path.name == "trial.xlsx":
                    cells = {("Report", "A2"): 20, ("Shipping Calc", "C2"): 15, ("Shipping Calc", "B2"): 15}
                return [CellResult(cells[location]) for location in locations]

        self.agent = ChainRepairSession(self.source, Engine(), scratch, "The total is wrong.", [])
        self.addCleanup(self.agent.book.close)
        self.agent.inspect("Report", "A2")

    def test_follows_named_and_range_references_and_blocks_unrelated_edits(self):
        self.assertEqual(set(self.agent.original_chain), {
            ("Report", "A2"), ("Shipping Calc", "C2"), ("Shipping Calc", "B2"),
        })
        with self.assertRaisesRegex(ValueError, "inspected path"):
            self.agent.test([{"sheet": "Shipping Calc", "cell": "D2", "formula": "=A2*3", "expected": 15}], 20)
        with self.assertRaisesRegex(ValueError, "circular reference"):
            self.agent.test([{"sheet": "Shipping Calc", "cell": "B2", "formula": "=C2*3", "expected": 15}], 20)

    def test_only_verified_trial_is_eligible_for_commit(self):
        edits = [{"sheet": "Shipping Calc", "cell": "B2", "formula": "=A2*3", "expected": 15},
                 {"sheet": "Report", "cell": "A2", "formula": "=HelperTotal+5", "expected": 20}]
        result = self.agent.test(edits, 20)
        self.assertTrue(result["passed"])
        self.assertEqual(self.agent.parse('{"status":"repair","reason":"Verified","trial":1}').status, "repair")
        original = load_workbook(self.source)
        self.addCleanup(original.close)
        self.assertEqual(original["Shipping Calc"]["B2"].value, "=A2*2")
        edits[0]["expected"] = 14
        self.assertFalse(self.agent.test(edits, 20)["passed"])
        with self.assertRaisesRegex(ValueError, "passing trial"):
            self.agent.parse('{"status":"repair","reason":"Verified","trial":1}')


if __name__ == "__main__":
    unittest.main()
