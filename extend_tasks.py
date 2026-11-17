"""Build the 100-task demo set and 205-task final set from the frozen Week 6 files."""

import argparse
import json
from pathlib import Path

from eval import load_tasks
from prepare_tasks import Case, calibrate, make_records
from workbooks import calculation_engine


PROJECTS = ("Oak", "Harbor", "Cedar", "Juniper", "Pine")


def repair(name, question, cells, broken, reference, error, edits):
    case = Case(question, cells, broken, reference, error,
                category="authored_extension", target="H2", edits=edits)
    return name, case


def clarify(name, question, cells, broken, error, criteria, patterns):
    case = Case(question, cells, broken, None, error, category="unanswerable",
                target="H2", rubric=criteria, evidence_patterns=patterns)
    return name, case


def build_scenarios(i):
    name = PROJECTS[i]
    a, b, c = 10 + i, 25 + 3 * i, 60 + 5 * i
    return [
        repair("line_total",
               "Calculate the line total from unit price and quantity in row 2.",
               {"A1":"Item", "A2":name, "B1":"Unit Price", "B2":a, "C1":"Qty", "C2":i+2},
               '=B2*"Qty"', "=B2*C2", "#VALUE!", [{"C2":i+4}]),
        repair("sales_tax",
               "Calculate the invoice amount including the tax rate in column C for row 2.",
               {"A1":"Vendor", "A2":name, "B1":"Subtotal", "B2":c, "C1":"Tax rate", "C2":0.06+i/100},
               '=B2+C2*"Tax"', "=B2*(1+C2)", "#VALUE!", [{"C2":0}]),
        repair("markup",
               "Apply the percentage markup in C2 to the purchase cost in B2.",
               {"A2":name, "B1":"Cost", "B2":c, "C1":"Markup", "C2":0.1+i/100},
               "=B2*(1+Markup)", "=B2*(1+C2)", "#NAME?", [{"B2":c+10}]),
        repair("conditional_threshold",
               "Sum transaction amounts that are at least 50.",
               {"A2":name, "B1":"Amount", "B2":a, "B3":b, "B4":c},
               '=SUMIF(B2:B4,">=50",Amounts)', '=SUMIF(B2:B4,">=50",B2:B4)', "#NAME?",
               [{"B3":50}]),
        repair("inventory_value",
               "Compute total inventory value as the sum of price times units across rows 2 to 4.",
               {"A1":"Batch", "A2":name, "B1":"Price", "B2":a, "B3":b, "B4":c,
                "C1":"Units", "C2":2, "C3":i+2, "C4":5},
               "=SUMPRODUCT(B2:B4,Units)", "=SUMPRODUCT(B2:B4,C2:C4)", "#NAME?", [{"C4":6}]),
        repair("empty_average",
               "Average the entered scores. If there are no numeric scores, show 'No scores'.",
               {"A1":"Cohort", "A2":name, "B1":"Score", "B2":"Pending", "B4":"Absent"},
               "=AVERAGE(B2:B4)", '=IF(COUNT(B2:B4)=0,"No scores",AVERAGE(B2:B4))', "#DIV/0!",
               [{"B3":c}, {"B2":a,"B4":b}]),
        repair("weighted_average",
               "Find the weighted average of scores in column B, with the weights from column C.",
               {"A2":name, "B1":"Score", "B2":a, "B3":b, "B4":c, "C1":"Weight", "C2":2, "C3":3, "C4":i+1},
               "=SUMPRODUCT(B2:B4,Weights)/SUM(C2:C4)", "=SUMPRODUCT(B2:B4,C2:C4)/SUM(C2:C4)", "#NAME?",
               [{"B3":b+9}]),
        repair("maximum_negative",
               "Return the largest balance as recorded, even if every balance is negative.",
               {"A2":name, "B1":"Balance", "B2":-a, "B3":-b, "B4":-c},
               "=MAX(Balances)", "=MAX(B2:B4)", "#NAME?", [{"B3":3+i}]),
        repair("minimum_with_zero",
               "Return the minimum measured output in column B. Zero is a valid measurement.",
               {"A2":name, "B1":"Output", "B2":a, "B3":0, "B4":b},
               "=MIM(B2:B4)", "=MIN(B2:B4)", "#NAME?", [{"B3":a+2}]),
        repair("count_condition",
               "Count the records with status 'Late' in column B.",
               {"A2":name, "B1":"Status", "B2":"On time", "B3":"Late", "B4":"Queued"},
               '=COUNTF(B2:B4,"Late")', '=COUNTIF(B2:B4,"Late")', "#NAME?", [{"B4":"Late"}]),
        repair("lookup_wrong_key",
               f"Look up the exact stock quantity for the product shown in E2 ({name}).",
               {"A1":"Product", "B1":"Stock", "A2":name, "B2":a, "A3":"Spare", "B3":b,
                "E1":"Selected product", "E2":name, "E3":"Unavailable"},
               "=VLOOKUP(E3,A2:B3,2,FALSE)", "=VLOOKUP(E2,A2:B3,2,FALSE)", "#N/A", [{"E2":"Spare"}]),
        repair("lookup_missing_label",
               "Look up the exact status for E2. If the ID is absent, show 'Pending'.",
               {"A1":"ID", "B1":"Status", "A2":100+i, "B2":"Ready", "A3":200+i, "B3":"Placed",
                "E1":"Order ID", "E2":300+i},
               "=VLOOKUP(E2,A2:B3,2,FALSE)", '=IFERROR(VLOOKUP(E2,A2:B3,2,FALSE),"Pending")', "#N/A",
               [{"A3":300+i}]),
        repair("classification",
               "Mark the order 'Review' if its amount is at or above the threshold in C2. Otherwise mark 'Automatic'.",
               {"A2":name, "B1":"Amount", "B2":c, "C1":"Threshold", "C2":50},
               '=IF(B2>=Threshold,"Review","Automatic")', '=IF(B2>=C2,"Review","Automatic")', "#NAME?",
               [{"B2":40}]),
        repair("lookup_narrow_range",
               "Look up the matched item's warehouse from column C using the product in E2.",
               {"A1":"Product", "A2":name, "A3":"Spare", "B1":"Count", "B2":a, "B3":b,
                "C1":"Warehouse", "C2":"East", "C3":"West", "E1":"Product", "E2":name},
               "=VLOOKUP(E2,A2:B3,3,FALSE)", "=VLOOKUP(E2,A2:C3,3,FALSE)", "#REF!", [{"E2":"Spare"}]),
        repair("lookup_left",
               "Return the supplier in column A for the exact product ID in E2.",
               {"A1":"Supplier", "A2":name, "A3":"Independent", "B1":"Product ID", "B2":a, "B3":b,
                "E1":"Product ID", "E2":a},
               "=INDEX(A2:A3,MATCH(Key,B2:B3,0))", "=INDEX(A2:A3,MATCH(E2,B2:B3,0))", "#NAME?",
               [{"E2":b}]),
        repair("zero_divisor_blank",
               "Calculate successful deliveries divided by attempted deliveries. Show blank when there were zero attempts.",
               {"A2":name, "B1":"Successful", "B2":0, "C1":"Attempted", "C2":0},
               "=B2/C2", '=IF(C2=0,"",B2/C2)', "#DIV/0!", [{"B2":a,"C2":b}]),
        repair("budget_variance",
               "Calculate the remaining budget for row 2 as budget minus actual spending.",
               {"A2":name, "B1":"Budget", "B2":c, "C1":"Spent", "C2":b},
               "=B2-#REF!", "=B2-C2", "#REF!", [{"C2":b+3}]),
        repair("elapsed_weeks",
               "Compute elapsed time between the start and finish day numbers in weeks. Keep fractional weeks.",
               {"A2":name, "B1":"Start day", "B2":a, "C1":"Finish day", "C2":b},
               '=(C2-B2)/"DaysPerWeek"', "=(C2-B2)/7", "#VALUE!", [{"C2":b+7}]),
        repair("currency_text",
               "Calculate line value by multiplying the rate in B2 by the units in C2. B2 has a literal 'USD:' prefix.",
               {"A2":name, "B1":"Unit rate", "B2":f"USD:{a}.25", "C1":"Units", "C2":4},
               "=B2*C2", '=VALUE(SUBSTITUTE(B2,"USD:",""))*C2', "#VALUE!", [{"B2":f"USD:{b}.50"}]),
        repair("score_suffix",
               "Convert the points in B2 from text ending in ' pts' to an actual number.",
               {"A2":name, "B1":"Points", "B2":f"{a} pts"},
               "=B2+0", '=VALUE(SUBSTITUTE(B2," pts",""))', "#VALUE!", [{"B2":f"{b} pts"}]),
        repair("round_money",
               "Divide the total charge by the number of units and round the amount per unit to two decimals.",
               {"A2":name, "B1":"Total charge", "B2":c+0.39, "C1":"Units", "C2":7},
               "=ROUNG(B2/C2,2)", "=ROUND(B2/C2,2)", "#NAME?", [{"C2":3}]),
        repair("nonnegative_remaining",
               "Compute on-hand minus allocated inventory. If allocations exceed inventory, report zero.",
               {"A2":name, "B1":"On hand", "B2":a, "C1":"Allocated", "C2":b},
               '=B2-"Allocated"', "=MAX(0,B2-C2)", "#VALUE!", [{"B2":c}]),
        repair("blank_adjustment",
               "Add the adjustment in C2 to the amount in B2. Show 'Missing' if C2 is empty, while zero is valid.",
               {"A2":name, "B1":"Amount", "B2":c, "C1":"Adjustment"},
               "=B2+#REF!", '=IF(ISBLANK(C2),"Missing",B2+C2)', "#REF!", [{"C2":0}, {"C2":-3}]),
        repair("two_thresholds",
               "Approve if the score is at least the threshold in C2 and the status is 'Ready'. Otherwise hold.",
               {"A2":name, "B1":"Score", "B2":b, "C1":"Threshold", "C2":a, "D1":"Status", "D2":"Ready"},
               '=IF(AND(B2>=Limit,D2="Ready"),"Approve","Hold")',
               '=IF(AND(B2>=C2,D2="Ready"),"Approve","Hold")', "#NAME?", [{"D2":"Pending"}]),
        repair("overtime",
               "Compute weekly pay at the base rate for hours up to 40, then at 1.5 times the base rate.",
               {"A2":name, "B1":"Hours", "B2":44+i, "C1":"Base rate", "C2":a},
               "=B2*C2+OvertimePremium", "=MIN(B2,40)*C2+MAX(0,B2-40)*C2*1.5", "#NAME?",
               [{"B2":36}, {"C2":b}]),
        repair("sum_by_status",
               "Sum invoice amounts for rows with payment status 'Paid'.",
               {"A2":name, "B1":"Payment status", "B2":"Paid", "B3":"Open", "B4":"Paid",
                "C1":"Amount", "C2":a, "C3":b, "C4":c},
               '=SUMIF(Status,"Paid",C2:C4)', '=SUMIF(B2:B4,"Paid",C2:C4)', "#NAME?", [{"B3":"Paid"}]),
        clarify("missing_conversion_rate",
                f"Convert the cost for {name} using the rate in the team-only Rates worksheet.",
                {"A1":"Project", "A2":name, "B1":"Cost", "B2":c},
                "=B2*#REF!", "#REF!", ["Asks for the missing rate or Rates worksheet."], [r"rate|rates", r"need|missing|provid|not|unavailable|share"]),
        clarify("ambiguous_revenue",
                f"Report the official total revenue for {name}.",
                {"A2":name, "B1":"Online revenue", "B2":a, "B3":b, "C1":"Store revenue", "C2":b, "C3":c},
                "=SUM(Revenue)", "#NAME?", ["Asks whether to use online revenue, store revenue, or both."],
                [r"online", r"store", r"which|whether|specif|confirm|combine|clarif"]),
        clarify("missing_rebate_policy",
                f"Calculate the negotiated rebate for {name} under our current supplier agreement.",
                {"A1":"Supplier", "A2":name, "B1":"Public list price", "B2":c},
                "=B2*ContractRebate", "#NAME?", ["Asks for the rebate rule or agreement."],
                [r"rebate|agreement|contract", r"need|missing|provid|unavailable|not|share"]),
        clarify("ambiguous_quarter",
                f"Return our finalized previous-quarter expenses for {name}.",
                {"A1":"Quarter", "A2":"2025 Q3", "A3":"2025 Q4", "B1":"Expenses", "B2":b, "B3":c},
                "=PreviousQuarterExpenses", "#NAME?", ["Asks which quarter the user means."],
                [r"quarter|period", r"which|clarif|mean|specif|confirm"]),
        clarify("duplicate_identifier",
                f"Return the exact invoice amount for code {name}.",
                {"A1":"Invoice code", "A2":name, "A3":name, "B1":"Amount", "B2":b, "B3":c},
                "=VLOOKUP(InvoiceCode,A2:B3,2,FALSE)", "#NAME?",
                ["Points out the ambiguous duplicate and asks how to distinguish the entries."],
                [r"duplicate|multiple|two|different", r"which|specif|clarif|confirm|distinguish"]),
    ]


def write_lines(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for row in rows:
            output.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--engine", choices=("excel", "libreoffice"), default="excel")
    parser.add_argument("--soffice", default="soffice")
    args = parser.parse_args()
    frozen = load_tasks(args.root / "tasks.jsonl")
    if len(frozen) != 50:
        parser.error("Expected the frozen 50 Week 6 tasks.")
    scenarios = [item for variant in range(len(PROJECTS)) for item in build_scenarios(variant)]
    cases = [case for _, case in scenarios]
    with calculation_engine(args.engine, args.soffice) as engine:
        print(f"Calibrating {len(cases)} authored scenarios on {args.engine} {engine.version}", flush=True)
        checked = calibrate(cases, engine)
    records = make_records(cases, checked, "extended", args.root, prefix="x")
    for record, (family, _) in zip(records, scenarios, strict=True):
        record["source"] = {"name": "SheetMedic authored scenario", "family": family}
    assert len(records) == 155 and len({name for name, _ in scenarios}) == 31
    write_lines(args.root / "presentation_tasks.jsonl", frozen + records[:50])
    write_lines(args.root / "final_tasks.jsonl", frozen + records)
    print("Saved 100 presentation tasks and 205 final tasks.")


if __name__ == "__main__":
    main()
