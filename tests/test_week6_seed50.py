import json
from pathlib import Path
import shutil
import unittest

from openpyxl import Workbook, load_workbook

from eval import grade
from repair import Decision
from week6_seed50_eval import load_course_tasks
from week6_seed50_prepare import adaptation
from workbooks import temporary_workdir


class CourseTests(unittest.TestCase):
    def test_adaptation_keeps_source_identity_and_does_not_mutate_input(self):
        for index in (1,2):
            old={"id":f"official_seed_{index:03d}","source":{"index":index},"question":"Original", "expected":5,"reference_output":{"shape":[1,1]}}
            new,edits=adaptation(old)
            self.assertEqual(new["id"],old["id"])
            self.assertEqual(old["question"],"Original")
            self.assertEqual(new["type"],"unanswerable")
            self.assertNotIn("expected",new)
            self.assertTrue(edits)

    def test_clarification_rubric_rejects_no_question_guess_and_edit(self):
        with temporary_workdir("week6-rubric-tests") as directory:
            root=Path(directory);source=root/"source.xlsx";output=root/"output.xlsx"
            book=Workbook();book.active.title="Sheet1";book.active["A1"]="List A";book.active["A2"]=10
            book.active["D2"]="=Missing";book.save(source);book.close();shutil.copyfile(source,output)
            for index,reason in ((1,"Could you provide the actual entries for List B?"),(2,"What is EMP0001's actual voice-call handling time in seconds?")):
                t,_=adaptation({"id":"case","source":{"index":index},"sheet":"Sheet1","cell":"D2"})
                self.assertTrue(grade(t,Decision("needs_info",reason=reason),source,output,None,None,root)[0])
                self.assertFalse(grade(t,Decision("needs_info",reason="The required information is missing."),source,output,None,None,root)[0])
                self.assertFalse(grade(t,Decision("repair","=0"),source,output,None,None,root)[0])
            t,_=adaptation({"id":"case","source":{"index":1},"sheet":"Sheet1","cell":"D2"})
            book=load_workbook(output);book.active["A2"]=99;book.save(output);book.close()
            self.assertFalse(grade(t,Decision("needs_info",reason="Could you provide List B?"),source,output,None,None,root)[0])

    def test_loader_enforces_fifty_three_edges_and_two_unanswerables(self):
        with temporary_workdir("week6-loader-tests") as directory:
            root=Path(directory);(root/"input.xlsx").write_bytes(b"fixture placeholder")
            tasks=[]
            for i in range(50):
                t={"id":f"case{i}","workbook":"input.xlsx","type":"exact","category":"edge" if i<3 else "regular","expected":0}
                if i in (48,49):t.update(type="unanswerable",category="unanswerable",rubric=["Ask for input"],evidence_patterns=["input"])
                tasks.append(t)
            path=root/"tasks.jsonl"
            path.write_text("\n".join(json.dumps(t) for t in tasks),encoding="utf-8")
            self.assertEqual(len(load_course_tasks(path)),50)
            path.write_text("\n".join(json.dumps(t) for t in tasks[:-1]),encoding="utf-8")
            with self.assertRaises(ValueError):load_course_tasks(path)


if __name__=="__main__":unittest.main()
