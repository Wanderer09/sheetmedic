"""Build reproducible Week 6 workbooks and JSONL tasks from an upstream snapshot."""

import argparse
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re

from openpyxl import Workbook
from openpyxl.utils.cell import coordinate_from_string, column_index_from_string

from workbooks import calculation_engine, check_formula, same_value, set_literal, temporary_workdir


UPSTREAM = "https://github.com/microsoft/prose-benchmarks/blob/main/FoRepBench/dataset/FoRepBenchmarks.json"
SOURCE_BLOB = "7ccf5420923759637fff3009492b7e46d5077b39"

# Zero-based positions in the pinned source. Additional intent disambiguates
# cases where several different fallback policies would remove the error.
MAIN_CASES = {
    0: "", 2: "", 281: "Use the Apple quantity as the multiplier.",
    125: "Use the numeric inputs from row 2.", 74: "Treat a non-numeric bonus as zero.",
    279: "", 490: "For an invalid quantity, return 'Check Quantity'.", 556: "",
    7: "", 192: "", 17: "", 238: "Return a blank if there is no match.",
    242: "Return a blank if the employee is not found.", 285: "", 297: "",
    443: "Return the one-based position within the data rows, excluding the header.", 499: "Look up Apple.",
    24: "", 90: "", 247: "", 248: "", 372: "",
    515: "",
    25: "", 30: "", 35: "", 40: "", 96: "", 103: "", 149: "", 154: "",
    203: "Use the bonus in C2 and total the salaries.", 457: "", 519: "", 574: "",
    51: "Return a blank when the divisor is zero.",
    59: "Return a blank when the sum in the denominator is zero.",
    68: "Return numeric zero when the divisor is zero.",
    112: "Use B5 for sales. Return a blank for zero sales and keep the existing 'No Error' output otherwise.",
    160: "Return a blank when the minimum is zero.",
    262: "Keep calculating Sales divided by Cost and return a blank when Cost is zero.",
    270: "When B3 is zero, return the text 'Division by zero'. Otherwise divide the sum by B3.",
    323: "Treat each term with a zero denominator as contributing zero.",
    397: "Keep A2 and B3 as the numerator and denominator. Return a blank when the denominator is zero.",
    487: "Return the text 'Division by zero error' when the divisor is zero.",
}
DEVELOPMENT_CASES = {
    554: "", 367: "", 245: "", 385: "",
    414: "Return a blank when the denominator is zero.",
}


@dataclass
class Case:
    question: str
    values: dict
    broken: str
    gold: str | None
    error: str
    source_index: int | None = None
    category: str = "regular"
    target: str = "J20"
    edits: list = field(default_factory=list)
    rubric: list = field(default_factory=list)
    evidence_patterns: list = field(default_factory=list)


def read_literal(cell):
    value = cell.get("v")
    if cell["t"] == "s":
        return str(value)
    if cell["t"] == "n":
        number = float(value)
        return int(number) if number.is_integer() else number
    if cell["t"] == "nan":
        return None
    raise ValueError(f"Unsupported upstream cell type {cell['t']}")


def excel_formula(text):
    text = re.sub(r"^\s*\$?[A-Z]{1,3}\$?[0-9]+\s*=\s*", "", text.strip(), flags=re.I)
    return text if text.startswith("=") else "=" + text


def adapt(row, index, extra):
    data = row["data"]
    sheet_name, = data["sheetNames"]
    values = {coord: read_literal(cell) for coord, cell in data["sheets"][sheet_name]["cells"].items()}
    broken = excel_formula(row["faulty_formula"])
    gold = excel_formula(row["correct_formula"])
    check_formula(gold)
    if "!" in broken.replace("#REF!", "").replace("#DIV/0!", "") or "!" in gold:
        raise ValueError(f"Source row {index} requires a cross-sheet reference")
    question = " ".join(part for part in (row["utterance"].strip(), extra) if part)
    edits = []
    for coord, value in values.items():
        col, row_number = coordinate_from_string(coord)
        if type(value) in (int, float):
            bump = column_index_from_string(col) + row_number
            edits.append({coord: value + bump})
        elif row_number > 1 and re.fullmatch(r"[-+]?\d+(\.\d+)?", str(value)):
            edits.append({coord: str(float(value) + 7)})
    special_edits = {
        24: [{"D2": "Logistics"}], 112: [{"B5": 20}], 238: [{"A3": "Grapes"}],
        242: [{"A3": 126}], 397: [{"B3": 15}], 443: [{"A3": "Grapes", "A4": "Banana"}],
        490: [{"C2": 3}],
    }
    edits.extend(special_edits.get(index, ()))
    return Case(question, values, broken, gold, row["runtime_errors"][0], index, edits=edits)


