"""Ground a repair's calculation goal in nearby workbook evidence."""

import json
from itertools import islice

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils.cell import range_boundaries

from plan_repair import PLAN_PROMPT, REVISE_PLAN, PlannedRepairSession
from repair import BASELINE_PROMPT, Decision, RepairSession, function, run_repair
from repair_first import REPAIR_POLICY, REPAIR_PROMPT, REPAIR_TOOLS, TEST, RepairFirstPlannedSession, RepairFirstSession


INTENT_POLICY = """
Decide what the target should return before repairing the expression. Use, in order,
the requested output and rules, comparable examples and labels in the workbook, and
the existing formula. Nearby cells are evidence only if they calculate or illustrate
the same measure. A diagnostic expression may locate an error without producing the
requested result. Preserve the original computation when it represents the requested
measure. If its operator, references or output type contradict the request and data,
repair the computation itself before adding an error guard.

For an unspecified fallback, consult comparable rows with the same input condition.
Use their label/value convention if consistent, then use the default repair policy.
Distinguish a valid zero from missing data and a number from formatted text.
Ask a specific question if a required input is missing or the remaining plausible
interpretations materially differ and the available evidence cannot resolve them.
Ground all conclusions in the user request and visible workbook only.
"""


def summarize_neighbor_evidence(book, target_sheet, target, allowed_sheets):
    """Capture raw values and formats in small windows around the target and operands."""
    windows = [(target_sheet, target.row, target.column, "target")]
    try:
        tokens = list(islice(Tokenizer(target.value).items, 256))
    except (TypeError, AttributeError, TokenizerError):
        tokens = []
    scope = {name.casefold(): name for name in allowed_sheets}
    seen = {(target_sheet, target.row, target.column)}
    for token in tokens:
        if token.subtype != "RANGE":
            continue
        qualifier, sep, address = token.value.rpartition("!")
        name = scope.get(qualifier.strip("'").replace("''", "'").casefold()) if sep else target_sheet
        if name is None:
            continue
        try:
            left, top, _, _ = range_boundaries(address)
        except ValueError:
            continue
        if not left or left > 16384 or (top or target.row) > 1048576:
            continue
        anchor = (name, top or target.row, left)
        if anchor not in seen:
            seen.add(anchor)
            windows.append((*anchor, "original formula input"))
        if len(windows) >= 6:
            break

    evidence = []
    seen_cells = set()
    for name, row, col, role in windows:
        sheet = book[name]
        rows = {1, *range(max(1, row - 2), min(sheet.max_row, row + 2) + 1)}
        cols = range(max(1, col - 2), min(sheet.max_column, col + 2) + 1)
        coordinates = sorted(((r, c) for r in rows for c in cols),
            key=lambda point: (point[0] != 1, abs(point[0] - row), abs(point[1] - col), point))
        for r, c in coordinates:
            key = (name, r, c)
            if key in seen_cells or key == (target_sheet, target.row, target.column):
                continue
            seen_cells.add(key)
            cell = sheet.cell(r, c)
            if cell.value is not None or (role == "original formula input" and (r, c) == (row, col)):
                value = cell.value
                if cell.data_type == "f" and not isinstance(value, str):
                    value = getattr(value, "text", None)
                if isinstance(value, str) and len(value) > 240:
                    value = value[:240] + "…"
                item = {"sheet": name, "cell": cell.coordinate, "near": role,
                    "value": value, "type": cell.data_type}
                if cell.number_format != "General":
                    item["number_format"] = cell.number_format
                evidence.append(item)
            if len(evidence) >= 42:
                return evidence
    return evidence


class NeighborPromptMixin:
    def prompt(self, baseline):
        data = json.loads(super().prompt(baseline))
        if not hasattr(self, "neighbor_evidence"):
            self.neighbor_evidence = summarize_neighbor_evidence(
                self.book, self.request.sheet, self.target, self.read_sheets)
        data["neighbor_evidence"] = self.neighbor_evidence
        return json.dumps(data, ensure_ascii=False, default=str)


INTENT_TEST = function("test_formula",
    "Check a candidate and record the intended output, calculation, and applicable fallback.",
    {**TEST["function"]["parameters"]["properties"],
        "calculation_goal": {"type": "string", "description":
            "State the expected output and the underlying calculation. Include the fallback when relevant."},
        "evidence": {"type": "string", "description":
            "Give the request detail and/or cells that justify the calculation goal and expected result."},
    })
INTENT_TOOLS = [INTENT_TEST if tool is TEST else tool for tool in REPAIR_TOOLS]
INTENT_PROMPT = REPAIR_PROMPT + INTENT_POLICY + """
Supply the calculation_goal and evidence fields when calling test_formula.
Use neighbor_evidence first. Read another range if the supplied cells cannot establish the goal.
"""


class IntentToolsMixin(NeighborPromptMixin):
    def tool(self, name, args):
        if name == "test_formula":
            for field in ("calculation_goal", "evidence"):
                if not isinstance(args.get(field), str) or not args[field].strip():
                    raise ValueError(f"Provide {field} before running the candidate")
            result = super().tool(name, args)
            self.predictions[args["formula"]].update(
                calculation_goal=args["calculation_goal"], evidence=args["evidence"])
            return result
        return super().tool(name, args)


class IntentReActSession(IntentToolsMixin, RepairFirstSession):
    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120):
        trace = []
        decision = run_repair(self, "agent", api, max_turns, max_seconds, trace,
            system_prompt=INTENT_PROMPT, tools=INTENT_TOOLS)
        return self.finalize(decision, target_path, trace)


class IntentPlannedSession(IntentToolsMixin, RepairFirstPlannedSession):
    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120):
        return PlannedRepairSession.resolve(self, api, target_path, max_turns=max_turns, max_seconds=max_seconds,
            system_prompt=INTENT_PROMPT + "\nFollow the plan and revise it when evidence changes.",
            tools=[*INTENT_TOOLS, REVISE_PLAN],
            plan_prompt=PLAN_PROMPT + INTENT_POLICY +
                "\nDescribe the requested output and nearby evidence in hypothesis, and what to preserve in invariant.")


class IntentBaselineSession(NeighborPromptMixin, RepairSession):
    """Use the same intent policy and evidence, with one request and no tools."""

    def __init__(self, request, engine, scratch, *, read_sheets=()):
        super().__init__(request, engine, scratch)
        self.read_sheets = {request.sheet, *read_sheets}

    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120):
        trace = []
        decision = run_repair(self, "baseline", api, 1, max_seconds, trace,
            system_prompt=BASELINE_PROMPT + REPAIR_POLICY + INTENT_POLICY,
            tools=[])
        visible = None
        if decision.status in ("repair", "needs_info"):
            try:
                visible = self.materialize(decision, target_path)
                trace.append({"kind": "apply", "result": visible})
            except Exception as exc:
                decision = Decision("invalid", reason=f"Workbook engine rejected the repair: {exc}")
                trace.append({"kind": "apply", "error": decision.reason})
        return decision, visible, trace
