"""Workbook operations shared by task preparation, model tools and grading."""

from contextlib import contextmanager
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
import math
import os
import shutil
import subprocess
import tempfile

from openpyxl import load_workbook
from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils.cell import range_boundaries

from libreoffice_bridge import LibreOfficeBridge, child_environment


PROJECT_ROOT = Path(__file__).resolve().parent


def project_scratch(*parts):
    """Keep temporary paths project-local even when invoked from another directory."""
    configured = Path(os.getenv("SHEETMEDIC_SCRATCH_PATH") or PROJECT_ROOT / ".scratch").expanduser()
    directory = (PROJECT_ROOT / configured).joinpath(*parts)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def temporary_workdir(kind):
    return tempfile.TemporaryDirectory(dir=project_scratch(kind), prefix="sheetmedic-")


FUNCTIONS = set("""
    ABS AND AVERAGE AVERAGEIF AVERAGEIFS COLUMN COLUMNS CONCAT CONCATENATE
    COUNT COUNTA COUNTBLANK COUNTIF COUNTIFS EXACT FACT FALSE FILTER
    HLOOKUP IF IFERROR IFNA IFS INDEX INT ISBLANK ISERROR ISNA ISNUMBER
    ISTEXT LEFT LEN LOOKUP LOWER MATCH MAX MEDIAN MID MIN MOD NA NOT
    OR PI POWER PRODUCT RIGHT ROUND ROUNDDOWN ROUNDUP ROW ROWS SQRT
    SUBSTITUTE SUM SUMIF SUMIFS SUMPRODUCT TEXT TRIM TRUE UPPER VALUE
    VLOOKUP XLOOKUP XMATCH
""".split())

MODERN_FUNCTIONS = {
    name: "_xlfn." + name for name in ("CONCAT", "IFNA", "IFS", "XLOOKUP", "XMATCH")
}
MODERN_FUNCTIONS["FILTER"] = "_xlfn._xlws.FILTER"


@dataclass(frozen=True)
class CellResult:
    value: object
    error: str | None = None

    def as_dict(self):
        return {"value": self.value, "error": self.error}


def check_formula(formula):
    if not isinstance(formula, str) or not formula.startswith("=") or not 2 <= len(formula) <= 2048:
        raise ValueError("Expected an Excel formula starting with '=' (max 2048 characters).")
    try:
        tokens = Tokenizer(formula).items
    except TokenizerError as exc:
        raise ValueError(f"Invalid Excel formula: {exc}") from exc
    for token in tokens:
        if token.type == "FUNC" and token.subtype == "OPEN":
            name = token.value[:-1].upper().removeprefix("_XLFN.").removeprefix("_XLWS.")
            if name not in FUNCTIONS:
                raise ValueError(f"Unsupported function: {name}")
        if token.subtype == "RANGE" and any(char in token.value for char in "[]|\\"):
            raise ValueError("Only references inside this workbook are supported.")
    return tokens


def xlsx_formula(formula):
    parts = []
    for token in check_formula(formula):
        if token.type == "FUNC" and token.subtype == "OPEN":
            name = token.value[:-1].upper().removeprefix("_XLFN.").removeprefix("_XLWS.")
            parts.append(MODERN_FUNCTIONS.get(name, token.value[:-1]) + "(")
        else:
            parts.append(token.value)
    return "=" + "".join(parts)


def set_literal(sheet, address, value):
    cell = sheet[address]
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"


def iter_visible_rows(sheet, selection):
    left, top, right, bottom = range_boundaries(selection)
    if None in (left, top, right, bottom) or left > right or top > bottom:
        raise ValueError("Use a bounded range like A1:D10.")
    if (right - left + 1) * (bottom - top + 1) > 120:
        raise ValueError("Read at most 120 cells at a time.")
    if right > 16384 or bottom > 1048576:
        raise ValueError("Range falls outside the Excel grid.")
    for row in sheet.iter_rows(min_row=top, max_row=bottom, min_col=left, max_col=right):
        yield {cell.coordinate: cell.value for cell in row if cell.value is not None}


def visible_context(book):
    return {
        sheet.title: [
            {cell.coordinate: cell.value for cell in row if cell.value is not None}
            for row in sheet.iter_rows()
        ]
        for sheet in book.worksheets
    }


def snapshot(book):
    return {
        (sheet.title, cell.coordinate): (cell.data_type, cell.value)
        for sheet in book.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if cell.value is not None
    }


