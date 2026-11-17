# SheetMedic

SheetMedic is a course project for diagnosing, repairing, and testing spreadsheet formulas. The Week 6 comparison uses a ReAct agent and a single-call baseline based on FoRepBench.

Install the Python dependencies with python -m pip install -r requirements.txt. Workbook operations use openpyxl. Formula recalculation uses Microsoft Excel through background COM automation on Windows or a local LibreOffice installation.

The implementation starts with the workbook and recalculation layer, then adds the task set, the two model workflows, and the evaluation harness.
