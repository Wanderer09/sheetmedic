import unittest

from official_synthetic200 import complexity, ranking


class SelectionTests(unittest.TestCase):
    def test_function_structure_ignores_quoted_function_names(self):
        self.assertEqual(complexity('="SUM(IF(A1))"')["function_calls"],0)
        nested=complexity('=IF(A1=0,0,SUM(B1:B2))')
        self.assertEqual(nested["function_nesting_depth"],2)
        self.assertEqual(nested["function_calls"],2)

    def test_official_difficulty_precedes_structure_and_ties_are_stable(self):
        def row(level,formula,index):
            return {"difficulty_field_value":level,"complexity":complexity(formula),"source_index":index}
        simple_hard=row("hard","=A1",10)
        complex_medium=row("medium","=IF(A1=0,0,SUM(B1:B2))",3)
        self.assertGreater(ranking(simple_hard),ranking(complex_medium))
        self.assertGreater(ranking(row("medium","=A1/B1",1)),ranking(row("medium","=A1/B1",2)))


if __name__=="__main__":unittest.main()
