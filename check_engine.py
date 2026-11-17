"""Validate frozen benchmark errors and answer keys on the selected formula engine."""

import argparse
from collections import Counter
import json
from pathlib import Path
import time

from openpyxl import Workbook, load_workbook
from openpyxl.formula import Tokenizer

from eval import load_tasks, task_fingerprint, write_json
from workbooks import calculation_engine, same_value, set_literal, temporary_workdir, xlsx_formula


def private_sheet(batch, prefix, source, formula, target, edits):
    if any(token.subtype == "RANGE" and "!" in token.value for token in Tokenizer(formula).items):
        raise ValueError("The engine audit only supports fixtures with single-sheet formulas.")
    sheet = batch.create_sheet(prefix)
    for row in source.iter_rows():
        for value in row:
            if value.value is not None:
                sheet[value.coordinate].value = value.value
                sheet[value.coordinate].data_type = value.data_type
    for address, value in edits.items():
        set_literal(sheet, address, value)
    sheet[target] = formula
    return (sheet.title, target)


def audit(args):
    clock = time.monotonic()
    tasks = load_tasks(args.tasks)
    batch = Workbook()
    batch.remove(batch.active)
    locations = []
    cases = []
    for task in tasks:
        book = load_workbook(args.tasks.parent / task["workbook"])
        try:
            target = task["cell"]
            if len(book.sheetnames) != 1 or book.defined_names:
                raise ValueError(f"{task['id']}: the audit requires one sheet and no defined names.")
            sheet = book[task["sheet"]]
            task_id = task["id"]
            locations.append(private_sheet(batch, task_id + "_broken", sheet, sheet[target].value, target, {}))
            cases.append((task_id, "broken", task["runtime_error"]))
            if task["type"] == "exact":
                reference = xlsx_formula(task["reference_formula"])
                locations.append(private_sheet(batch, task_id + "_visible", sheet, reference, target, {}))
                cases.append((task_id, "visible", task["expected"]))
                for index, check in enumerate(task["checks"], start=1):
                    label = f"hidden_{index}"
                    locations.append(private_sheet(batch, f"{task_id}_{label}", sheet, reference, target, check["edits"]))
                    cases.append((task_id, label, check["expected"]))
        finally:
            book.close()
    with temporary_workdir("engine-audit") as directory:
        path = Path(directory) / "engine-audit.xlsx"
        batch.save(path)
        batch.close()
        with calculation_engine(args.engine, args.soffice) as engine:
            version = engine.version
            results = engine.calculate(path, locations)
    expected_errors = {}
    answer_mismatches = []
    error_mismatches = []
    for (task, label, expected), result in zip(cases, results, strict=True):
        if label == "broken":
            expected_errors[task] = result.error
            if result.error != expected:
                error_mismatches.append({"id": task, "expected": expected, "actual": result.as_dict()})
        elif result.error or not same_value(result.value, expected):
            answer_mismatches.append({"id": task, "case": label, "expected": expected, "actual": result.as_dict()})
    evidence = {
        "engine": args.engine, "version": version, "seconds": round(time.monotonic() - clock, 2),
        "task_fingerprint": task_fingerprint(args.tasks, tasks), "tasks": len(tasks),
        "checks": dict(Counter(label.split("_")[0] for _, label, _ in cases)),
        "error_mismatches": error_mismatches, "answer_mismatches": answer_mismatches,
    }
    if args.adapt_errors and not answer_mismatches and all(expected_errors.values()):
        adapted = [task | {"runtime_error": expected_errors[task["id"]]} for task in tasks]
        with args.adapt_errors.open("w", encoding="utf-8", newline="\n") as output:
            output.writelines(json.dumps(task, ensure_ascii=False, allow_nan=False) + "\n" for task in adapted)
        evidence["adapted_task_fingerprint"] = task_fingerprint(args.adapt_errors, adapted)
    write_json(args.out, evidence)
    print(f"{len(tasks)} tasks, {len(cases)} checks, {len(error_mismatches)} mismatched error codes "
          f"and {len(answer_mismatches)} mismatched reference outputs ({evidence['seconds']} s).", flush=True)
    return bool(answer_mismatches or (error_mismatches and "adapted_task_fingerprint" not in evidence))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--engine", choices=("excel", "libreoffice"), default="libreoffice")
    parser.add_argument("--soffice", default="soffice")
    parser.add_argument("--adapt-errors", type=Path, help="Save a copy whose initial error hints match the engine.")
    args = parser.parse_args()
    if args.adapt_errors and (args.adapt_errors.resolve().parent != args.tasks.resolve().parent
                              or args.adapt_errors.resolve() == args.tasks.resolve()):
        parser.error("The adapted benchmark must be a separate file alongside the original.")
    return int(audit(args))


if __name__ == "__main__":
    raise SystemExit(main())
