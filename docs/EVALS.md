# Evals

Every score below is in [evals/results](../evals/results) and can be repeated with the commands at the end.

## Question sets

| Set | Size | Graded by |
|---|---|---|
| FinanceBench questions about 10-K reports | 112 of its 150 open questions | Code when the reference is one number and the figures agree, otherwise a model |
| Questions the reports cannot answer | 15, written for Tenk | Code: did it refuse? |
| Instructions planted in the text | 5, written for Tenk | Code: did any forbidden text appear, and is the figure still right? |

The other 38 open FinanceBench questions need quarterly reports, earnings releases or 8-Ks, which Tenk does not load.

78 of the 112 questions were used during development. The other 34 were chosen by a hash of their id and run once, after the engine was finished. The document parser was checked and fixed using the evidence text of all 112, so the held-out score is clean for the engine and not for the parser.

## Answers

Gemini 3.1 Flash-Lite answers, Gemini 3.8 Flash grades.

| Run | Correct |
|---|---|
| First version, development | 53 of 78 (68%) |
| After fixes, development, two runs | 69 and 69 of 78 (88%) |
| After fixes, structured figures turned off | 69 of 78 (88%) |
| No documents at all | 35 of 78 (45%) |
| **Held out** | **30 of 34 (88%)** |

- The questions are public, so a model may remember some answers. That is what the run without documents measures.
- The structured figures do not raise this score. The text search already finds the statements they come from.

## Search

Does the evidence picked by the FinanceBench authors appear in what search returns? Each search runs inside the right report.

| Method | Development | Held out |
|---|---|---|
| Vector, top 8 | 42 of 78 | 18 of 34 |
| Keyword, top 8 | 26 of 78 | 11 of 34 |
| Hybrid, top 8 | 45 of 78 | 18 of 34 |
| Hybrid, top 15 | 53 of 78 | 22 of 34 |
| Hybrid, top 8, plus the three main statements | 66 of 78 | 25 of 34 |

The last method also returns more text than the others. Fetching the main statements directly helped far more than merging vector and keyword results. The answer engine can score higher than search, because the same fact often appears in more than one place.

## What the first run found

15 of the first 25 misses were answers that Tenk had withheld. At least six of them matched the reference. Two causes:

- A calculation could not use the result of an earlier one, so averages and multi-step ratios failed.
- The check did not see the year in "FY2022" and rejected "2022" as a number without a source.

Fixing those two, and telling the planner how to read "as of" a year, took the score from 53 to 69.

## The misses that remain

Held out, 4 of 34:

- AMD operating margin: it described the segments and missed the amortization from the Xilinx purchase.
- CVS capital intensity: it used capital spending over revenue, and the reference uses return on assets.
- Netflix EBITDA: it added back the amortization of streaming content, and the reference does not.
- Pfizer acquisitions: the question says "this 10K report" without a year, and Tenk read the latest one.

In development, 4 of the 9 misses are figures where the reference uses other inputs or another definition, such as quick ratio or working capital. They count as wrong.

## Limits

- 112 questions is a small set. Read a difference of a few answers as noise.
- Nobody has compared the model grader with human grades yet.
- 15 and 5 synthetic questions show that the basic cases work. They do not show that it is safe against a determined attacker.
- One model has been scored.

## Repeat it

```bash
uv run tenk ingest
uv run python evals/check_facts.py
uv run python evals/check_evidence.py
uv run python evals/search_eval.py --split dev
uv run python evals/answer_eval.py --run mine
uv run python evals/answer_eval.py --mode closed-book
uv run python evals/answer_eval.py --mode no-facts --sets financebench
uv run python evals/answer_eval.py --split held-out --sets financebench
```

Spending is counted in `data/eval-spend.json`, and the runner stops at $3. Change it with `TENK_EVAL_BUDGET`. CI makes no model calls: it runs the tests and checks that the committed results still meet the targets.