def same_cell(before, after):
    """Compare stored cells, allowing only tiny float serialization differences.

    Eight ULPs cover decimal/binary round trips without a broad relative/absolute
    tolerance. Integer values (including large numeric IDs), types, text and
    formulas remain exact. This is stricter than calculated-output comparison.
    """
    if before is None or after is None:
        return before is after
    kind, left = before
    other_kind, right = after
    if kind != other_kind:
        return False
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if kind == "n" and isinstance(left, float) and isinstance(right, float):
        if not math.isfinite(left) or not math.isfinite(right):
            return left == right
        if left.is_integer() and right.is_integer():
            return left == right
        return abs(left - right) <= 8 * max(math.ulp(left), math.ulp(right))
    return left == right


def same_value(actual, expected):
    if expected is None or expected == "":
        return actual is None or actual == ""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-10)
    return actual == expected


class Excel:
    def __enter__(self):
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        self.pythoncom = pythoncom
        self.app = None
        try:
            self.app = win32com.client.DispatchEx("Excel.Application")
            self.app.Visible = False
            self.app.DisplayAlerts = False
            self.app.EnableEvents = False
            self.app.AutomationSecurity = 3
            self.version = f"{self.app.Version}.{int(self.app.Build)}"
        except Exception:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        try:
            if self.app is not None:
                self.app.Quit()
        finally:
            self.app = None
            self.pythoncom.CoUninitialize()

    def calculate(self, path, locations, *, save=False):
        book = self.app.Workbooks.Open(str(path.resolve()), UpdateLinks=0, ReadOnly=not save)
        try:
            self.app.CalculateFull()
            results = []
            for sheet_name, address in locations:
                worksheet = book.Worksheets(sheet_name)
                cell = worksheet.Range(address)
                if worksheet.Evaluate(f"ISERROR({cell.Address})"):
                    results.append(CellResult(None, str(cell.Text)))
                else:
                    results.append(CellResult(cell.Value2))
            if save:
                book.Save()
            return results
        finally:
            book.Close(False)


class LibreOffice:
    def __init__(self, executable):
        self.executable = executable

    def __enter__(self):
        self.bridge = None
        self.stack = ExitStack()
        program = Path(self.executable).parent
        try:
            if (program / "python.exe").is_file() and (program / "uno.py").is_file():
                root = Path(self.stack.enter_context(temporary_workdir("libreoffice-session")))
                self.bridge = self.stack.enter_context(LibreOfficeBridge(self.executable, root))
                self.version = f"{self.bridge.version} (persistent UNO)"
            else:
                with temporary_workdir("libreoffice-version") as directory:
                    root = Path(directory)
                    self.version = subprocess.check_output(
                        [self.executable, f"-env:UserInstallation={(root / 'profile').as_uri()}", "--version"],
                        text=True, timeout=20, env=child_environment(root),
                    ).strip()
        except Exception:
            self.stack.close()
            raise
        return self

    def __exit__(self, *_):
        self.stack.close()

    def calculate(self, path, locations, *, save=False):
        with temporary_workdir("libreoffice") as directory:
            root = Path(directory)
            output = root / "out"
            output.mkdir()
            converted = output / path.name
            if self.bridge is not None:
                results = self.bridge.calculate(path, locations, converted if save else None)
                if save:
                    shutil.copyfile(converted, path)
                return [CellResult(**item) for item in results]
            process = subprocess.run(
                [self.executable, f"-env:UserInstallation={(root / 'profile').as_uri()}",
                 "--headless", "--convert-to", "xlsx", "--outdir", str(output), str(path.resolve())],
                capture_output=True, text=True, timeout=45, check=False, env=child_environment(root),
            )
            if process.returncode or not converted.is_file():
                raise RuntimeError(f"LibreOffice recalculation failed: {process.stderr.strip()}")
            book = load_workbook(converted, data_only=True)
            results = []
            for sheet, address in locations:
                cell = book[sheet][address]
                results.append(CellResult(None, str(cell.value)) if cell.data_type == "e"
                               else CellResult(cell.value))
            book.close()
            if save:
                shutil.copyfile(converted, path)
            return results


@contextmanager
def calculation_engine(name, soffice):
    engine = Excel() if name == "excel" else LibreOffice(soffice)
    with engine:
        yield engine
