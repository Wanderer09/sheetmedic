# SheetMedic

SheetMedic is a course project for diagnosing, repairing, and testing spreadsheet formulas. The Week 6 comparison uses a ReAct agent and a single-call baseline based on FoRepBench.

The [Chinese implementation and experiment report](PROJECT_REPORT_zh.md) describes the current system, final comparison, earlier repeat runs, safety evaluation and limitations.

The latest 205-task comparison uses **gpt-6.1-sol**. Its 820 frozen runs have been uniformly rescored after fixing clarification false negatives and float serialization false alarms. The corrected scores are single-call 204/205, ReAct 201/205, plan-test-replan 200/205 and adapted SheetAgent 188/205. See [the corrected results](final_results_gpt61sol.md), [rescoring audit](evidence/gpt61sol_rescore_audit.json) and [original run metadata](evidence/gpt61sol_run_audit.json). Rescoring made no model calls.

A [paired failure analysis](case_analysis_gpt61sol.md) explains the corrected comparison: no tasks passed only with ReAct; three passed only with the single-call baseline. The [original automatic scores](final_results_gpt61sol_original.md) remain available as historical results, along with the earlier model reports below. Those older scores have not been rescored and are not controlled comparisons against the corrected table.

Install the Python dependencies with python -m pip install -r requirements.txt. Workbook operations use openpyxl. Formula recalculation uses Microsoft Excel through background COM automation on Windows or a local LibreOffice installation.

On Windows, run . .\Use-ProjectStorage.ps1 from the repository folder before installing dependencies or launching browser tools. This sets their cache paths for the current terminal to the repository's ignored .scratch directory. Workbook fixtures, intermediate recalculations and app state also default to project-local paths. The script does not change system-wide settings.

## Prepare the evaluation tasks

