# Does a graph help?

Question: does a graph of links between companies, people and firms answer better than text search on these reports?

**Short answer:** it looks much better on questions that link companies, and makes no clear difference on ordinary ones. It stays off, because the good run came after a fix made with the same questions in view.

## What was compared

| Version | What it does |
|---|---|
| Released | Tenk as it ships: search inside up to 8 chosen reports |
| Search across | The same, plus the 20 best passages from the latest report of every company |
| Graph | The same as released, plus links found by following relations, for example Kraft Heinz, customer, auditor |

The links come from the latest report of each of the 32 companies. A model reads chosen passages and returns links such as "Boeing, auditor, Deloitte". Each link must quote words that are really in its passage. The result is 767 links in one Postgres table, followed with a recursive query. Building it cost $0.17.

The 40 questions were [written and committed](../evals/graph_questions.yaml) before the graph was built: 20 that link companies and 20 ordinary ones. Code grades them.

## Results

Correct answers out of 20, Gemini 3.1 Flash-Lite:

| | Released | Search across | Graph |
|---|---|---|---|
| Link questions, run 1 | 8 | 8 | 9 |
| Link questions, run 2 | 8 | 8 | **15** |
| Ordinary questions, both runs | 18 | 19 | 19 |
| Cost per question, run 2 | $0.0030 | $0.0051 | $0.0025 |

In run 2 the graph won 9 link questions and lost 2 against the released version, and won 11 and lost 4 against search across.

Between the runs two things changed:

- The graph did not understand tickers. The planner sent "BA" and the graph only knew "Boeing", so it found nothing. This was a bug, and fixing it turned 5 answers right.
- The grader did not accept "Advanced Micro Devices" as AMD. This turned 1 answer right. In run 1 the graph score would have been 10 with this fix.

An earlier run was thrown away because a database error stopped every graph question.

## Decision

The rule, set before the experiment: turn the graph on for a type of question if it wins at least 5 more than it loses there, without lowering the ordinary ones. Run 1 fails it and run 2 passes it. Since the bug was found by reading the answers to these same questions, run 2 is not a clean test. The graph needs a new set of questions before it is turned on.

## What went wrong in run 2

- **Missing links.** The auditors of Pfizer and Amcor and the career of Verizon's chief executive were not picked up. Text search found that last one.
- **A wrong answer that looked right.** Asked which company Verizon's chief executive led before, the graph version answered about another Verizon executive, with a source. A gap in the graph does not look like a gap to the model.
- **When the graph found nothing**, the model answered from memory. In a check of two such cases, the source check stopped the answers because they cited nothing real. One of them named a former finance chief.

## Limits

20 questions of each kind can only show a large effect. One model, one way of building the graph, and link questions written by the author of the system.

## Repeat it

```bash
uv run tenk ingest
uv run python evals/build_graph.py
uv run python evals/graph_eval.py --run mine
```

The runner stops at $3 of total eval spending. Raise `TENK_EVAL_BUDGET` if you ran the other evals first.