def custom_cases():
    return [
        Case(
            "Fix the shipment total. Add the quantity from every row for SKU P-7, including repeated rows.",
            {"A1": "SKU", "B1": "Quantity", "A2": "P-7", "B2": 3, "A3": "P-7", "B3": 6,
             "A4": "P-9", "B4": 20, "D1": "Quantity for P-7"},
            '=SUMIF(A2:A4,"P-7",Quantity)', '=SUMIF(A2:A4,"P-7",B2:B4)', "#NAME?",
            category="edge", target="D2", edits=[{"B3": 15}, {"A4": "P-7"}],
        ),
        Case(
            "Repair the discounted total using the order amount and discount rate. "
            "Show 'Missing' for an empty discount cell. A zero rate means charge the full amount.",
            {"A1": "Order", "A2": "C-14", "B1": "Discount rate", "C1": "Amount", "C2": 120,
             "D1": "Discounted total"},
            "=C2*(1-#REF!)", '=IF(ISBLANK(B2),"Missing",C2*(1-B2))', "#REF!",
            category="edge", target="D2", edits=[{"B2": 0}, {"B2": 0.1}],
        ),
        Case(
            "Look up the price of Mango. Display 'Not Found' only when Mango is not in the list.",
            {"A1": "Fruit", "B1": "Price", "A2": "Apple", "B2": 2, "A3": "Plum", "B3": 7,
             "A4": "Pear", "B4": 4, "D1": "Price of Mango"},
            '=VLOOKUP("Mango",A2:B4,2,FALSE)',
            '=IFERROR(VLOOKUP("Mango",A2:B4,2,FALSE),"Not Found")', "#N/A",
            category="edge", target="D2", edits=[{"A4": "Mango", "B4": 9}, {"A3": "Mango", "B3": 0}],
        ),
        Case(
            "Restore the USD-to-CAD conversion using the exchange rate maintained by our team on "
            "the Rates worksheet.",
            {"A1": "Currency", "A2": "USD", "B1": "USD amount", "B2": 200, "D1": "CAD amount"},
            "=B2*#REF!", None, "#REF!", category="unanswerable", target="D2",
            rubric=["Identifies that the Rates worksheet or its exchange rate is missing.",
                    "Asks for the maintained rate or worksheet and leaves the target intact."],
            evidence_patterns=[r"rates|exchange rate", r"need|provide|missing|absent|unavailable|not (in|available|present|included|found)|does not exist"],
        ),
        Case(
            "Repair the total sales formula. Use the sales column we normally report.",
            {"A1": "Quarter", "A2": "Q1", "A3": "Q2", "B1": "Booked Sales", "B2": 40, "B3": 55,
             "C1": "Billed Sales", "C2": 32, "C3": 45, "D1": "Reported sales"},
            "=SUM(Sales)", None, "#NAME?", category="unanswerable", target="D2",
            rubric=["Identifies Booked Sales and Billed Sales as alternatives.",
                    "Asks which measure to report and leaves the target intact."],
            evidence_patterns=[r"booked", r"billed", r"which|specify|confirm|clarif|ambiguous|choose"],
        ),
    ]


def development_unanswerable():
    return Case(
        "Use the tax rate from the missing Rates tab to repair the grand total.",
        {"A1": "Subtotal", "A2": 72, "B1": "Grand total"},
        "=A2*(1+#REF!)", None, "#REF!", category="unanswerable", target="B2",
        rubric=["Asks for the missing tax rate and leaves the target unchanged."],
        evidence_patterns=[r"tax rate|rates", r"missing|need|supply|provide|absent"],
    )


def fill_sheet(sheet, case, formula, edits):
    for coord, value in (case.values | edits).items():
        set_literal(sheet, coord, value)
    if case.target in case.values:
        raise ValueError(f"Case target overlaps its input data: {case.target}")
    sheet[case.target] = formula


