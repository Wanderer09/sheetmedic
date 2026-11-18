"""Agents that test model-authored counterfactuals before submitting a formula."""

from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries

from plan_repair import PLAN_PROMPT, REVISE_PLAN, PlannedRepairSession
from repair import TOOLS, function, run_repair
from scoped_repair import SCOPE_PROMPT, ScopedRepairSession, ScopeError
from workbooks import same_value, set_literal, xlsx_formula


VERIFY_PROMPT = SCOPE_PROMPT + """
Use the engine and supported-functions list supplied in the request. Treat listed
worksheets as available; a nonexistent worksheet is missing, not a permission issue.
Apply spreadsheet blank/zero semantics when the user specifies a zero-handling rule;
ask about a blank only when the requested policy genuinely cannot determine its use.

For a repair, inspect relevant inputs and calculate the intended visible result from
the actual rows. Test the formula with try_formula and compare that returned value
with your own calculation. Then use probe_formula on at least one meaningful changed
input: choose an edge condition, calculate its expected result yourself, and provide
that expected value. A plausible visible result alone can hide a wrong reference,
ignored text number, incorrect lookup, or wrong branch. Probe tools know no reference
answer or private test. If your predicted value and execution disagree, inspect and
revise; do not change the expected value simply to endorse an unexplained result.
Only submit the exact formula that passed visible execution and a counterfactual.
You can call several tools together to use the budget efficiently. Preserve explicit
business rules, exact text identifiers, and independent row contributions. Avoid
assuming scalar functions become elementwise simply because used in SUMPRODUCT.
"""

PROBE = function("probe_formula", "Recalculate a candidate on model-chosen changed inputs, without changing the user's file.", {
    "formula": {"type": "string"},
    "edits": {"type": "array", "minItems": 1, "maxItems": 6, "items": {"type": "object", "properties": {
        "sheet": {"type": "string"}, "cell": {"type": "string"},
        "value": {"type": ["string", "number", "boolean", "null"]}},
        "required": ["sheet", "cell", "value"], "additionalProperties": False}},
    "expected": {"type": ["string", "number", "boolean", "null"],
                 "description": "Your independently predicted result; null means observation only."},
})

PROFILE = function("inspect_range", "Inspect raw types, formulas, number formats and string Unicode code points (max 120 cells).", {
    "sheet": {"type": "string"}, "range": {"type": "string"},
})

VERIFIED_TOOLS = [*TOOLS, PROBE, PROFILE]


class VerifiedRepairSession(ScopedRepairSession):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.probes = {}

    def tool(self, name, args):
        if name == "inspect_range":
            observed = super().tool("read_range", args)
            sheet = self.book[args["sheet"]]
            metadata = {}
            for row in observed["rows"]:
                for address in row:
                    cell = sheet[address]
                    metadata[address] = {"type": cell.data_type, "number_format": cell.number_format}
                    if isinstance(cell.value,str):
                        metadata[address]["unicode"] = [f"U+{ord(ch):04X}" for ch in cell.value]
            return {**observed, "metadata": metadata}
        if name != "probe_formula":
            return super().tool(name, args)
        formula = args["formula"]
        self.check_candidate(formula)
        edits = args["edits"]
        if not isinstance(edits,list) or not 1 <= len(edits) <= 6:
            raise ValueError("Provide one to six literal input edits.")
        book = load_workbook(self.request.workbook)
        try:
            changed = False
            for edit in edits:
                name, address, value = edit["sheet"], edit["cell"], edit["value"]
                if name not in self.read_sheets:
                    raise ScopeError("Probe edit is outside the read scope.")
                bounds = range_boundaries(address)
                if None in bounds or bounds[0:2] != bounds[2:4]:
                    raise ValueError("Edit one bounded cell at a time.")
                if name == self.request.sheet and book[name][address].coordinate == self.target.coordinate:
                    raise ScopeError("Probe edits must not replace the output cell.")
                if isinstance(value,str) and value.startswith("=") or not isinstance(value,(str,int,float,bool,type(None))):
                    raise ValueError("Probe inputs must be literal values, not formulas.")
                changed |= book[name][address].value != value
                set_literal(book[name],address,value)
            if not changed:
                raise ValueError("A counterfactual must actually change an input.")
            book[self.request.sheet][self.request.cell] = xlsx_formula(formula)
            path = self.scratch / "probe.xlsx"
            book.save(path)
        finally:
            book.close()
        result, = self.engine.calculate(path, [(self.request.sheet,self.request.cell)])
        expected = args.get("expected")
        matches = expected is not None and not result.error and same_value(result.value,expected)
        self.probes.setdefault(formula,[]).append({"edits":edits,"expected":expected,"matches":matches})
        return {**result.as_dict(), "expected_by_model":expected,"matches_model_expectation":matches}

    def validate_decision(self, decision):
        if decision.status != "repair":
            return
        self.check_candidate(decision.formula)
        trial = self.trials.get(decision.formula)
        if trial is None or trial.error:
            raise ValueError("Call try_formula on this exact final candidate and resolve its execution error first.")
        if not any(p["matches"] for p in self.probes.get(decision.formula,())):
            raise ValueError("Call probe_formula on a meaningful changed input with an independently predicted expected value.")

    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120, system_prompt=VERIFY_PROMPT):
        trace = []
        decision = run_repair(self,"agent",api,max_turns,max_seconds,trace,
                              system_prompt=system_prompt,tools=VERIFIED_TOOLS)
        return self.finalize(decision,target_path,trace)


class VerifiedPlannedSession(PlannedRepairSession, VerifiedRepairSession):
    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120, system_prompt=VERIFY_PROMPT):
        return super().resolve(api,target_path,max_turns=max_turns,max_seconds=max_seconds,
                               system_prompt=system_prompt + "\nFollow the initial plan; revise_plan after a failed trial.",
                               tools=[*VERIFIED_TOOLS,REVISE_PLAN],
                               plan_prompt=PLAN_PROMPT + "\nInclude a concrete boundary input and predicted result in test. "
                               "Only use information in the visible workbook; private checks are unavailable.")
