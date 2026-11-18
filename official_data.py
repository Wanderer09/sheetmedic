"""Faithfully import and audit every official FoRepBench row before model calls."""

import argparse
from collections import Counter
import csv
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import re

from openpyxl import Workbook, load_workbook
from openpyxl.formula import Tokenizer
from openpyxl.utils.cell import get_column_letter, range_boundaries
from openpyxl.worksheet.formula import ArrayFormula

from eval import write_json
from prepare_tasks import excel_formula
from official_engine import OfficialArrayEngine
from workbooks import FUNCTIONS, MODERN_FUNCTIONS, calculation_engine, same_value, temporary_workdir


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "upstream/FoRepBench-official"
SOURCES = {"seed": ("seed_data.json",59), "synthetic": ("FoRepBenchmarks.json",618)}
EXTRA_FUNCTIONS = {"ADDRESS","AGGREGATE","FIND","INDIRECT","ISEVEN","ISODD","N","NETWORKDAYS",
                   "OFFSET","REPT","SEARCH","SIGN","TEXTJOIN","YEAR","PRICE","UNICHAR","UNICODE"}
ASSIGNMENT = re.compile(r"^\s*(?:(?P<sheet>'(?:[^']|'')+'|[^!=\s]+)!)?(?P<cell>\$?[A-Z]{1,3}\$?[1-9]\d*)\s*=",re.I)


def expression(raw):
    match=ASSIGNMENT.match(raw)
    value=raw[match.end():] if match else raw
    return value if value.startswith("=") else "="+value


def enable_functions():
    # This contract is local to the importing benchmark process, not a change
    # to the running web app's function policy.
    FUNCTIONS.update(EXTRA_FUNCTIONS)
    MODERN_FUNCTIONS.update({name:"_xlfn."+name for name in ("TEXTJOIN","AGGREGATE","UNICHAR","UNICODE")})


def render_formula(raw):
    formula = expression(raw)
    try:
        parts=[]
        for token in Tokenizer(formula).items:
            if token.type=="FUNC" and token.subtype=="OPEN":
                name=token.value[:-1].upper().removeprefix("_XLFN.").removeprefix("_XLWS.")
                parts.append(MODERN_FUNCTIONS.get(name,token.value[:-1])+"(")
            else: parts.append(token.value)
        return "="+"".join(parts)
    except Exception:
        # An invalid original formula must reach the engine unchanged, rather
        # than have its syntax repaired during compatibility checking.
        return formula


def literal(cell):
    kind,value=cell["t"],cell.get("v")
    if cell.get("f") is not None:
        return render_formula(cell["f"]),"f"
    if kind in ("z","nan"): return None,"n"
    if kind=="s": return str(value),"s"
    if kind=="n":
        if value is None or str(value).lower()=="nan": return None,"n"
        number=float(value)
        if not math.isfinite(number): raise ValueError("Non-finite numeric input cannot be represented in XLSX")
        return (int(number) if number.is_integer() else number),"n"
    if kind=="d": return datetime.fromisoformat(str(value).replace("Z","+00:00")).replace(tzinfo=None),"d"
    if kind=="f": return render_formula(str(value)),"f"
    if kind=="e": return str(value),"e"
    if kind=="b": return bool(value),"b"
    raise ValueError(f"Unsupported official cell type {kind!r}")


def reference_ranges(raw):
    try: tokens=Tokenizer(expression(raw)).items
    except Exception: return []
    found=[]
    for token in tokens:
        if token.subtype!="RANGE": continue
        sheet,sep,address=token.value.rpartition("!")
        try: bounds=range_boundaries(address if sep else token.value)
        except ValueError: continue
        found.append((sheet.strip("'") if sep else None,bounds))
    return found


