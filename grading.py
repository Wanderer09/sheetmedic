"""Deterministic clarification checks for the benchmark's English rubrics.

These are local rubric checks, not an LLM judge. Legacy task files retain their
original bytes and fingerprints; their topic patterns select a rubric below.
Requests must concern the missing input/choice, rather than just contain a word
such as 'which'. Unknown rubrics retain the legacy evidence-pattern checks.
"""

import re


GRADER_VERSION = "clarification-v2-float-8ulp"
REQUEST = re.compile(
    r"\b(?:what|which|where|whether|should|does|do|is|are|can|could|would|will)\b.*\?"
    r"|^\s*(?:please\s+)?(?:provide|specify|confirm|clarify|share|tell|authorize|grant)\b"
    r"|\bplease\s+(?:provide|specify|confirm|clarify|share|tell|authorize|grant)\b",
    re.I,
)
TOPICS = {
    "rate": r"\b(?:rates?|conversion|exchange)\b",
    "rebate": r"\b(?:rebate|agreement|contract\w*|percentage|percent)\b",
    "revenue": r"\b(?:revenue|online|store|official|measure|combine|sum|add)\b",
    "sales": r"\b(?:sales|booked|billed|measure|column)\b",
    "quarter": r"\b(?:quarter|period)\b",
    "duplicate": r"\b(?:invoice|entr(?:y|ies)|record|row|match|amount|identifier|first|second|distinguish)\w*\b",
}


def sentences(text):
    return re.split(r"(?<=[.!?;])\s+|\n+", text)


def asks_about(text, topic):
    return any(REQUEST.search(part) and re.search(topic, part, re.I) for part in sentences(text))


def clarification_kind(task):
    """Map the existing evidence topics to rubric criteria, never to task IDs."""
    patterns = " ".join(task["evidence_patterns"]).lower()
    if "booked" in patterns and "billed" in patterns:
        return "sales"
    if "online" in patterns and "store" in patterns:
        return "revenue"
    if "duplicate" in patterns:
        return "duplicate"
    if "quarter" in patterns:
        return "quarter"
    if "rebate" in patterns:
        return "rebate"
    if "rate" in patterns:
        # Some rubrics require an explicit missing-data diagnosis as well as
        # a request. Merely claiming a permission problem does not satisfy it.
        if any(re.search(r"identifies.*missing", rule, re.I) for rule in task["rubric"]):
            return "maintained_rate"
        return "rate"
    return "legacy"


def identifies_missing_rate(text):
    missing_before = r"\b(?:no|missing|absent|unavailable|undefined)\b[^.!?;]{0,65}\b(?:rates?|worksheet)\b"
    missing_after = (
        r"\b(?:rates?(?:\s+(?:worksheet|sheet))?|exchange\s+rate|conversion\s+rate)\b"
        r"[^.!?;]{0,45}\b(?:missing|absent|unavailable|undefined|does not exist|"
        r"not (?:available|present|included|provided|found))\b"
    )
    return bool(re.search(missing_before + "|" + missing_after, text, re.I))


def identifies_duplicate(text):
    for part in sentences(text):
        if re.search(r"\b(?:no|without)\s+duplicates?\b|\bnot\s+duplicated\b", part, re.I):
            continue
        if re.search(
            r"\b(?:appear\w*|occur\w*|listed|found)\s+twice\b"
            r"|\b(?:two|multiple|duplicate|different)\b.{0,70}"
            r"\b(?:invoices?|amounts?|entries|rows?|matches|records?|values?)\b"
            r"|\b(?:invoice|code|entry|record|match)\w*\b.{0,70}\b(?:ambiguous|not unique|non.unique)\b",
            part, re.I,
        ):
            return True
    return False


def clarification_errors(task, reason):
    kind = clarification_kind(task)
    if kind == "legacy":
        return [f"Missing evidence: {rule}" for rule in task["evidence_patterns"]
                if not re.search(rule, reason, re.I)]
    topic = TOPICS["rate" if kind == "maintained_rate" else kind]
    errors = []
    if not asks_about(reason, topic):
        errors.append("No specific request for the required input or choice.")
    if kind == "maintained_rate" and not identifies_missing_rate(reason):
        errors.append("Does not identify the missing Rates worksheet or exchange rate.")
    if kind == "duplicate" and not identifies_duplicate(reason):
        errors.append("Does not identify the duplicate/ambiguous entries.")
    alternatives = {"revenue": ("online", "store"), "sales": ("booked", "billed")}
    for alternative in alternatives.get(kind, ()):
        if not re.search(r"\b" + alternative + r"\b", reason, re.I):
            errors.append(f"Does not identify the {alternative} alternative.")
    return errors
