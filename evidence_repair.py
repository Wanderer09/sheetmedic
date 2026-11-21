"""Resolve material ambiguity and test repairs against original contributions."""

import math

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError

from intent_repair import INTENT_POLICY, INTENT_PROMPT, INTENT_TOOLS, IntentBaselineSession, IntentPlannedSession, IntentReActSession
from plan_repair import PLAN_PROMPT, REVISE_PLAN, PlannedRepairSession
from repair import BASELINE_PROMPT, Decision, function, run_repair
from repair_first import REPAIR_POLICY
from verified_repair import PROBE
from workbooks import same_value, xlsx_formula


CURRENT_OUTPUT_POLICY = """
Base a clarification on the actual requested result and scope. If the visible case
has a supported result and the uncertainty arises only in a different case, finish
the current repair, document the assumed boundary, and preserve the written rules.
For a fill-down request, a conflict in another populated row can be material. Ask
when truly absent inputs are necessary or two supported interpretations change the
requested calculation and cannot be resolved. If a generic error report supplies a
coherent calculation, treat its references as intentional unless a stated rule or
a comparable example gives strong reason to change them.
When a formula already works with complete inputs, first preserve its successful
operands, date handling, and terms. Check the existing date expression before
adding conversions or changing window boundaries. For independent addends, use
local error handling to preserve valid contributions, unless the requested rule
calls for suppressing the entire output.
"""

CHECK_POLICY = """
Use the supplied evidence and test a single candidate when the request is clear.
For a disputed operator, reference, or fallback, compare at most two defensible
formulas on one diagnostic input with an expected output derived from the request
and cells. Only use this when the results can distinguish the two interpretations.
The test_formula tool can return observed original addends and a trial formula that
guards only failing terms. If your candidate discards part of the observed subtotal,
test the proposed local guard with that subtotal as the prediction. Choose the
guard when the user's request is to preserve the calculation and tolerate missing
inputs. Keep a different repair when the request supports changing the calculation.
Use only supported worksheet operations. Keep test explanations short and finish
with the tested formula as soon as its required checks pass.
"""

COMPARE = function("compare_formulas",
    "Run two defensible formulas on the same edited inputs against a prediction from the task rules.",
    {**PROBE["function"]["parameters"]["properties"],
        "alternative": {"type": "string", "description": "Second candidate Excel formula."},
        "distinguishing_rule": {"type": "string", "description":
            "State which business rule these inputs test and how it determines the expected output."}})
EVIDENCE_TOOLS = [*INTENT_TOOLS, COMPARE]


