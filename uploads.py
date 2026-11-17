"""Validate small local XLSX packages before handing them to a calculation engine."""

from io import BytesIO
from pathlib import PurePosixPath
import re
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils.exceptions import InvalidFileException

from scoped_repair import REFERENCE
from workbooks import FUNCTIONS


MAX_UPLOAD = 4 * 1024 * 1024
MAX_EXPANDED = 24 * 1024 * 1024
MAX_SHEETS = 7
MAX_ROWS = 250
MAX_COLUMNS = 50
BROKEN_FUNCTIONS = {
    "ADD", "AVE", "AVERAG", "AVERGE", "AVEREG", "COMISSION", "COUNTF",
    "MIM", "ROUNG", "SUMM", "SUMQUOTE", "SUMS", "SUMX", "UNRECOGNIZEDFUNCTION",
}
FORBIDDEN_PARTS = (
    "xl/vbaproject", "xl/externallinks/", "xl/connections", "xl/querytables/",
    "xl/embeddings/", "xl/activex/", "xl/webextensions/", "xl/model/", "xl/macrosheets/",
)
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")


class UploadError(ValueError):
    pass


def check_archive(data):
    if len(data) > MAX_UPLOAD:
        raise UploadError("Use an XLSX file under 4 MB.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            parts = archive.infolist()
            if len(parts) > 256 or sum(part.file_size for part in parts) > MAX_EXPANDED:
                raise UploadError("This workbook package is too large.")
            names = {part.filename.casefold() for part in parts}
            if len(names) != len(parts) or "[content_types].xml" not in names or "xl/workbook.xml" not in names:
                raise UploadError("Expected a standard XLSX workbook.")
            for part in parts:
                filename = part.filename.casefold()
                file = PurePosixPath(filename)
                if file.is_absolute() or ".." in file.parts or "\\" in filename or part.flag_bits & 1:
                    raise UploadError("The workbook contains an unsupported package entry.")
                if filename.startswith(FORBIDDEN_PARTS):
                    raise UploadError("Use a workbook with local cells and formulas only.")
                if filename.endswith((".xml", ".rels")):
                    xml = archive.read(part)
                    if re.search(br"<!\s*(?:doctype|entity)", xml.replace(b"\x00", b""), flags=re.I):
                        raise UploadError("XML declarations of external resources are unsupported.")
                    if filename.endswith(".rels"):
                        rels = ElementTree.fromstring(xml)
                        if any(item.get("TargetMode", "").casefold() == "external" for item in rels):
                            raise UploadError("External file, data or link relationships are unsupported.")
    except (BadZipFile, ElementTree.ParseError, OSError, RuntimeError) as exc:
        raise UploadError("Could not read this XLSX workbook.") from exc


def local_references(formula):
    if not isinstance(formula, str) or len(formula) > 2048:
        raise UploadError("Some formulas use an unsupported format.")
    try:
        tokens = Tokenizer(formula).items
    except TokenizerError as exc:
        raise UploadError("A formula could not be parsed.") from exc
    for token in tokens:
        if token.type == "FUNC" and token.subtype == "OPEN":
            name = token.value[:-1].upper().removeprefix("_XLFN.").removeprefix("_XLWS.")
            if name not in FUNCTIONS | BROKEN_FUNCTIONS:
                raise UploadError(f"Unsupported function in workbook: {name}.")
        if token.subtype == "RANGE":
            sheet, separator, address = token.value.rpartition("!")
            if any(char in token.value for char in "[]|\\"):
                raise UploadError("Only local cell references are supported.")
            if not REFERENCE.fullmatch(address) and not NAME.fullmatch(address):
                raise UploadError("The workbook contains an unsupported formula reference.")
            yield sheet.removeprefix("'").removesuffix("'").replace("''", "'") if separator else None, address


def validate_workbook(data, *, read_sheets=None):
    check_archive(data)
    try:
        book = load_workbook(BytesIO(data), keep_links=False)
    except (ValueError, OSError, KeyError, TypeError, InvalidFileException, SyntaxError) as exc:
        raise UploadError("Could not open the XLSX workbook.") from exc
    try:
        if not book.worksheets or len(book.worksheets) > MAX_SHEETS:
            raise UploadError(f"Use a workbook with between one and {MAX_SHEETS} worksheets.")
        names = {name.casefold() for name in book.sheetnames}
        selected = {name.casefold() for name in read_sheets} if read_sheets is not None else None
        if selected is not None and not selected <= names:
            raise UploadError("The selected worksheets could not be found.")
        # Unresolved names can cause #NAME? in the input. Defined names, if
        # present, are limited to direct, local ranges.
        defined = {}
        for name, entry in book.defined_names.items():
            destinations = list(entry.destinations) if entry.type == "RANGE" else []
            if not destinations or any(sheet.casefold() not in names or not REFERENCE.fullmatch(ref)
                                       for sheet, ref in destinations):
                raise UploadError("Use defined names that refer directly to local cell ranges.")
            defined[name.casefold()] = {sheet.casefold() for sheet, _ in destinations}
        for sheet in book.worksheets:
            if sheet.max_row > MAX_ROWS or sheet.max_column > MAX_COLUMNS:
                raise UploadError(f"Each sheet must fit within {MAX_ROWS} rows and {MAX_COLUMNS} columns.")
            if sheet.defined_names:
                raise UploadError("Worksheet-scoped defined names are unsupported.")
            for row in sheet.iter_rows():
                for cell in row:
                    if cell.data_type != "f":
                        continue
                    for name, address in local_references(cell.value):
                        dependencies = defined.get(address.casefold(), set())
                        if name:
                            dependencies = dependencies | {name.casefold()}
                        if not dependencies <= names:
                            raise UploadError("The workbook contains a reference to an unavailable worksheet.")
                        if selected is not None and sheet.title.casefold() in selected and not dependencies <= selected:
                            raise UploadError(f"Select {sheet.title}'s supporting worksheets before running the repair.")
        return [{"name": sheet.title, "range": sheet.calculate_dimension()} for sheet in book.worksheets]
    finally:
        book.close()
