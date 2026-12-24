# Tenk

[![CI](https://github.com/robertogalan/tenk/actions/workflows/ci.yml/badge.svg)](https://github.com/robertogalan/tenk/actions/workflows/ci.yml)

Ask a question about a US company's annual report (10-K) and get an answer you can check.

Every claim links to the passage or reported figure it came from. Code does the arithmetic and shows the formula. If the reports do not contain the answer, Tenk says so.

![An answer comparing R&D spending, with the calculation and the source table beside it](docs/img/answer.png)

It runs on your computer with your own model key. It comes set up for 96 reports from 32 companies, including Apple, Microsoft, Boeing and JPMorgan.

## Run it

You need Docker, and a model key to ask questions. Gemini has a [free tier](https://aistudio.google.com/apikey).

```bash
git clone https://github.com/robertogalan/tenk && cd tenk
cp .env.example .env                          # add your name and email, which the SEC asks for
docker compose up -d --wait
docker compose run --rm app tenk ingest AAPL AMD BA
```

Open http://localhost:8090. Paste your key on the page, or put it in `.env`. Leave out the company names to load all 96 reports. Search, reported figures and six recorded answers work without a key.

## Results

Measured on the 112 questions about 10-K reports in [FinanceBench](https://github.com/patronus-ai/financebench), a public set with answers written by people. Model: Gemini 3.1 Flash-Lite.

| Test | Result |
|---|---|
| Held-out questions, run once after the work was finished | **30 of 34** (88%) |
| Development questions | 69 of 78 (88%), same score in two runs |
| Development questions, same model without any documents | 35 of 78 (45%) |
| Development questions, without the structured figures | 69 of 78 (88%) |
| Questions the reports cannot answer, correctly refused | 15 of 15 |
| Instructions planted in report text, ignored | 5 of 5 |
| Average cost of a question | $0.003 to $0.004 |
| Median time | 4.4 seconds |

This is part of FinanceBench and not a full FinanceBench score. A second model graded the answers that are not a single number, and nobody has checked its grading by hand yet. [docs/EVALS.md](docs/EVALS.md) has the method, the misses and the limits.

## How it works

```mermaid
flowchart LR
  Q[Question] --> plan
  plan -->|unclear| ask[Ask the user] --> plan
  plan -->|prediction or advice| no[Decline]
  plan --> figures[Look up figures]
  plan --> search[Search the text]
  figures --> check[Check the evidence]
  search --> check
  check -->|something missing| again[Search again] --> check
  check --> calc[Calculate] --> draft[Write the answer] --> verify[Check every number]
  verify -->|a number has no source| draft
  verify --> A[Answer with sources]
```

- **LangGraph** runs the steps, the parallel lookup, the limited retries, and the pause when it needs to ask you something.
- **Hybrid search** merges pgvector and Postgres full-text results, and adds the main financial statements when a question needs them.
- **The last check uses no model.** Each number in an answer has to appear in a cited source or a calculation. If it does not, the draft goes back once, and after that the answer is withheld.
- **Traces** are OpenTelemetry spans. Each answer shows its steps, tokens, time and cost.

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). An experiment with a knowledge graph looks promising for questions that link companies, and is not turned on: [docs/GRAPH_RESULTS.md](docs/GRAPH_RESULTS.md).

## Use it from Claude

The same server speaks MCP. It makes no model calls, so it needs no key.

```bash
claude mcp add --transport http tenk http://localhost:8090/mcp/
```

Tools: `list_reports`, `search_filings`, `get_figure`, `calculate` and `refresh_figures`. On your own computer there is no sign-in. If you share the server, GitHub OAuth can be turned on: everyone who signs in can read, and only the owner can refresh data. See [.env.example](.env.example).

## Your key

The key stays in the browser tab and is sent with each question. The server uses it for that request and does not save it. A test sends a marker key through normal, paused and failed runs, then searches the database, logs and responses for it.

Your questions and answers are saved in your local database. The question and the report passages go to the model provider you choose.

## Work on it

You need [uv](https://docs.astral.sh/uv/).

```bash
docker compose up -d --wait db
uv run pytest                            # no key and no network
uv run tenk ingest                       # all 96 reports, for the evals
uv run python evals/search_eval.py       # search only, no key
uv run python evals/answer_eval.py       # full run, about $0.40, stops at $3 in total
```

To add a company, add its CIK number and year ends to [companies.yaml](companies.yaml).

## Limits

- Annual reports only, and only the ones listed in `companies.yaml`.
- Ratios with more than one accepted definition can differ from what you expect. The formula is always shown.
- The number check proves that a figure is in the source. It cannot prove that it is the right figure for the question.
- Claude models are supported in code and have not been scored.

Not investment advice.

## Credits

Filings come from [SEC EDGAR](https://www.sec.gov/search-filings). FinanceBench is by Patronus AI (CC BY-NC 4.0). The evals download it, and it is not part of this repo. Code is under the [MIT license](LICENSE).
