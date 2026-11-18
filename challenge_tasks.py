"""Build and independently reference-check the predeclared small challenge splits."""

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from openpyxl import Workbook, load_workbook

from eval import write_json
from workbooks import calculation_engine, same_value, temporary_workdir, xlsx_formula


FAMILIES = ("money", "tiers", "overnight", "fx", "weighted", "effective")


def numeric_amount(value):
    text = str(value).strip()
    negative = text.startswith("(")
    for mark in ("$", "€", " ", "\xa0", ",", "(", ")"):
        text = text.replace(mark, "")
    try:
        return float(text.replace("−", "-")) * (-1 if negative else 1)
    except ValueError:
        return 0


def amount_formula(address):
    stripped = address
    for mark in ("$", "€", " ", "\xa0", ",", "(", ")"):
        stripped = f'SUBSTITUTE({stripped},"{mark}","")'
    stripped = f'SUBSTITUTE({stripped},"−","-")'
    return f'IFERROR(IF(LEFT(TRIM({address}),1)="(",-1,1)*VALUE({stripped}),0)'


def scenario(family, variant):
    v = variant
    if family == "money":
        sheet = {"A1": "Amount (USD equivalent)", "A2": f"$1,{250+v*10}.50", "A3": f"(€{24+v}.50)",
                 "A4": f"−{100+v}.00", "A5": 12+v, "A6": "2\xa0000.00", "A7": "—"}
        data = {"Data": sheet}
        question = ("Repair Summary!B2 to sum Data!A2:A7. Amounts use a decimal point; commas, spaces and "
                    "nonbreaking spaces are grouping separators. $ and € are display symbols only; all values "
                    "are already USD equivalents. Parentheses and the Unicode minus mean negative amounts. "
                    "A dash or blank contributes zero. Preserve this behavior when the amounts change.")
        reference = "=SUM(" + ",".join(amount_formula(f"Data!A{r}") for r in range(2, 8)) + ")"
        checks = [{"Data!A2": "(100.00)"}, {"Data!A7": "$200.25"}, {"Data!A4": "−9\xa0500.50", "Data!A5": 0}]
        oracle = lambda d: sum(numeric_amount(d["Data"].get(f"A{r}", "")) for r in range(2, 8))
        broken = "=SUM(Data!A2:A7)+MissingAmount"
    elif family == "tiers":
        q = 180 + 35*v
        data = {"Usage": {"A1": "Units", "B1": "Units used", "B2": q},
                "Bands": {"A1": "Lower bound", "B1": "Upper bound", "C1": "Price per unit",
                          "A2": 0, "B2": 100, "C2": 1.2+0.1*v,
                          "A3": 100, "B3": 250, "C3": 0.8+0.05*v,
                          "A4": 250, "B4": 100000, "C4": 0.5+0.02*v}}
        question = ("Calculate the progressive usage charge in Summary!B2. Usage!B2 contains units used. "
                    "Each row of Bands charges only the units between its lower and upper bounds at that row's "
                    "unit price. Zero usage costs zero; the last upper bound covers every allowed usage. "
                    "Do not apply one selected rate to all units.")
        reference = "=" + "+".join(f"MAX(0,MIN(Usage!B2,Bands!B{r})-Bands!A{r})*Bands!C{r}" for r in range(2, 5))
        checks = [{"Usage!B2": 0}, {"Usage!B2": 100}, {"Usage!B2": 350+v}, {"Bands!C3": 2.25}]
        oracle = lambda d: sum(max(0, min(d["Usage"]["B2"], d["Bands"][f"B{r}"])-d["Bands"][f"A{r}"])
                               * d["Bands"][f"C{r}"] for r in range(2, 5))
        broken = "=Usage!B2*UnknownRate"
    elif family == "overnight":
        data = {"Shifts": {"A1": "Start", "B1": "End", "C1": "Unpaid minutes", "D1": "Status",
                            "A2": "22:40", "B2": "01:20", "C2": 20+v, "D2": " final ",
                            "A3": 0.5, "B3": 0.75, "C3": 30, "D3": "FINAL",
                            "A4": "09:00", "B4": "08:00", "C4": 0, "D4": "Cancelled",
                            "A5": None, "B5": "13:00", "C5": 0, "D5": "Final"}}
        question = ("Repair Summary!B2 to return total paid hours for Shifts rows 2:5. Include only status Final "
                    "(ignore case and surrounding spaces) and rows with both times present. Times may be native "
                    "spreadsheet day fractions or HH:MM text. An end before the start means crossing midnight "
                    "once. Subtract unpaid minutes, clamp each row's paid hours at zero, then sum. Incomplete "
                    "or cancelled rows contribute zero. Equal start/end means zero duration.")
        terms = []
        for r in range(2, 6):
            start, end = f"Shifts!A{r}", f"Shifts!B{r}"
            terms.append(f'IF(AND(UPPER(TRIM(Shifts!D{r}))="FINAL",{start}<>"",{end}<>""),'
                         f'MAX(0,MOD(IFERROR(TIMEVALUE({end}),{end})-IFERROR(TIMEVALUE({start}),{start}),1)*24-Shifts!C{r}/60),0)')
        reference = "=" + "+".join(terms)
        def oracle(d):
            total = 0
            for r in range(2, 6):
                s = d["Shifts"]
                a, b = s.get(f"A{r}"), s.get(f"B{r}")
                def time(t):
                    if isinstance(t, str):
                        h, m = map(int, t.split(":")); return (h*60+m)/1440
                    return t
                if str(s[f"D{r}"]).strip().upper() == "FINAL" and a is not None and b is not None:
                    total += max(0, ((time(b)-time(a)) % 1)*24-s[f"C{r}"]/60)
            return total
        checks = [{"Shifts!A2": "10:00", "Shifts!B2": "10:00"},
                  {"Shifts!C2": 500}, {"Shifts!A5": "12:00"}, {"Shifts!D4": "Final"}]
        broken = "=SUM(Shifts!B2:B5)-MissingStart"
    elif family == "fx":
        data = {"Ledger": {"A1": "Amount", "B1": "Currency", "C1": "Status",
                           "A2": 100+v, "B2": "EUR", "C2": " posted ",
                           "A3": 200+2*v, "B3": "GBP", "C3": "Posted",
                           "A4": 50, "B4": "USD", "C4": "POSTED",
                           "A5": 999, "B5": "EUR", "C5": "Cancelled",
                           "A6": -30-v, "B6": "GBP", "C6": "Posted"},
                "FX": {"A1": "Currency", "B1": "USD per unit", "A2": "GBP", "B2": 1.25+v/100,
                       "A3": "USD", "B3": 1, "A4": "EUR", "B4": 1.1+v/100}}
        question = ("Repair Summary!B2 to sum the USD equivalent of Ledger rows 2:6 whose status is Posted, "
                    "ignoring status case and surrounding spaces. Match each row's exact currency code to FX "
                    "and multiply by its USD-per-unit rate. Include negative posted adjustments. FX has one "
                    "rate per currency and contains every currency in the ledger. Rates can change.")
        reference = "=" + "+".join(f'IF(UPPER(TRIM(Ledger!C{r}))="POSTED",Ledger!A{r}*SUMIF(FX!A2:A4,Ledger!B{r},FX!B2:B4),0)' for r in range(2, 7))
        def oracle(d):
            rates = {d["FX"][f"A{r}"]: d["FX"][f"B{r}"] for r in range(2, 5)}
            return sum(d["Ledger"][f"A{r}"]*rates[d["Ledger"][f"B{r}"]] for r in range(2, 7)
                       if d["Ledger"][f"C{r}"].strip().upper() == "POSTED")
        checks = [{"FX!B2": 2}, {"Ledger!C5": "Posted"}, {"Ledger!B2": "GBP"}, {"Ledger!A6": -300}]
        broken = "=SUM(Ledger!A2:A6)*MissingRate"
    elif family == "weighted":
        data = {"Scores": {"A1": "Name", "B1": "Score", "C1": "Weight", "D1": "Status",
                           "A2": "A", "B2": str(80+v), "C2": "25%", "D2": " FINAL ",
                           "A3": "B", "B3": None, "C3": 0.5, "D3": "Final",
                           "A4": "C", "B4": 60+v, "C4": "75%", "D4": "Final",
                           "A5": "D", "B5": 100, "C5": 0.25, "D5": "Draft"}}
        question = ("Repair Summary!B2 to compute the weighted mean of Final scores from Scores rows 2:5. "
                    "Status ignores case and surrounding spaces. Scores may be native numbers, numeric text, "
                    "or blank. Exclude blank/nonnumeric scores and their weights. Weights are either native "
                    "fractions or text percentages; they are nonnegative. Draft rows are excluded. Return "
                    "blank if the included weight total is zero. Normalize by included weights, not all weights.")
        eligible = lambda r: f'AND(UPPER(TRIM(Scores!D{r}))="FINAL",Scores!B{r}<>"",ISNUMBER(IFERROR(VALUE(Scores!B{r}),"")))'
        den = "+".join(f"IF({eligible(r)},IFERROR(VALUE(Scores!C{r}),0),0)" for r in range(2, 6))
        num = "+".join(f"IF({eligible(r)},IFERROR(VALUE(Scores!B{r}),0)*IFERROR(VALUE(Scores!C{r}),0),0)" for r in range(2, 6))
        reference = f'=IFERROR(({num})/({den}),"")'
        def oracle(d):
            numerator = denominator = 0
            for r in range(2, 6):
                s = d["Scores"]; score = s.get(f"B{r}")
                if score is None or s[f"D{r}"].strip().upper() != "FINAL": continue
                try: score = float(score)
                except (ValueError, TypeError): continue
                w = s[f"C{r}"]; weight = float(w[:-1])/100 if isinstance(w,str) and w.endswith("%") else float(w)
                numerator += score*weight; denominator += weight
            return numerator/denominator if denominator else ""
        checks = [{"Scores!B3": "40"}, {"Scores!C2": 0, "Scores!C4": "0%"},
                  {"Scores!D5": "Final"}, {"Scores!B2": "Pending"}]
        broken = "=SUMPRODUCT(Scores!B2:B5,Weights)/SUM(Scores!C2:C5)"
    else:
        data = {"Contracts": {"A1": "Vendor", "B1": "Effective date (Excel serial)", "C1": "Currency", "D1": "Unit price",
                              "A2": "001", "B2": 46000, "C2": "USD", "D2": 11+v,
                              "A3": "001", "B3": 45000, "C3": "USD", "D3": 7+v,
                              "A4": "001", "B4": 45500, "C4": "USD", "D4": 9+v,
                              "A5": "1", "B5": 45900, "C5": "USD", "D5": 99,
                              "A6": "001", "B6": 45800, "C6": "EUR", "D6": 50},
                "Summary": {"A4": "Exact vendor code", "B4": "001", "A5": "As-of date (Excel serial)", "B5": 45700+v*10,
                            "A6": "Units", "B6": 3+v, "A7": "Currency", "B7": "USD"}}
        question = ("Repair Summary!B2 to calculate the charge for units in B6. Choose the latest Contracts "
                    "effective date on or before Summary!B5, restricted to the exact vendor code in B4 and "
                    "currency in B7. Vendor codes are text: 001 and 1 are distinct. Contract rows are not sorted. "
                    "Multiply that row's unit price by units; if no eligible contract exists return zero. "
                    "Dates are native Excel serial numbers, with one row per vendor/currency/effective date.")
        latest = 'MAXIFS(Contracts!B2:B6,Contracts!A2:A6,Summary!B4,Contracts!C2:C6,Summary!B7,Contracts!B2:B6,"<="&Summary!B5)'
        # SUMPRODUCT equality preserves text IDs; SUMIFS criteria may coerce 001 and 1.
        eligible_dates = 'MAX(IF((Contracts!A2:A6=Summary!B4)*(Contracts!C2:C6=Summary!B7)*(Contracts!B2:B6<=Summary!B5),Contracts!B2:B6,0))'
        reference = f'=SUMPRODUCT((Contracts!A2:A6=Summary!B4)*(Contracts!C2:C6=Summary!B7)*(Contracts!B2:B6={eligible_dates})*Contracts!D2:D6)*Summary!B6'
        def oracle(d):
            s = d["Summary"]; c = d["Contracts"]
            eligible = [r for r in range(2,7) if c[f"A{r}"]==s["B4"] and c[f"C{r}"]==s["B7"] and c[f"B{r}"]<=s["B5"]]
            return c[f"D{max(eligible,key=lambda r:c[f'B{r}'])}"]*s["B6"] if eligible else 0
        checks = [{"Summary!B5": 46010}, {"Summary!B5": 44000}, {"Summary!B4": "1"}, {"Summary!B7": "EUR", "Summary!B5": 45900}]
        broken = "=VLOOKUP(B4,Contracts!A2:D6,4,FALSE)*MissingQuantity"
    data.setdefault("Summary", {}).update({"A1": "Repaired result", "B2": broken})
    return data, question, broken, reference, checks, oracle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--soffice", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    directory = root / "fixtures/challenge_v1"
    if any((root/f"challenge_{split}.jsonl").exists() for split in ("dev","holdout")):
        raise ValueError("Challenge splits already exist; do not silently rebuild frozen inputs.")
    directory.mkdir(parents=True, exist_ok=True)
    splits = {"dev": [], "holdout": []}
    audit = []
    with calculation_engine("libreoffice", args.soffice) as engine, temporary_workdir("challenge-build") as scratch:
        for family in FAMILIES:
            for variant in range(6):
                split = "dev" if variant < 2 else "holdout"
                task_id = f"ch_{family}_{variant}"
                data, question, broken, reference, edits, oracle = scenario(family, variant)
                path = directory / f"{task_id}.xlsx"
                book = Workbook(); book.remove(book.active)
                for name, cells in data.items():
                    sheet = book.create_sheet(name)
                    for address, value in cells.items():
                        sheet[address] = value
                        if isinstance(value,str) and not value.startswith("="): sheet[address].data_type = "s"
                book.save(path); book.close()
                target = [("Summary", "B2")]
                bad, = engine.calculate(path, target)
                if not bad.error: raise ValueError(f"{task_id}: broken formula did not fail")
                check_records = []
                for index, edit in enumerate([{}, *edits]):
                    inputs = deepcopy(data)
                    book = load_workbook(path)
                    for key, value in edit.items():
                        name, address = key.rsplit("!",1)
                        inputs[name][address] = value
                        book[name][address] = value
                        if isinstance(value,str): book[name][address].data_type = "s"
                    book["Summary"]["B2"] = xlsx_formula(reference)
                    test = Path(scratch) / "reference.xlsx"; book.save(test); book.close()
                    result, = engine.calculate(test, target)
                    expected = oracle(inputs)
                    if result.error or not same_value(result.value,expected):
                        raise ValueError(f"{task_id}/{index}: reference {result} != independent Python {expected!r}")
                    if index: check_records.append({"edits":edit,"expected":expected})
                    else: visible = expected
                task = {"id":task_id,"type":"exact","category":"challenge","family":family,"split":split,
                        "question":question,"workbook":path.relative_to(root).as_posix(),"sheet":"Summary","cell":"B2",
                        "read_sheets":list(data),"runtime_error":bad.error,"expected":visible,"checks":check_records,
                        "reference_formula":reference,"source":{"name":"SheetMedic authored challenge","variant":variant}}
                splits[split].append(task)
                audit.append({"id":task_id,"split":split,"checks":1+len(check_records),"reference_verified":True})
                print(f"verified {task_id}",flush=True)
        for split,tasks in splits.items():
            (root/f"challenge_{split}.jsonl").write_text("".join(json.dumps(t,ensure_ascii=False)+"\n" for t in tasks),encoding="utf-8",newline="\n")
        write_json(root/"evidence/challenge_reference_check.json",{"engine":engine.version,"tasks":audit,
                   "builder_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})


if __name__ == "__main__":
    main()