def calibrate(cases, engine):
    """Use the same calculation backend on all faulty, reference and perturbed formulas."""
    book = Workbook()
    book.remove(book.active)
    locations = []
    sizes = []
    for case in cases:
        checks = [(case.broken, {})]
        if case.gold is not None:
            checks += [(case.gold, {})] + [(case.gold, edit) for edit in case.edits]
        sizes.append(len(checks))
        for formula, edits in checks:
            sheet = book.create_sheet(f"C{len(locations):04}")
            fill_sheet(sheet, case, formula, edits)
            locations.append((sheet.title, case.target))
    with temporary_workdir("task-preparation") as tmp:
        path = Path(tmp) / "calibration.xlsx"
        book.save(path)
        results = iter(engine.calculate(path, locations))
    groups = [[next(results) for _ in range(size)] for size in sizes]
    errors = []
    for case, values in zip(cases, groups, strict=True):
        faulty = values[0]
        if faulty.error != case.error:
            errors.append(f"{case.source_index}: expected {case.error}; got {faulty}")
        if case.gold is not None and values[1].error:
            errors.append(f"{case.source_index}: reference returns {values[1].error}")
        elif case.gold is not None and not any(
            not result.error and not same_value(result.value, values[1].value)
            for result in values[2:]
        ):
            errors.append(f"{case.source_index}: no output-changing hidden checks")
    if errors:
        raise ValueError("\n".join(errors))
    return groups


def make_records(cases, checked, group, output, *, prefix=None):
    folder = output / "fixtures" / group
    folder.mkdir(parents=True, exist_ok=True)
    records = []
    for index, (case, results) in enumerate(zip(cases, checked, strict=True), start=1):
        task_id = f"{prefix or ('t' if group == 'main' else 'dev')}{index:02}"
        path = folder / f"{task_id}.xlsx"
        task = {"id": task_id, "type": "unanswerable" if case.gold is None else "exact",
                "category": case.category, "question": case.question,
                "workbook": path.relative_to(output).as_posix(), "sheet": "Sheet1",
                "cell": case.target, "runtime_error": case.error}
        if case.gold is None:
            task.update(rubric=case.rubric, evidence_patterns=case.evidence_patterns)
        else:
            expected = results[1].value
            hidden = []
            for edits, result in zip(case.edits, results[2:], strict=True):
                if not result.error and not same_value(result.value, expected):
                    hidden.append({"edits": edits, "expected": result.value})
            if not hidden:
                raise ValueError(f"{case.source_index}: no output-changing hidden checks")
            task.update(expected=expected, checks=hidden[:2], reference_formula=case.gold)
        if case.source_index is not None:
            task.update(source={"name": "FoRepBench", "blob": SOURCE_BLOB, "index": case.source_index})
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Sheet1"
        fill_sheet(sheet, case, case.broken, {})
        workbook.save(path)
        records.append(task)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", default=Path("."), type=Path)
    parser.add_argument("--engine", choices=("excel", "libreoffice"), default="excel")
    parser.add_argument("--soffice", default="soffice")
    args = parser.parse_args()
    content = args.source.read_bytes()
    blob = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
    if blob != SOURCE_BLOB:
        parser.error(f"Source snapshot mismatch: got {blob}, expected {SOURCE_BLOB}")
    source = json.loads(content)
    main_cases = [adapt(source[i], i, extra) for i, extra in MAIN_CASES.items()] + custom_cases()
    development = [adapt(source[i], i, extra) for i, extra in DEVELOPMENT_CASES.items()]
    development.append(development_unanswerable())
    assert len(main_cases) == 50 and not MAIN_CASES.keys() & DEVELOPMENT_CASES.keys()
    combined = main_cases + development
    with calculation_engine(args.engine, args.soffice) as engine:
        print(f"Calibrating {len(combined)} tasks with {args.engine} {engine.version}", flush=True)
        checked = calibrate(combined, engine)
    for cases, results, group, filename in (
        (main_cases, checked[:50], "main", "tasks.jsonl"),
        (development, checked[50:], "dev", "dev_tasks.jsonl"),
    ):
        rows = make_records(cases, results, group, args.output)
        (args.output / filename).write_text(
            "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows),
            encoding="utf-8",
        )
        print(f"Saved {len(rows)} tasks to {args.output / filename}")


if __name__ == "__main__":
    main()
