# Week 6 Seed50 submission

The regenerated standalone delivery is `../SheetMedic_Week6_Seed50_Submission.zip`. The matching extracted directory is `../SheetMedic_Week6_Seed50_Submission/`. The earlier Week 6 archives and official seed/synthetic evaluation records are preserved.

The package contains `tasks.jsonl`, `eval.py`, `results.md`, `failure.md`, all 50 input workbooks, saved model traces and output workbooks. `README.md` in the package explains the task selection, adaptations, rubric, reproduction commands and required dependencies. `SHA256SUMS.txt` covers its files.

The accepted 50 source IDs are retained. Sources 1 and 2 were adapted into missing-information tasks with the user's approval. Sources 6, 21 and 24 are tagged as edge cases. The other 48 inputs and their existing main-run records remain unchanged. The same grader applies to all methods. The main comparison uses 144 cached unchanged records and six new adapted-task records; three additional independent ReAct runs cover all 50 final tasks.

| Metric | ReAct (primary) | Single-call baseline | Plan (additional) |
| --- | ---: | ---: | ---: |
| Main accuracy | 31/50 (62%) | 29/50 (58%) | 30/50 (60%) |
| pass@3, fresh ReAct repeats | 30/50 (60%) | — | — |
| pass^3, fresh ReAct repeats | 28/50 (56%) | — | — |

The three repeats passed 28, 30 and 29 tasks. Sources 14 and 34 flipped. These repeats exclude the main run. This is a post-hoc selected course subset with two disclosed adaptations; the report also lists the original 57-task seed results and the selected 50-task results before adaptation.

The package contains 250 required task-run records and 50 optional Plan main records. One unsuccessful baseline record (source 14, unsupported formula syntax) has no output workbook; all 300 records and the other 299 output workbooks are retained.

Repository evidence:

- [Results table and traced failure](WEEK6_SEED50_RESULTS.md)
- [Score and repeat validation](evidence/week6_seed50_validation.json)
- [Input, cached-record and runtime verification](evidence/week6_seed50_verification.json)
- [Archive size, hash and export checks](evidence/week6_seed50_package.json)
- [Selection and adaptation provenance](evidence/week6_seed50_provenance.json)

To regenerate the report without model calls, run `python report.py` **inside the extracted submission directory**. From the repository, the equivalent command is:

```powershell
. .\Use-ProjectStorage.ps1
python week6_seed50_report.py --tasks .scratch/week6-refresh/workspace/tasks.jsonl --run .scratch/week6-refresh/workspace/runs/week6
```

The export was checked by running both entry points, rebuilding the report without any model calls, checking the frozen runtime and evaluation-driver hashes, verifying every ZIP member against its checksum, and scanning the archive for credential filenames and key tokens. The archive contains no credential or LibreOffice binary. Temporary files and caches stay on H.
