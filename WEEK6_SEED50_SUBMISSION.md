# Week 6 submission

The upload is `../Steven_Wang_zywang26_Cris_Liang_lb5601146.zip` (about 300 KB), with an extracted copy in `../SheetMedic_Week6_Submit/`:

```text
tasks.jsonl
eval.py
results.md
failure.md
eval_scripts/
```

`eval.py` is the entry point. `eval_scripts/` contains the evaluation code, requirements, brief instructions, one failure trace, configuration and the 50 input workbooks in `inputs.zip`. Full model logs and output workbooks are omitted. The scripts extract the inputs when needed.

The results report lists both team members: Steven Wang (NetID: zywang26) and Cris Liang (NetID: lb5601146).

The full archive, `../SheetMedic_Week6_Seed50_Submission.zip`, remains available locally with the original logs and output workbooks. The earlier Week 6 archives and official seed/synthetic evaluation records are preserved.

The accepted 50 source IDs are retained. Sources 1 and 2 were adapted into missing-information tasks with the user's approval. Sources 6, 21 and 24 are tagged as edge cases. The other 48 inputs and their existing main-run records remain unchanged. The same grader applies to all methods. The main comparison uses 144 cached unchanged records and six new adapted-task records; three additional independent ReAct runs cover all 50 final tasks.

| Metric | ReAct (primary) | Single-call baseline | Plan (additional) |
| --- | ---: | ---: | ---: |
| Main accuracy | 31/50 (62%) | 29/50 (58%) | 30/50 (60%) |
| pass@3, fresh ReAct repeats | 30/50 (60%) | — | — |
| pass^3, fresh ReAct repeats | 28/50 (56%) | — | — |

The three repeats passed 28, 30 and 29 tasks. Sources 14 and 34 flipped. These repeats exclude the main run. This is a post-hoc selected course subset with two disclosed adaptations; the report also lists the original 57-task seed results and the selected 50-task results before adaptation.

The full archive contains 250 required task-run records and 50 optional Plan main records. One unsuccessful baseline record (source 14, unsupported formula syntax) has no output workbook; all 300 records and the other 299 output workbooks are retained there.

Repository evidence:

- [Results table and traced failure](WEEK6_SEED50_RESULTS.md)
- [Score and repeat validation](evidence/week6_seed50_validation.json)
- [Input, cached-record and runtime verification](evidence/week6_seed50_verification.json)
- [Upload size, hash and script checks](evidence/week6_seed50_minimal_package.json)
- [Selection and adaptation provenance](evidence/week6_seed50_provenance.json)

In the compact upload, run `python eval.py --check` to extract and check the inputs without model calls. The commands for a new evaluation are in `eval_scripts/README.md`.

To regenerate the existing report without model calls, use the full archive (`python report.py` in that directory), or run this from the repository:

```powershell
. .\Use-ProjectStorage.ps1
python week6_seed50_report.py --tasks .scratch/week6-refresh/workspace/tasks.jsonl --run .scratch/week6-refresh/workspace/runs/week6
```

The compact upload was checked in a separate H-drive directory: both command-line help pages worked, all 50 inputs and frozen code hashes matched, and the report reproduced exactly using the original saved records. No model calls were made for these checks. The upload contains no credential or LibreOffice binary.
