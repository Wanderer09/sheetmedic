"""Use explicit single-cell array evaluation for the Calc.ts-style benchmark.

Official seed references include SUM(COUNTIF(range, array)) and TEXTJOIN(IF(array)).
Importing them as legacy scalar XLSX formulas silently applies implicit intersection
in LibreOffice. Matrix entry preserves their array semantics without rewriting the
expressions. Apply the same evaluation mode to faulty, reference and model formulas.
"""

from pathlib import Path
import shutil

from openpyxl import load_workbook
from openpyxl.worksheet.formula import ArrayFormula

from workbooks import temporary_workdir


class OfficialArrayEngine:
    def __init__(self, engine):
        self.engine=engine
        self.version=engine.version + "; uniform single-cell array evaluation"

    def calculate(self,path,locations,*,save=False):
        with temporary_workdir("official-array-evaluation") as directory:
            converted=Path(directory)/"array-evaluation.xlsx"
            book=load_workbook(path)
            try:
                for sheet in book:
                    for row in sheet:
                        for cell in row:
                            if cell.data_type=="f" and isinstance(cell.value,str):
                                cell.value=ArrayFormula(ref=cell.coordinate,text=cell.value)
                book.save(converted)
            finally: book.close()
            results=self.engine.calculate(converted,locations,save=save)
            if save: shutil.copyfile(converted,path)
            return results
