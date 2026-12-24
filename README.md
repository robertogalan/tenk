# Tenk

Ask a question about a public company's annual report and get an answer you can check.

**Status: phase 1 of 7.** It downloads annual reports (10-K) from the SEC and stores their text, tables and
reported figures. It does not answer questions yet. The plan is in [spec.md](spec.md).

## Run it

You need Docker and [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env          # add your name and email, which the SEC requires
docker compose up -d --wait
uv run tenk ingest
uv run tenk fact BA gross_profit 2022-12-31
```

## Checks

```bash
uv run pytest                          # parser, splitter and period rules
uv run python evals/check_facts.py     # figures against the printed statements
uv run python evals/check_evidence.py  # is the evidence for each question stored?
```

Results on the fiscal 2022 reports of AMD, Boeing and American Express:

| Check | Result |
|---|---|
| Figures that match the printed statements | 64 of 64 |
| FinanceBench questions with their evidence stored | 21 of 21 |

These figures were also used to correct the metric mapping, so they show it is right for these three
companies and say nothing yet about others.

## Data

Filings come from [SEC EDGAR](https://www.sec.gov/search-filings). Evaluation questions come from
[FinanceBench](https://github.com/patronus-ai/financebench) by Patronus AI (CC BY-NC 4.0). They are
downloaded when needed and are not part of this repo.