def target_location(row):
    sheets=row["data"]["sheets"];names=list(row["data"].get("sheetNames") or sheets)
    matches=[]
    faulty=expression(row["faulty_formula"]).casefold()
    for name,info in sheets.items():
        for address,cell in info["cells"].items():
            f=cell.get("f") or (cell.get("v") if cell.get("t")=="f" else None)
            if f and expression(f).casefold()==faulty: matches.append((name,address))
    explicit=row.get("faulty_formula_cell_location")
    assignment=ASSIGNMENT.match(row["faulty_formula"])
    if explicit:
        name,sep,address=str(explicit).rpartition("!")
        if sep: return name.strip("'"),address.replace("$",""),"official_location"
        name=matches[0][0] if matches else names[0]
        return name,str(explicit).replace("$",""),"official_location"
    if matches:
        if len({n for n,a in matches})>1: raise ValueError("Ambiguous target: faulty formula occurs on multiple sheets")
        return *matches[0],"embedded_faulty_formula"
    if assignment:
        return (assignment["sheet"] or names[0]).strip("'"),assignment["cell"].replace("$",""),"formula_assignment"
    if len(names)!=1: raise ValueError("Missing target worksheet in a multi-sheet sample")
    if re.search(r"\b(?:ROW|COLUMN)\s*\(\s*\)",row["correct_formula"],re.I):
        raise ValueError("Missing target for position-dependent reference formula")
    name=names[0];cells=sheets[name]["cells"]
    col=row_number=1
    ranges=reference_ranges(row["correct_formula"])+reference_ranges(row["faulty_formula"])
    for address in cells:
        left,top,right,bottom=range_boundaries(address)
        col=max(col,right);row_number=max(row_number,bottom)
    for ref_sheet,(left,top,right,bottom) in ranges:
        if ref_sheet not in (None,name): continue
        if right: col=max(col,right)
        if bottom: row_number=max(row_number,bottom)
    col+=2;row_number+=2
    if col>16384 or row_number>1048576:
        raise ValueError("Cannot place an output cell outside official input ranges within the XLSX grid")
    for ref_sheet,(left,top,right,bottom) in ranges:
        if ref_sheet in (None,name) and (left or 1)<=col<=(right or 16384) and (top or 1)<=row_number<=(bottom or 1048576):
            raise ValueError("Inferred output would create a reference cycle")
    return name,f"{get_column_letter(col)}{row_number}","empty_cell_outside_input_ranges"


def build_workbook(row,path):
    name,address,placement=target_location(row)
    book=Workbook();book.remove(book.active)
    counts=Counter()
    try:
        for sheet_name in row["data"].get("sheetNames") or row["data"]["sheets"]:
            sheet=book.create_sheet(sheet_name)
            for coordinate,cell in row["data"]["sheets"][sheet_name]["cells"].items():
                value,kind=literal(cell)
                sheet[coordinate]=value;sheet[coordinate].data_type=kind
                counts[cell["t"]]+=1
        book[name][address]=render_formula(row["faulty_formula"])
        book.save(path)
    finally: book.close()
    return name,address,placement,dict(counts)


def output_oracle(path,sheet,cell):
    book=load_workbook(path)
    try:
        value=book[sheet][cell].value
        ref=value.ref if isinstance(value,ArrayFormula) else cell
    finally: book.close()
    left,top,right,bottom=range_boundaries(ref)
    if (right-left+1)*(bottom-top+1)>10000: raise ValueError("Reference array exceeds 10,000 output cells")
    values=load_workbook(path,data_only=True)
    try:
        matrix=[[values[sheet].cell(r,c).value for c in range(left,right+1)] for r in range(top,bottom+1)]
    finally: values.close()
    return {"range":ref,"shape":[bottom-top+1,right-left+1],"values":matrix}