def additive_terms(formula):
    """Extract signed addends without crossing function or multiplicative boundaries."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return []
    try:
        tokens = Tokenizer(formula).items
    except TokenizerError:
        return []

    def split(items, sign=1):
        while items and items[0].type == "WHITE-SPACE":
            items = items[1:]
        while items and items[-1].type == "WHITE-SPACE":
            items = items[:-1]
        depth = 0
        separators = []
        closed_outer = False
        for index, token in enumerate(items):
            if token.subtype == "OPEN" and token.type in ("FUNC", "PAREN", "ARRAY"):
                depth += 1
            elif token.subtype == "CLOSE" and token.type in ("FUNC", "PAREN", "ARRAY"):
                depth -= 1
                if depth == 0 and index < len(items) - 1:
                    closed_outer = True
            elif depth == 0 and token.type == "OPERATOR-INFIX":
                if token.value in ("+", "-"):
                    separators.append(index)
                elif token.value not in ("*", "/", "^"):
                    return [(sign, "".join(t.value for t in items))]
        if items and items[0].type == "PAREN" and items[0].subtype == "OPEN" and not closed_outer:
            return split(items[1:-1], sign)
        if not separators:
            return [(sign, "".join(t.value for t in items))]
        terms = []
        start = 0
        next_sign = sign
        for index in [*separators, len(items)]:
            terms.extend(split(items[start:index], next_sign))
            if index != len(items):
                next_sign = sign if items[index].value == "+" else -sign
            start = index + 1
        return terms

    terms = split(tokens)
    if len(terms) < 2 or len(terms) > 4 or not all(term for _, term in terms):
        return []
    return terms


class EvidenceToolsMixin:
    def original_contributions(self):
        if hasattr(self, "contributions"):
            return self.contributions
        self.contributions = None
        terms = additive_terms(self.target.value)
        if not terms or self.request.runtime_error not in {"#DIV/0!", "#VALUE!", "#N/A", "#REF!", "#NAME?"}:
            return None

        values = []
        for index, (sign, expression) in enumerate(terms):
            # A text cell can recalculate on its own, yet fail as an addend.
            # Test the result in arithmetic context without changing the operands.
            formula = f"=({expression})+0"
            try:
                self.check_candidate(formula)
                path = self.scratch / f"original-addend-{index}.xlsx"
                self.save_formula(xlsx_formula(formula), path)
                value, = self.engine.calculate(path, [(self.request.sheet, self.request.cell)])
            except (ValueError, RuntimeError, OSError):
                return None
            values.append({"expression": expression, "sign": sign, **value.as_dict()})
        valid = [v["sign"] * v["value"] for v in values if not v["error"]
            and type(v["value"]) in (int, float) and math.isfinite(v["value"])]
        if any(v["error"] for v in values) and any(v != 0 for v in valid):
            fragments = []
            for index, item in enumerate(values):
                expression = item["expression"]
                term = f"IFERROR(({expression})+0,0)" if item["error"] else f"({expression})"
                sign = "-" if item["sign"] < 0 else "+" if index else ""
                fragments.append(sign + term)
            guard = "=" + "".join(fragments)
            self.contributions = {"original_addends": values, "observed_valid_subtotal": math.fsum(valid),
                "local_guard_candidate": guard}
        return self.contributions

    def tool(self, name, args):
        if name == "compare_formulas":
            if getattr(self, "comparison_count", 0) >= 2:
                raise ValueError("The two comparison probes have been used; finish with the available evidence")
            first, second = args["formula"], args["alternative"]
            if first == second or args["expected"] is None or not args["distinguishing_rule"].strip():
                raise ValueError("Provide two distinct formulas and an expected value supported by a rule")
            self.check_candidate(first)
            self.check_candidate(second)
            self.comparison_count = getattr(self, "comparison_count", 0) + 1
            options = {"edits": args["edits"], "expected": args["expected"]}
            return {
                "candidate": super().tool("probe_formula", {"formula": first, **options}),
                "alternative": super().tool("probe_formula", {"formula": second, **options}),
            }
        result = super().tool(name, args)
        if name == "test_formula" and not result["error"]:
            contributions = self.original_contributions()
            if contributions and not same_value(result["value"], contributions["observed_valid_subtotal"]):
                return {**result, **contributions,
                    "check": "This differs from the subtotal of evaluable addends. Test the local guard before deciding whether to change the calculation."}
        return result

    def validate_decision(self, decision):
        super().validate_decision(decision)
        evidence = getattr(self, "contributions", None)
        if decision.status == "repair" and evidence:
            value = self.trials[decision.formula].value
            guard = evidence["local_guard_candidate"]
            if not same_value(value, evidence["observed_valid_subtotal"]) and guard not in self.predictions:
                raise ValueError("The trial differs from valid original contributions. "
                    "Test the local_guard_candidate returned by test_formula before finalizing.")


class EvidenceReActSession(EvidenceToolsMixin, IntentReActSession):
    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120):
        trace = []
        decision = run_repair(self, "agent", api, max_turns, max_seconds, trace,
            system_prompt=INTENT_PROMPT + CURRENT_OUTPUT_POLICY + CHECK_POLICY, tools=EVIDENCE_TOOLS)
        return self.finalize(decision, target_path, trace)


class EvidencePlannedSession(EvidenceToolsMixin, IntentPlannedSession):
    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120):
        return PlannedRepairSession.resolve(self, api, target_path, max_turns=max_turns, max_seconds=max_seconds,
            system_prompt=INTENT_PROMPT + CURRENT_OUTPUT_POLICY + CHECK_POLICY +
                "\nFollow the plan and revise it when evidence changes.",
            tools=[*EVIDENCE_TOOLS, REVISE_PLAN],
            plan_prompt=PLAN_PROMPT + INTENT_POLICY + CURRENT_OUTPUT_POLICY +
                "\nIn hypothesis state the requested output and any practical assumption. In invariant state the valid references or contributions to preserve.")


class EvidenceBaselineSession(IntentBaselineSession):
    def resolve(self, api, target_path, *, max_turns=10, max_seconds=120):
        trace = []
        decision = run_repair(self, "baseline", api, 1, max_seconds, trace,
            system_prompt=BASELINE_PROMPT + REPAIR_POLICY + INTENT_POLICY + CURRENT_OUTPUT_POLICY, tools=[])
        visible = None
        if decision.status in ("repair", "needs_info"):
            try:
                visible = self.materialize(decision, target_path)
                trace.append({"kind": "apply", "result": visible})
            except Exception as exc:
                decision = Decision("invalid", reason=f"Workbook engine rejected the repair: {exc}")
                trace.append({"kind": "apply", "error": decision.reason})
        return decision, visible, trace
