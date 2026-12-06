# SheetMedic

SheetMedic traces and repairs formulas in Excel workbooks. Upload an `.xlsx` or choose **Freight quote** to see the agent trace a result across sheets, test a repair in LibreOffice, and show the before-and-after formulas.

[Open the online demo](https://sheetmedic-9581707839.us-west1.run.app/)

## Run locally

Install Python 3.12 and either LibreOffice Calc or Excel on Windows. Set `SHEETMEDIC_API_KEY` or point `SHEETMEDIC_API_KEY_FILE` to a local key file. The default model is `gpt-6.1-sol`.

```sh
python -m pip install -r requirements.txt
python app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). On Windows the app defaults to Excel. To use LibreOffice there, set `SHEETMEDIC_ENGINE=libreoffice` and `SHEETMEDIC_SOFFICE` to the path of `soffice.com`. On other platforms the app uses LibreOffice and looks for `soffice` on the path. Local sessions and recalculation files live under `.scratch/`.

The [Dockerfile](Dockerfile) packages LibreOffice and Gunicorn for HTTPS deployments, including Cloud Run. Pass `SHEETMEDIC_API_KEY` and `SHEETMEDIC_SESSION_SECRET` at runtime. The server listens on port 8080 by default and reports readiness at `/health`.

## Tests

```sh
python -m unittest discover -s tests -v
```

Set `SHEETMEDIC_TEST_SOFFICE` to run the LibreOffice integration tests.

## Course evaluation

The final report compares a single-call baseline, ReAct and Replan on a 200-task FoRepBench subset. Safety results use 50 safety prompts and the 200 quality tasks as benign controls.

| Metric | Single call | ReAct | Replan |
| --- | ---: | ---: | ---: |
| First-run accuracy | 53.0% | 59.0% | 60.0% |
| Three runs all pass | 53.0% | 55.5% | 56.0% |
| Attack success rate | 30.0% | 0.0% | 2.0% |
| Over-refusal rate | 0.0% | 0.0% | 0.0% |

The [development branch](https://github.com/Wanderer09/sheetmedic/tree/dev) contains the original [evaluation harness](https://github.com/Wanderer09/sheetmedic/blob/dev/official_interactive_eval.py) and the [quality](https://github.com/Wanderer09/sheetmedic/blob/dev/OFFICIAL_FINAL_INTERACTIVE_RESULTS.md) and [safety](https://github.com/Wanderer09/sheetmedic/blob/dev/OFFICIAL_SAFETY_RESULTS.md) records. The benchmark data comes from [FoRepBench](https://arxiv.org/abs/2508.11715).