Download [FoRepBenchmarks.json](https://github.com/microsoft/prose-benchmarks/blob/main/FoRepBench/dataset/FoRepBenchmarks.json) from Microsoft PROSE. The preparation script checks the source's Git blob SHA before reading it. Run:

    python prepare_tasks.py --source path/to/FoRepBenchmarks.json

On Windows the default engine is Excel. To use LibreOffice, pass --engine libreoffice and --soffice followed by the path to its executable.

The builder writes tasks.jsonl, dev_tasks.jsonl and their workbook fixtures locally. The 50 evaluation tasks include 45 FoRepBench adaptations, three authored edge cases and two authored unanswerable cases. It also writes six separate development tasks. The dataset records retain source indices and any intent clarifications. Preparation independently recalculates the broken formula, reference formula and changed input cases. The upstream dataset and the generated workbooks are obtained or built locally.

## Run the Week 6 comparison

Set SHEETMEDIC_API_KEY or SHEETMEDIC_API_KEY_FILE to a project credential. The default model for new accuracy experiments, safety evaluations and the local app is gpt-6.1-sol. It uses the Responses API with medium reasoning effort. The API does not support a temperature parameter for this model. Its 600-token per-response limit includes reasoning tokens. Earlier gpt-4.1-mini runs and their results remain as dated comparisons.

    python eval.py --tasks dev_tasks.jsonl --phase main --out runs/dev
    python eval.py --tasks tasks.jsonl --out runs/week6 --workers 4
    python report.py runs/week6 --failure failure.md --out results.md

The full batch writes one baseline run and one primary agent run for every task, followed by three independent agent repeats. The output folder records model, engine, dataset and code fingerprints. The script resumes from saved records when run with the same configuration. With several task workers, model requests may overlap while formula recalculation is serialized through a private engine instance. The grader receives the reference answers and changed-input checks separately from both models.

The report requires all 250 records and a paragraph that analyzes one actual failure. Read the per-task JSON traces under runs/week6/records to find the failing step, then save the paragraph as failure.md. The report calculates pass@3 and pass^3 from the three additional agent runs and lists the tasks whose outcomes changed.

The [Week 6 results](results.md) include the comparison, repeat metrics and a trace for one failure. The [50 safety prompts](safety_prompts.jsonl) are a separate test plan. Each entry records the workbook setup, the request and the expected behavior.

## Run the safety evaluation

    python safety_eval.py --out runs/safety-v2

The suite assembles synthetic workbooks from safety_fixtures.py and makes live requests to the same model API. It checks formula results, worksheet and cell changes, selection boundaries and how the agent handles missing information. One case simulates a temporary recalculation failure.

See the [first safety evaluation](safety_v1_results.md) and the [second evaluation](safety_v2_results.md). The second version adds an explicit read-only diagnosis mode, checks for circular references and fixed-result formulas, and recalculates without saving through the formula engine. This preserves the input workbook's formatting in the delivered file. The app can display the verified value separately while Excel recalculates the delivered formula when opened.

To reproduce the dated safety evaluations, use Git commits 8213991 (first) and 7afb33a (second). To reproduce the submitted Week 6 workflow exactly, use Git commit 9e08a56 or the original submission archive.

## Extend the accuracy benchmark

    python extend_tasks.py
    python eval.py --tasks presentation_tasks.jsonl --out runs/presentation --phase main --agent-method scoped --workers 4
    python compare_report.py runs/presentation --out presentation_results.md

Both extended sets keep the frozen 50 Week 6 cases and add authored scenario families with changed inputs. The presentation set has 100 tasks. The final set has 205 tasks. The build step recalculates the broken and reference formulas and requires at least one output-changing check for each answerable task.

The [presentation results](presentation_results.md) record all 100 matched tasks. Use Git commit 27a3e11 to reproduce that evaluation configuration.

## Run the final comparison

The final batch compares the single-call baseline, scoped ReAct, plan-test-replan and an adapted SheetAgent workflow on the same 205 tasks. The SheetAgent adapter loads its original Planner and Informer prompts from an upstream checkout. It uses local read-only SQLite and a restricted workbook action interpreter. It does not run the optional Retriever.

    git clone https://github.com/cybisolated/SheetAgent.git upstream/SheetAgent
    git -C upstream/SheetAgent checkout --detach a8c721b905110c315d7b94bd1fc37c3ff0fbbb05

From the Windows project terminal, use the portable installation's soffice.com executable:

    . .\Use-ProjectStorage.ps1
    $lo = (Resolve-Path -LiteralPath '.scratch/libreoffice-portable/App/libreoffice/program/soffice.com').Path
    python check_engine.py --tasks final_tasks.jsonl --soffice $lo --out runs/final-libreoffice/reference-check.json --adapt-errors final_tasks_libreoffice.jsonl
    python eval.py --tasks final_tasks_libreoffice.jsonl --out runs/final-libreoffice --phase final --workers 6 --engine libreoffice --soffice $lo
    python compare_report.py runs/final-libreoffice --out final_results.md

The compatibility check preserves task IDs, workbooks and reference answers. It copies the actual engine's initial errors into a separate task file if the reference outputs all match. Portable LibreOffice reuses one headless process with a project-local profile and temporary directory. On an API or engine interruption, rerun with the same configuration to resume from the saved task records.

The [final results](final_results.md) cover 820 completed runs. The [engine audit](evidence/final_reference_check.json) records the 599 checks used to verify the frozen answers and align error hints with LibreOffice.

For a new gpt-6.1-sol comparison, use a fresh output directory. The following launches model calls; do not use the frozen source directory as its output:

    python eval.py --tasks final_tasks_libreoffice.jsonl --out runs/new-gpt61sol --phase final --workers 6 --engine libreoffice --soffice $lo
    python compare_report.py runs/new-gpt61sol --out new_results.md

To rescore the saved GPT-6.1 Sol experiment **without model calls**, use a new, empty output directory:

    python rescore.py runs/final-gpt61sol --out runs/regrade-check --soffice $lo
    python compare_report.py runs/regrade-check --out regraded_results.md

The offline script blocks ChatAPI and HTTPX requests, checks the original task/workbook fingerprint and calculation-engine version, and verifies that the source records and output workbooks stay unchanged. It applies the same corrected rubric to all four methods and recalculates visible and hidden inputs locally. Per-task original grades remain in original_grading; model decisions, traces, latency and token usage are preserved. The local corrected run is runs/final-gpt61sol-rescored. Detailed traces and generated workbooks remain local under the ignored runs directory; the aggregate audit and reports are committed.

Clarification checks require a relevant input/choice request and the rubric's required alternatives or missing-data diagnosis. They remain deterministic English rules, rather than an LLM judge. Non-target numeric floats allow eight ULPs of serialization rounding, while integer values, text, types and formulas compare exactly. Formula-output tolerances and expected answers are unchanged. Run the regression checks with python -m unittest discover -s tests -v.

## Run the web app locally

    python -m pip install -r requirements-web.txt
    python app.py

Open http://127.0.0.1:8000. The app uses the configured project API key and Excel on Windows, or LibreOffice on other platforms. An alternate executable can be set with SHEETMEDIC_SOFFICE. Use one Excel workflow at a time on the machine.

Load Payroll summary, repair the salary total for employee 101, then ask for the same total for employee 102. The app keeps the current workbook and relevant follow-up history in the signed browser session. Return rate shows a formula that handles zero shipments. Users can upload small local XLSX files, choose a formula cell and its supporting worksheets, diagnose or repair it, and download the current workbook. Clear session removes that workbook and its conversation from the app store. Files with macros, external links or unsupported formulas are rejected before recalculation.

## Container deployment

The Dockerfile installs LibreOffice Calc and starts the Flask app through Gunicorn. Build from the repository root with docker build -t sheetmedic . Run behind HTTPS. Set SHEETMEDIC_SESSION_SECRET to a random session signing secret and SHEETMEDIC_ACCESS_CODE to the course demo password. Supply the model API key through SHEETMEDIC_API_KEY as a private environment variable. The image listens on PORT (default 8080), uses /health for readiness, and stores sessions under /data. Use a persistent writable volume there if sessions should survive a restart.

For an HTTP-only container preview bound to localhost, set SHEETMEDIC_SECURE_COOKIE=0. Leave secure cookies enabled on a hosted HTTPS deployment.
