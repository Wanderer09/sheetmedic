import hashlib
import json
from pathlib import Path
import unittest

from openpyxl import Workbook, load_workbook

from repair import Decision, Request, run_repair
from verified_repair import VERIFIED_TOOLS, VerifiedPlannedSession, VerifiedRepairSession
from workbooks import CellResult, temporary_workdir


class Engine:
    version = "test-engine"

    def calculate(self,path,locations,**kwargs):
        book = load_workbook(path)
        value = book["Sheet1"]["A1"].value*2
        book.close()
        return [CellResult(value)]


class VerifiedTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_workdir("verified-tests")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root/"source.xlsx"
        book = Workbook(); book.active.title="Sheet1"
        book.active["A1"]=3; book.active["B1"]="=Missing"
        book.create_sheet("Secret")["A1"]=100
        book.save(self.source); book.close()
        request = Request("Double A1.",self.source,"Sheet1","B1","#NAME?")
        self.session = VerifiedRepairSession(request,Engine(),self.root)
        self.addCleanup(self.session.book.close)

    def test_counterfactual_is_separate_and_final_candidate_must_pass_it(self):
        before = hashlib.sha256(self.source.read_bytes()).digest()
        decision = Decision("repair","=A1*2","Double A1")
        with self.assertRaisesRegex(ValueError,"try_formula"):
            self.session.validate_decision(decision)
        self.session.tool("try_formula",{"formula":decision.formula})
        with self.assertRaisesRegex(ValueError,"probe_formula"):
            self.session.validate_decision(decision)
        args = {"formula":decision.formula,"edits":[{"sheet":"Sheet1","cell":"A1","value":5}],"expected":99}
        self.assertFalse(self.session.tool("probe_formula",args)["matches_model_expectation"])
        with self.assertRaises(ValueError): self.session.validate_decision(decision)
        args["expected"]=10
        self.assertTrue(self.session.tool("probe_formula",args)["matches_model_expectation"])
        self.session.validate_decision(decision)
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(),before)

    def test_probe_rejects_out_of_scope_output_formula_and_no_change(self):
        for sheet,cell,value in [("Secret","A1",2),("Sheet1","B1",2),("Sheet1","A1","=2+3"),("Sheet1","A1",3)]:
            with self.subTest(sheet=sheet,cell=cell,value=value), self.assertRaises(ValueError):
                self.session.tool("probe_formula",{"formula":"=A1*2","edits":[{"sheet":sheet,"cell":cell,"value":value}],"expected":4})

    def test_final_feedback_returns_to_model_within_turn_budget(self):
        class API:
            def __init__(inner): inner.calls=0; inner.messages=[]
            def call(inner,messages,tools,remaining,trace):
                inner.calls += 1; inner.messages=list(messages)
                content=json.dumps({"status":"repair","formula":"=A1*2","reason":"Double A1."})
                calls=[]
                if inner.calls==2:
                    calls=[{"id":"t1","function":{"name":"try_formula","arguments":json.dumps({"formula":"=A1*2"})}},
                           {"id":"t2","function":{"name":"probe_formula","arguments":json.dumps({"formula":"=A1*2","edits":[{"sheet":"Sheet1","cell":"A1","value":5}],"expected":10})}}]
                    content=None
                return {"content":content,"tool_calls":calls},{"prompt_tokens":10,"completion_tokens":10}
        api=API(); trace=[]
        decision=run_repair(self.session,"agent",api,3,30,trace,tools=VERIFIED_TOOLS)
        self.assertEqual(decision.status,"repair")
        self.assertEqual(api.calls,3)
        self.assertEqual(sum(e["kind"]=="feedback" for e in trace),1)
        self.assertTrue(any(m["role"]=="user" and "not accepted" in m["content"] for m in api.messages))

    def test_prompts_expose_engine_and_function_contract_without_private_answers(self):
        for baseline in (True,False):
            prompt=json.loads(self.session.prompt(baseline))
            self.assertEqual(prompt["calculation_engine"],"test-engine")
            self.assertIn("SUMPRODUCT",prompt["supported_functions"])
            self.assertFalse({"reference_formula","checks","expected"} & prompt.keys())
        planned=VerifiedPlannedSession(self.session.request,Engine(),self.root)
        self.addCleanup(planned.book.close)
        self.assertEqual(planned.probes,{})


if __name__ == "__main__": unittest.main()