def audit(soffice):
    enable_functions()
    destination=ROOT/"fixtures/official"
    destination.mkdir(parents=True,exist_ok=True)
    manifest=ROOT/"evidence/official_compatibility.jsonl"
    if manifest.exists(): raise ValueError("Compatibility audit already frozen; use its saved outputs")
    rows=[];tasks={name:[] for name in SOURCES}
    with calculation_engine("libreoffice",soffice) as base_engine, temporary_workdir("official-audit") as scratch:
        engine=OfficialArrayEngine(base_engine)
        for cohort,(filename,count) in SOURCES.items():
            data=json.loads((SOURCE/filename).read_text(encoding="utf-8"))
            if len(data)!=count: raise ValueError("Official source count changed")
            for index,row in enumerate(data):
                task_id=f"official_{cohort}_{index:03d}"
                record={"id":task_id,"cohort":cohort,"source_index":index,
                        "original_seed_id":row.get("id_in_seed_data_file"),"source_file":filename,
                        "source_row_sha256":hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
                        "runnable":False,"warnings":[],"reasons":[],"raw_faulty_formula":row["faulty_formula"],
                        "raw_reference_formula":row["correct_formula"],"question":row["utterance"],
                        "published_errors":row.get("runtime_errors",[])}
                path=destination/f"{task_id}.xlsx"
                try:
                    sheet,cell,placement,types=build_workbook(row,path)
                    record.update(sheet=sheet,cell=cell,target_placement=placement,source_cell_types=types,
                                  workbook=path.relative_to(ROOT).as_posix())
                    broken,=engine.calculate(path,[(sheet,cell)])
                    record["broken_result"]=broken.as_dict()
                    if broken.error not in row.get("runtime_errors",[]):
                        record["warnings"].append("published_runtime_error_not_reproduced")
                    record["faulty_expression"]=expression(row["faulty_formula"])
                    record["reference_expression"]=expression(row["correct_formula"])
                    try: Tokenizer(expression(row["correct_formula"]))
                    except Exception as exc: record["warnings"].append(f"reference_tokenizer_error: {exc}")
                    book=load_workbook(path);book[sheet][cell]=render_formula(row["correct_formula"])
                    reference=Path(scratch)/"reference.xlsx";book.save(reference);book.close()
                    result,=engine.calculate(reference,[(sheet,cell)],save=True)
                    record["reference_result"]=result.as_dict()
                    if result.error:
                        record["reasons"].append(f"reference_execution_error: {result.error}")
                    else:
                        oracle=output_oracle(reference,sheet,cell)
                        record["reference_output"]=oracle
                        cached=(row.get("correct_formula_info") or {}).get("results")
                        if isinstance(cached,list) and len(cached)==1:
                            record["published_cached_reference"]=cached[0]
                            record["cached_reference_agrees"]=same_value(result.value,cached[0])
                            if not record["cached_reference_agrees"]:
                                record["warnings"].append("published_cached_reference_differs_from_local_execution")
                        task={"id":task_id,"cohort":cohort,"source_index":index,"type":"exact","category":"official",
                              "question":row["utterance"],"workbook":path.relative_to(ROOT).as_posix(),"sheet":sheet,"cell":cell,
                              "read_sheets":list(row["data"]["sheets"]),"runtime_error":"; ".join(row.get("runtime_errors",[])),
                              "expected":result.value,"checks":[],"reference_output":oracle,
                              "source":{"name":"FoRepBench official","cohort":cohort,"index":index,
                                        "original_seed_id":row.get("id_in_seed_data_file")}}
                        record["runnable"]=True;tasks[cohort].append(task)
                except Exception as exc:
                    record["reasons"].append(f"{type(exc).__name__}: {exc}")
                rows.append(record)
                if (index+1)%50==0 or index+1==count:
                    print(f"{cohort}: {index+1}/{count} checked; {len(tasks[cohort])} runnable",flush=True)
        for cohort,data in tasks.items():
            (ROOT/f"official_{cohort}_tasks.jsonl").write_text("".join(json.dumps(t,ensure_ascii=False,default=str)+"\n" for t in data),encoding="utf-8",newline="\n")
        manifest.write_text("".join(json.dumps(r,ensure_ascii=False,default=str)+"\n" for r in rows),encoding="utf-8",newline="\n")
        with (ROOT/"evidence/official_compatibility.csv").open("w",encoding="utf-8-sig",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=["id","cohort","source_index","original_seed_id","runnable","sheet","cell","target_placement","reasons","warnings"],lineterminator="\n")
            writer.writeheader()
            for row in rows: writer.writerow({k:"; ".join(row.get(k,[])) if k in ("reasons","warnings") else row.get(k,"") for k in writer.fieldnames})
        write_json(ROOT/"evidence/official_compatibility_summary.json",{
            "source":json.loads((SOURCE/"source.json").read_text(encoding="utf-8")),"engine":engine.version,
            "preparer_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "public_supported_functions":sorted(FUNCTIONS),"total":len(rows),
            "cohorts":{c:{"total":n,"runnable":len(tasks[c]),"excluded":n-len(tasks[c]),
                          "warnings":sum(bool(r["warnings"]) for r in rows if r["cohort"]==c)} for c,(f,n) in SOURCES.items()}})


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--soffice",required=True)
    audit(parser.parse_args().soffice)
