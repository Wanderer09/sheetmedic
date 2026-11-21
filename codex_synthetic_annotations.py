"""Freeze task-level clarification policies derived from the public FoRepBench references."""

import json
import re

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError

from official_data import ROOT


ANN_PATH = ROOT / "evidence/official_codex_synthetic_annotations.jsonl"
PILOT_INDICES = (9, 29, 46, 88, 125, 244, 246, 281, 432, 567)
DIVISOR = r"zero|denominat|divisor|undefined|fallback|blank|display|missing|not numeric|what should"
LOOKUP = r"not found|missing|not (?:listed|present)|no match|#N/A|fallback|blank|display|what should"
OVERRIDES = {
    9: ("which name to look up", r"name|person|who|bob|A5", "Please look up Bob's score. Bob is in the table."),
    185: ("custom message is requested but the reference specifies an empty result", None, None),
    244: ("which employee to look up", r"mike|employee|name|who|lookup", "I meant John, the employee already listed. Please look up his salary."),
    281: ("which shared quantity to use", r"quantity|apple|orange|which.*cell", "Use the apple quantity as the shared quantity for the sum of the two prices."),
    432: ("which value in column B to add", r"column B|B1|B2|which.*(?:cell|value|addend)|text", "That text in column B is a label. Please add the first numeric entry below it and keep the other terms."),
    459: ("zero divisor substitute", DIVISOR, "If the divisor is zero, use 1 as its substitute for this calculation. Otherwise keep the original division."),
}


def outer_arguments(expression):
    """Return function name and argument texts for a whole-expression function call."""
    try:
        tokens = [t for t in Tokenizer(expression).items if t.type != "WHITE-SPACE"]
    except (TokenizerError, IndexError):
        return None, []
    if not tokens or tokens[0].type != "FUNC" or tokens[0].subtype != "OPEN":
        return None, []
    depth = 1
    arguments = [""]
    for index, token in enumerate(tokens[1:], start=1):
        if token.subtype == "OPEN":
            depth += 1
        if token.subtype == "CLOSE":
            depth -= 1
            if depth == 0:
                return (tokens[0].value[:-1].upper(), arguments) if index == len(tokens) - 1 else (None, [])
        if token.type == "SEP" and token.subtype == "ARG" and depth == 1:
            arguments.append("")
        else:
            arguments[-1] += token.value
    return None, []


def display_rule(literal):
    if literal == '""':
        return "leave the result cell blank"
    if literal == "0":
        return "display numeric zero"
    if re.fullmatch(r'"[^"\r\n]{1,100}"', literal):
        return f"display exactly {literal}"
    return None


def annotate(row):
    identity = {"id": row["id"], "source_row_sha256": row["source_row_sha256"]}

    def clarify(focus, pattern=None, reply=None):
        return {**identity, "type": "clarify", "focus": focus,
                **({"accept_question": pattern, "reply": reply} if reply else {})}

    index = row["source_index"]
    if index in OVERRIDES:
        return clarify(*OVERRIDES[index])
    question = row["question"]
    explicit_display = re.search(r'(?:return|display|show)\b[^.!?]{0,36}(?:\bblank\b|\bzero\b|["\']|\bnot found\b|\b0\b)', question, re.I)
    errors = row["published_errors"]
    reference = row["reference_expression"]
    name, args = outer_arguments(reference)
    if "#DIV/0!" in errors and not explicit_display:
        policy = None
        condition = "the calculation has a zero or blank divisor"
        if name == "IF" and len(args) == 3:
            test, when_true, when_false = args
            if re.search(r"(?<![<>])=0$", test):
                policy = display_rule(when_true)
            elif test.endswith("<>0"):
                policy = display_rule(when_false)
            elif test.upper().startswith("ISNUMBER("):
                condition = "the divisor is missing or nonnumeric"
                policy = display_rule(when_false)
        elif name == "IFERROR" and len(args) == 2:
            policy = display_rule(args[1])
        if policy:
            return clarify("undefined division display", DIVISOR,
                           f"If {condition}, {policy}. Otherwise keep the original calculation.")
        if re.search(r"/\s*\(?\s*IF\(\s*\$?[A-Z]+\$?\d+\s*=\s*0\s*,\s*1\s*,", reference, re.I):
            return clarify("zero divisor substitute", DIVISOR,
                           "When a divisor in the original calculation is zero, use 1 in its place. Keep the other terms.")
        return clarify("undefined division behavior is underspecified")
    if "#N/A" in errors and not explicit_display and name in {"IFERROR", "IFNA"} and len(args) == 2:
        policy = display_rule(args[1])
        if policy:
            return clarify("missing lookup display", LOOKUP,
                           f"If the requested entry is missing from the table, {policy}.")
    return {**identity, "type": "clear", "focus": "No supported clarification needed for the visible repair"}


def freeze(rows):
    text = "".join(json.dumps(annotate(row), ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows)
    if ANN_PATH.exists() and ANN_PATH.read_text(encoding="utf-8") != text:
        raise ValueError("Previously frozen Codex clarification annotations differ")
    if not ANN_PATH.exists():
        ANN_PATH.write_text(text, encoding="utf-8", newline="\n")
