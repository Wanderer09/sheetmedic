"""SheetMedic's session-based workbook repair interface."""

import argparse
from contextlib import contextmanager
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from flask import Flask, Response, flash, redirect, render_template, request, send_file, session, url_for
from openpyxl import Workbook, load_workbook
from openpyxl.utils.cell import column_index_from_string, coordinate_from_string, get_column_letter, range_boundaries
from werkzeug.utils import secure_filename

from repair import DEFAULT_MODEL, ChatAPI, ModelError, Request, project_key
from application_repair import ApplicationRepairSession
from chain_repair import ChainRepairSession
from uploads import MAX_COLUMNS, MAX_ROWS, MAX_UPLOAD, UploadError, validate_workbook
from workbooks import PROJECT_ROOT, calculation_engine, temporary_workdir


DEMOS = {
    "freight": {
        "label": "Freight quote", "hint": "Trace a freight charge that looks too low",
        "sheet": "Dashboard", "cell": "", "mode": "chain", "file": "freight-quote.xlsx",
        "question": ("The dashboard says this shipment costs $15, which seems low. "
                     "Can you check it against our pricing notes and fix whatever is making the total wrong?"),
    },
    "salary": {
        "label": "Payroll summary", "sheet": "Payroll", "cell": "E2",
        "hint": "Fix a broken salary reference",
        "rows": [
            ["Employee ID", "Name", "Salary", None, "Employee 101 total"],
            [101, "John", 50000, None, "=SUMIF(A2:A3,101,Salary)"],
            [102, "Jane", 60000],
        ],
        "question": "Fix the salary total in E2 for employee 101.",
    },
    "returns": {
        "label": "Return rate", "sheet": "Operations", "cell": "D2",
        "hint": "Handle zero shipments",
        "rows": [["Project", "Returns", "Units shipped", "Return rate"], ["North", 3, 0, "=B2/C2"]],
        "question": "Fix the return rate. Divide returns by units shipped and show 'No units' when the divisor is zero.",
    },
}
CELL_ADDRESS = re.compile(r"[A-Z]{1,3}[1-9]\d{0,4}")


def sheet_preview(entry, sheet, address):
    address = address.strip().upper()
    _, _, last_column, last_row = range_boundaries(sheet["range"])
    selected = None
    if CELL_ADDRESS.fullmatch(address):
        letter, row = coordinate_from_string(address)
        column = column_index_from_string(letter)
        if 1 <= row <= last_row and 1 <= column <= last_column:
            selected = (row, column)
    row, column = selected or (1, 1)
    top = min(max(1, row - 2), max(1, last_row - 5))
    left = min(max(1, column - 2), max(1, last_column - 5))
    bottom, right = min(last_row, top + 5), min(last_column, left + 5)
    columns = [get_column_letter(i) for i in range(left, right + 1)]
    book = load_workbook(BytesIO(entry["workbook"]), read_only=True, keep_links=False)
    rows = []
    target = None
    try:
        cells = book[sheet["name"]].iter_rows(min_row=top, max_row=bottom, min_col=left, max_col=right)
        for row_number, row_cells in enumerate(cells, start=top):
            values = []
            for letter, cell in zip(columns, row_cells):
                cell_address = f"{letter}{row_number}"
                value = "" if cell.value is None else str(cell.value)
                item = {"address": cell_address, "value": value, "formula": cell.data_type == "f"}
                if selected and cell_address == address:
                    target = item
                values.append(item)
            rows.append({"number": row_number, "cells": values})
    finally:
        book.close()
    return {"name": sheet["name"], "range": f"{columns[0]}{top}:{columns[-1]}{bottom}",
            "columns": columns, "rows": rows, "target": target}


def demo_bytes(spec):
    if "file" in spec:
        return (PROJECT_ROOT / "samples" / spec["file"]).read_bytes()
    book = Workbook()
    sheet = book.active
    sheet.title = spec["sheet"]
    for row in spec["rows"]:
        sheet.append(row)
    data = BytesIO()
    book.save(data)
    book.close()
    return data.getvalue()


