from copy import deepcopy
import hashlib
from pathlib import Path
import unittest

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.formula import ArrayFormula

from official_data import build_workbook, expression, literal, target_location
from official_engine import OfficialArrayEngine
from official_eval import OfficialReActSession, exact_value
from workbooks import CellResult, temporary_workdir


class OfficialTests(unittest.TestCase):
    def test_formula_transport_does_not_repair_or_change_comparisons(self):
        self.assertEqual(expression('Sheet1!D2=B2*C2'),'=B2*C2')
        self.assertEqual(expression("'Sheet 1'!$D$2=B2*C2"),'=B2*C2')
        self.assertEqual(expression('D3 = B3/C3'),'= B3/C3')
        self.assertEqual(expression('=D3=B3/C3'),'=D3=B3/C3')
        self.assertEqual(expression('=IF(B4=0,"",C2/B4))'),'=IF(B4=0,"",C2/B4))')

    def test_cell_types_keep_numeric_text_and_restore_embedded_formulas(self):
        self.assertEqual(literal({'t':'s','v':'001'}),('001','s'))
        self.assertEqual(literal({'t':'n','v':'nan'}),(None,'n'))
        self.assertEqual(literal({'t':'z'}),(None,'n'))
        self.assertEqual(literal({'t':'e','v':'#VALUE!','f':'A1+1'}),('=A1+1','f'))
        self.assertEqual(literal({'t':'e','v':'#N/A'}),('#N/A','e'))

    def test_inferred_target_stays_outside_inputs_and_array_engine_preserves_original_file(self):
        row={'data':{'sheetNames':['Sheet1'],'sheets':{'Sheet1':{'cells':{'A1':{'t':'n','v':'3'},'B1':{'t':'s','v':'=literal'}}}}},
             'faulty_formula':'=SUM(A1:A9)+Unknown','correct_formula':'=SUM(A1:A9)'}
        before=deepcopy(row)
        sheet,cell,placement=target_location(row)
        self.assertEqual(placement,'empty_cell_outside_input_ranges')
        self.assertNotEqual(cell,'B1')
        with temporary_workdir('official-tests') as directory:
            path=Path(directory)/'input.xlsx';build_workbook(row,path)
            digest=hashlib.sha256(path.read_bytes()).digest()
            class Engine:
                version='test'
                def calculate(inner,path,locations,**kwargs):
                    book=load_workbook(path)
                    self.assertIsInstance(book[sheet][cell].value,ArrayFormula)
                    self.assertEqual(book['Sheet1']['B1'].data_type,'s')
                    book.close();return [CellResult(3)]
            result,=OfficialArrayEngine(Engine()).calculate(path,[(sheet,cell)])
            self.assertEqual(result.value,3)
            self.assertEqual(hashlib.sha256(path.read_bytes()).digest(),digest)
        self.assertEqual(row,before)

    def test_exact_result_remains_distinct_from_numeric_tolerance(self):
        self.assertFalse(exact_value(1.0+1e-12,1.0))
        self.assertTrue(exact_value(None,''))
        self.assertFalse(exact_value(True,1))

    def test_official_adapter_leaves_cycle_detection_to_execution(self):
        from types import SimpleNamespace
        session=OfficialReActSession.__new__(OfficialReActSession)
        session.read_sheets={'Sheet1'};session.request=SimpleNamespace(sheet='Sheet1')
        session.check_candidate('=IF(A1=3,0,B1)')
        with self.assertRaises(ValueError):session.check_candidate('=Other!A1')


if __name__=='__main__':unittest.main()