class WorkspaceStore:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace (
                sid TEXT PRIMARY KEY, filename TEXT NOT NULL, workbook BLOB NOT NULL,
                details TEXT NOT NULL, turns TEXT NOT NULL, revision INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS live_runs (
                hour INTEGER PRIMARY KEY, used INTEGER NOT NULL
            )""")

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def read(self, sid):
        with self.connection() as db:
            row = db.execute("SELECT * FROM workspace WHERE sid=?", (sid,)).fetchone()
        if row is None:
            return None
        return dict(row) | {"details": json.loads(row["details"]), "turns": json.loads(row["turns"])}

    def replace(self, sid, name, workbook, details):
        with self.connection() as db:
            db.execute("""INSERT INTO workspace VALUES (?, ?, ?, ?, '[]', 1)
                ON CONFLICT(sid) DO UPDATE SET filename=excluded.filename, workbook=excluded.workbook,
                details=excluded.details, turns='[]', revision=workspace.revision+1""",
                (sid, name, workbook, json.dumps(details)))

    def advance(self, entry, workbook, details, turns):
        with self.connection() as db:
            cursor = db.execute("""UPDATE workspace SET workbook=?, details=?, turns=?, revision=revision+1
                WHERE sid=? AND revision=?""",
                (workbook, json.dumps(details), json.dumps(turns, default=str), entry["sid"], entry["revision"]))
            return cursor.rowcount == 1

    def clear(self, sid):
        with self.connection() as db:
            db.execute("DELETE FROM workspace WHERE sid=?", (sid,))

    def claim_run(self, limit):
        hour = int(time.time() // 3600)
        with self.connection() as db:
            db.execute("DELETE FROM live_runs WHERE hour < ?", (hour,))
            cursor = db.execute("""INSERT INTO live_runs VALUES (?, 1)
                ON CONFLICT(hour) DO UPDATE SET used=live_runs.used+1 WHERE live_runs.used < ?""",
                (hour, limit))
            return cursor.rowcount == 1


def safe_error(error):
    if isinstance(error, (UploadError, ModelError, ValueError)):
        return str(error)
    return "This workbook could not be recalculated. Check that the formula engine is available."


def repair_chain(data, question, history, *, engine_name, soffice, make_api):
    validate_workbook(data)
    with temporary_workdir("calculation") as folder:
        scratch = Path(folder)
        source, result_file = scratch / "input.xlsx", scratch / "output.xlsx"
        source.write_bytes(data)
        with calculation_engine(engine_name, soffice) as engine, make_api() as api:
            repair = ChainRepairSession(source, engine, scratch, question, history)
            try:
                decision, trial, edits, trace = repair.resolve(api, result_file)
            finally:
                repair.book.close()
        if decision.status == "error":
            raise ModelError(decision.reason)
        if decision.status == "invalid":
            raise UploadError("SheetMedic could not verify a complete repair. Add context and try again.")
        target_sheet, target_cell = repair.target or ("", "")
        before = repair.original_chain.get(repair.target, {})
        return result_file.read_bytes(), {
            "question": question, "mode": "chain", "sheet": target_sheet, "cell": target_cell,
            "status": decision.status, "formula": trial.formulas.get(repair.target) if trial else None,
            "reason": decision.reason, "original_value": before.get("error") or before.get("value"),
            "value": trial.results[repair.target].value if trial else None,
            "verified": trial is not None, "edits": edits,
            "steps": [{"name": event["name"], "result": event.get("result")}
                      for event in trace if event["kind"] == "tool"],
        }


def repair_workbook(data, sheet, cell, question, related, history, allow_write, *, engine_name, soffice, make_api):
    validate_workbook(data, read_sheets=[sheet, *related])
    col, row = coordinate_from_string(cell)
    if column_index_from_string(col) > MAX_COLUMNS or row > MAX_ROWS:
        raise UploadError("Choose a formula cell within the uploaded sheet.")
    with temporary_workdir("calculation") as folder:
        scratch = Path(folder)
        source, result_file = scratch / "input.xlsx", scratch / "output.xlsx"
        source.write_bytes(data)
        book = load_workbook(source)
        try:
            target = book[sheet][cell]
            if target.data_type != "f":
                raise UploadError("The target cell must contain an existing formula.")
            original_formula = target.value if isinstance(target.value, str) else getattr(target.value, "text", None)
        finally:
            book.close()
        with calculation_engine(engine_name, soffice) as engine:
            before, = engine.calculate(source, [(sheet, cell)])
            repair = ApplicationRepairSession(
                Request(question, source, sheet, cell, before.error or "No formula error in the current sheet."),
                engine, scratch, read_sheets=related, follow_ups=history, allow_write=allow_write,
            )
            try:
                with make_api() as api:
                    decision, result, trace = repair.resolve(api, result_file)
            finally:
                repair.book.close()
        if decision.status == "error":
            raise ModelError(decision.reason)
        if decision.status == "invalid":
            raise UploadError("The model returned an unsupported repair. Rephrase the request or try diagnosis.")
        steps = [
            {"name": item["name"], "turn": item["turn"], "result": item.get("result")}
            for item in trace if item["kind"] == "tool"
        ]
        return result_file.read_bytes(), {
            "question": question, "sheet": sheet, "cell": cell, "status": decision.status,
            "original_formula": original_formula, "original_value": before.error or before.value,
            "formula": decision.formula, "reason": decision.reason, "value": result["value"] if result else None,
            "verified": decision.status == "repair" and result is not None and not result["error"],
            "steps": steps, "related": list(related),
        }


def create_app(settings=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.getenv("SHEETMEDIC_SESSION_SECRET") or secrets.token_hex(32),
        MAX_CONTENT_LENGTH=MAX_UPLOAD + 64 * 1024,
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SHEETMEDIC_SECURE_COOKIE") == "1",
        STATE_PATH=os.getenv("SHEETMEDIC_STATE_PATH", str(PROJECT_ROOT / ".scratch/app/state.sqlite3")),
        ACCESS_CODE=os.getenv("SHEETMEDIC_ACCESS_CODE"),
        RUNS_PER_HOUR=int(os.getenv("SHEETMEDIC_RUNS_PER_HOUR", "0")),
        ENGINE=os.getenv("SHEETMEDIC_ENGINE", "excel" if os.name == "nt" else "libreoffice"),
        SOFFICE=os.getenv("SHEETMEDIC_SOFFICE", "soffice"),
        MODEL=os.getenv("SHEETMEDIC_MODEL", DEFAULT_MODEL),
        MODEL_BASE=os.getenv("SHEETMEDIC_BASE_URL", "https://api.openai.com/v1"),
    )
    app.config.update(settings or {})
    store = WorkspaceStore(Path(app.config["STATE_PATH"]))

    @app.before_request
    def require_access():
        code = app.config["ACCESS_CODE"]
        auth = request.authorization
        if code and request.endpoint != "health" and (auth is None or not hmac.compare_digest(
            code.encode("utf-8"), (auth.password or "").encode("utf-8")
        )):
            return Response("Enter the course demo access code.", 401,
                            {"WWW-Authenticate": 'Basic realm="SheetMedic"'})
        if request.method == "POST":
            token = session.get("csrf")
            if not token or not hmac.compare_digest(token, request.form.get("csrf", "")):
                return ("This form expired. Reload the page and try again.", 400)

    def state():
        if "sid" not in session:
            session["sid"] = secrets.token_hex(24)
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(24)
        return store.read(session["sid"])

    @app.get("/")
    def index():
        entry = state()
        preview = None
        if entry:
            details = entry["details"]
            sheet = next((sheet for sheet in details["sheets"] if sheet["name"] == details["sheet"]),
                         details["sheets"][0])
            preview = sheet_preview(entry, sheet, details["cell"])
        return render_template("index.html", demos=DEMOS, entry=entry, preview=preview)

    @app.get("/preview")
    def preview():
        entry = state()
        if entry is None:
            return ("Load a workbook first.", 404)
        sheets = entry["details"]["sheets"]
        index = request.args.get("sheet", 0, type=int)
        if not 0 <= index < len(sheets):
            return ("Worksheet not found.", 404)
        preview = sheet_preview(entry, sheets[index], request.args.get("cell", ""))
        return render_template("_sheet_preview.html", preview=preview), 200, {"Cache-Control": "no-store"}

    @app.post("/demo/<demo>")
    def select_demo(demo):
        spec = DEMOS.get(demo)
        if spec is None:
            return ("Unknown demo", 404)
        state()
        data = demo_bytes(spec)
        details = {"sheets": validate_workbook(data), "sheet": spec["sheet"],
                   "cell": spec["cell"], "question": spec["question"], "related": [],
                   "mode": spec.get("mode", "repair")}
        store.replace(session["sid"], f"{spec['label']}.xlsx", data, details)
        return redirect(url_for("index"))

    @app.post("/upload")
    def upload():
        state()
        item = request.files.get("workbook")
        if item is None or not item.filename or not item.filename.lower().endswith(".xlsx"):
            flash("Choose a small .xlsx workbook.")
            return redirect(url_for("index"))
        data = item.read(MAX_UPLOAD + 1)
        try:
            sheets = validate_workbook(data)
        except UploadError as exc:
            flash(str(exc))
        else:
            details = {"sheets": sheets, "sheet": sheets[0]["name"], "cell": "",
                       "question": "", "related": [], "mode": "chain"}
            store.replace(session["sid"], secure_filename(item.filename) or "workbook.xlsx", data, details)
        return redirect(url_for("index"))

    @app.post("/ask")
    def ask():
        entry = state()
        if entry is None:
            flash("Load a workbook before running a repair.")
            return redirect(url_for("index"))
        sheet = request.form.get("sheet", "")
        cell = request.form.get("cell", "").strip().upper()
        question = request.form.get("question", "").strip()
        related = sorted(set(request.form.getlist("related")) - {sheet})
        mode = request.form.get("mode", "repair")
        chain = mode == "chain"
        if not 1 <= len(question) <= 2000 or (not chain and not CELL_ADDRESS.fullmatch(cell)):
            flash("Enter a request under 2,000 characters." if chain
                  else "Enter the formula cell and a request under 2,000 characters.")
            return redirect(url_for("index"))
        previous = [
            {key: turn[key] for key in ("question", "formula", "reason", "value", "status")}
            for turn in entry["turns"] if (turn.get("mode") == "chain" if chain else
                turn.get("mode") != "chain" and turn["sheet"] == sheet and turn["cell"] == cell
                and set(turn["related"]) <= set(related))
        ][-4:]

        def make_api():
            return ChatAPI(app.config["MODEL_BASE"], app.config["MODEL"], project_key(), 0.2,
                           4200 if chain else 1400)

        try:
            limit = app.config["RUNS_PER_HOUR"]
            if limit > 0 and not store.claim_run(limit):
                flash("The live demo has reached this hour's limit. Try again next hour.")
                return redirect(url_for("index"))
            options = {"engine_name": app.config["ENGINE"], "soffice": app.config["SOFFICE"], "make_api": make_api}
            if chain:
                data, turn = repair_chain(entry["workbook"], question, previous, **options)
                sheet, cell = turn["sheet"] or entry["details"]["sheet"], turn["cell"]
            else:
                data, turn = repair_workbook(entry["workbook"], sheet, cell, question, related,
                                             previous, mode != "diagnose", **options)
        except Exception as exc:
            app.logger.warning("Repair request stopped: %s", type(exc).__name__)
            flash(safe_error(exc))
        else:
            details = entry["details"] | {
                "sheet": sheet, "cell": cell, "question": "", "related": related, "mode": mode,
            }
            if not store.advance(entry, data, details, (entry["turns"] + [turn])[-12:]):
                flash("The workbook changed in another request. Review the current session before retrying.")
            else:
                return redirect(url_for("index", _anchor="results"))
        return redirect(url_for("index"))

    @app.get("/download")
    def download():
        entry = state()
        if entry is None:
            return ("No workbook in this session", 404)
        name = secure_filename(entry["filename"]) or "workbook.xlsx"
        return send_file(BytesIO(entry["workbook"]), as_attachment=True,
                         download_name=f"{Path(name).stem}_sheetmedic.xlsx", max_age=0)

    @app.post("/clear")
    def clear():
        state()
        store.clear(session["sid"])
        session.clear()
        return redirect(url_for("index"))

    @app.get("/health")
    def health():
        return {"status": "ready"}

    @app.errorhandler(413)
    def too_large(_):
        flash("Use a workbook under 4 MB.")
        return redirect(url_for("index"))

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    create_app().run(host="127.0.0.1", port=args.port, threaded=True)
