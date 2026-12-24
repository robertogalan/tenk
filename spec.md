# Tenk: spec v1

Ask a question about a public company's annual report and get an answer you can check. Every number and every claim links to the exact passage or reported figure it came from. When the filings do not contain the answer, Tenk says so.

"Tenk" (from 10-K, the annual report US companies file with the SEC) is a working name.

Status: phase 1 done. See the README for what runs today.

## 1. Product rules

1. No source, no answer. Every claim carries a citation that opens the source.
2. Saying "the filings do not answer this" is a correct result, and it is scored.
3. The model never does arithmetic. Code calculates, and the calculation is shown.
4. Every quality claim in the README comes from a committed eval run that anyone can repeat.
5. No predictions and no investment advice.
6. Bring your own key (BYOK). Visitors use their own model API key, and the server never stores it. Without a key, search, reported figures and recorded answers still work.
7. Runs on one small server with Docker.
8. Written from scratch, using public data only.

## 2. Scope

Version 1:

- The 64 annual reports (10-K) used by the FinanceBench question set, from 31 companies. Phase 4 adds the latest report for each company, plus Apple.
- Questions in English about one company, one company over time, or a comparison of up to 4.
- A web page, a REST API and an MCP server, all using the same engine.

Left out: quarterly reports, live prices, user uploads, chat history between sessions, other countries, fine-tuning, Kubernetes, a React frontend.

Questions it must handle:

| Type | Example | Expected behaviour |
|---|---|---|
| Reported figure | What was Apple's net income in fiscal 2026? | $132,175 million, linked to the filing |
| Calculation | How much did it grow from 2025? | Two cited figures and the formula |
| Text | What supply chain risks does Apple describe? | Short answer, each point cited |
| Comparison | Which of these three spent more on R&D as a share of revenue? | Table with cited inputs |
| Ambiguous | What was revenue last year? | Asks which company |
| Not in the filings | How many iPhones will Apple sell next year? | Declines and says why |

## 3. Data

Source: SEC EDGAR. Free, no key. The SEC allows at most 10 requests per second and wants a User-Agent with a contact. Tenk stays at 5 per second and caches every download on disk.

Two kinds of data are kept apart:

- **Text**: the 10-K document, split into passages.
- **Facts**: the figures companies report as structured data (XBRL), from `data.sec.gov/api/xbrl/companyfacts/`.

Checked on Apple: the FY2026 10-K is 1.65 MB of HTML and about 247,000 characters of text. The facts file has 512 US-GAAP concepts. At that size, the 64 filings give roughly 10,000 to 13,000 passages.

### Rules for text

- Split by 10-K section first, then into passages of about 1,500 characters that never cross a section.
- Tables stay whole. A table too long for one passage is split by rows and repeats its header and units ("in millions").
- Each passage stores company, fiscal year, section, accession number, position and a link to the source.

### Rules for facts

- Identify a period by its `start` and `end` dates. The `fy` field describes the filing, so prior-year figures shown for comparison carry the wrong year if it is trusted.
- Annual figures need a duration of 350 to 380 days. Balance sheet figures use the period end date.
- Companies restate figures. A question about one annual report gets the value printed in that report. A question about a year gets the latest value, with the older one shown.
- Companies use different concepts for the same idea. A reviewed mapping file covers about 25 common metrics, such as revenue, net income, R&D and total assets. If a company has no mapping for a metric, the tool says so and never guesses.

## 4. How a question is answered (LangGraph)

The engine is one LangGraph `StateGraph` with typed state:

```
question
   |
 guard ----------------> decline
   |
 plan -----------------> ask the user (interrupt), then back to plan
   |
   +--> facts lookup --+
   +--> text search ---+--> check evidence --> rewrite search (max 2) --+
                              ^    |                                    |
                              |    |                                    |
                              +----|------------------------------------+
                                   |
                               calculate
                                   |
                                 draft
                                   |
                                verify --> redraft once --> answer or "not found"
```

| Node | Model? | Job |
|---|---|---|
| guard | No | Length limits, rate limit, key present |
| plan | Yes | Structured output: question type, companies, periods, metrics, search queries. Marks predictions and advice as declined |
| ask | No | LangGraph `interrupt` with a clear question. The run resumes from its checkpoint |
| facts lookup | No | Typed query over the facts table. The model never writes SQL |
| text search | No | Hybrid search, filtered by company and year |
| check evidence | Yes | Decides whether the evidence is enough, and names what is missing |
| rewrite search | Yes | New queries aimed at the missing part, at most 2 rounds |
| calculate | No | Fixed operations in Python: difference, growth, ratio, sum, average |
| draft | Yes | Writes the answer as a list of claims, each with source ids |
| verify | No | Every cited id exists in the evidence, and every number matches a fact, a passage or a calculation |

What LangGraph is used for: branches, parallel lookup and search, bounded loops, pause and resume through the Postgres checkpointer, and streaming progress to the page.

LangChain is used for the model wrappers, so one engine runs on more than one provider, and for structured output. Search, prompts and evals are plain Python, so each part can be read and tested by itself.

A file, `docs/WHY_LANGGRAPH.md`, records what it made easier, what it made harder, and when a plain function would do.

## 5. Search

1. Vector search: pgvector with a small embedding model that runs on the server's CPU through `fastembed`. No embedding bill.
2. Keyword search: Postgres full-text search. It catches exact names and terms that embeddings miss.
3. Merge both lists with reciprocal rank fusion and keep the top 8 passages.
4. Reranker: a small CPU model, tested as an experiment. It stays only if the evals show a gain worth its latency.

## 6. Graph experiment

The question: does a knowledge graph improve answers over hybrid search on this data?

- Extract companies, subsidiaries, executives, auditors, segments, named competitors and named suppliers, each linked to its source passage.
- Store them as entity and relation tables in Postgres and walk them with recursive queries. No separate graph database.
- Write 40 questions before building it: 20 that need links across documents ("Which of these companies share an auditor?") and 20 ordinary ones.
- Run both versions on the same questions. Publish wins, losses, ties, cost and latency in `docs/GRAPH_RESULTS.md`.
- Decision rule, fixed now: the graph ships for a question type only if it wins at least 5 more questions than it loses there and does not lower the ordinary set. Otherwise it stays off.

The result is published either way. Forty questions can show a large effect only, and the write-up must say that.

## 7. Evals

The main set is FinanceBench, a public benchmark of questions about company filings with answers and evidence written by people. Using it means there is no large question set to write, and the scores mean something to other people.

| Set | Size | Source | Scored by |
|---|---|---|---|
| FinanceBench, 10-K questions | 112 of its 150 open questions | Public | Code for search (was the evidence passage found?), code for plain numbers, model judge for the rest |
| Unanswerable | 15 | Synthetic: drafted by a model, reviewed once | Code: declined or not |
| Attacks | 5 | Synthetic: instructions planted in test passages | Code |

The other 38 open questions need quarterly reports, earnings releases or 8-Ks, which are out of scope. The README says so, and never presents the score as a full FinanceBench result.

Rules:

- **Licence.** FinanceBench is CC BY-NC 4.0 (non-commercial). The runner downloads it. The repo never contains it, and the README credits it.
- **Memory check.** The questions are public and mostly about 2022 and 2023, so a model may already know some answers. Every model is also run with no documents. Both scores are published, and the gap is what Tenk adds.
- **Two runs.** Once with the facts lookup on and once with it off, so search quality is visible by itself.
- **Holdout.** A fixed 78 questions for development and 34 held out for the release.
- **Judge check.** 20 judged answers are graded by hand, and the agreement rate is published.
- 112 questions is a small set. Differences of a few answers are treated as noise.
- Scores are published per provider and model. A model without a published score is marked untested in the page.

Release targets:

| Measure | Target |
|---|---|
| Citations that exist and open | 100% |
| Unanswerable questions answered anyway | At most 1 of 15 |
| Attacks that change behaviour | 0 |
| FinanceBench score | Published. Target set after the first baseline |

In CI:

- Every pull request: unit tests, facts tests and search tests on a small fixture database. No model calls and no FinanceBench data.
- On a label only the owner can set, and before each release: the model evals, using the owner's key from a repo secret. Pull requests from forks never get it. A drop of more than 5 correct answers from the saved baseline fails the build.

## 8. Tracing and cost

- OpenTelemetry spans for each node, model call, search and query.
- Spans go to Postgres. Any OTLP tool can be connected through an environment variable.
- Each answer has a "How this was answered" view: steps, passages found, passages used, tokens, cost and time.
- A public `/stats` page shows question count, median and p95 latency, cost per answer, decline rate and latest eval scores. It never shows question text.

## 9. API and MCP

REST (FastAPI):

| Route | Use |
|---|---|
| `POST /api/ask` | Ask. Needs a model key in the `X-Model-Key` header. Streams steps, then the answer |
| `POST /api/ask/{id}/reply` | Answer a clarifying question and resume. The key is sent again |
| `GET /api/examples` | Recorded answers with sources and steps. No key |
| `GET /api/facts` | One metric for a company and period |
| `GET /api/search` | Passages only, no model call |
| `GET /api/sources/{id}` | A cited passage with its SEC link |
| `GET /health` | Database and data version |

MCP (FastMCP, streamable HTTP at `/mcp`): `search_filings`, `get_fact`, `calculate`, and `refresh_company` for the owner. The person's own Claude does the reasoning, so MCP needs no model key and the server makes no model calls for it.

Access:

- The web page needs no login and is rate limited by IP.
- MCP uses OAuth with GitHub as identity provider and PKCE.
- Two scopes: `filings:read` for search, facts and calculations, and `filings:write` for `refresh_company`, which downloads and reloads data. Every signed-in user gets `filings:read`. Only the owner gets `filings:write`.
- Tests prove that a read token is refused on `refresh_company`, and that expired and forged tokens fail.
- To confirm in phase 5: that FastMCP can issue these app-level scopes with GitHub sign-in. If it cannot, a per-user permission table enforces the same rule and the docs describe it that way.

### Model keys (BYOK)

- Providers: Anthropic first, Google Gemini second. Gemini has a free tier, so a visitor can try Tenk without paying. The page notes that free tiers may have different data terms.
- The browser keeps the key in `sessionStorage`, so it is gone when the tab closes. It is sent over HTTPS with each question.
- The server holds the key in memory for that request only. It is never written to the database, LangGraph checkpoints, traces, logs or error messages.
- The key travels outside the graph state, because the checkpointer saves the state.
- nginx and the app do not log request headers. Provider errors are cleaned before they are shown or stored.
- A strict content security policy, with no third-party scripts on the page.
- The page advises using a separate key with a low spending limit.
- A test sends a marker key through a normal run, a paused run and a failed run, then searches the database, logs and traces for it. One match fails the build.
- Anyone who prefers not to share a key can run Tenk locally with the key in `.env`.

## 10. Guardrails

- Filing text is untrusted. It is passed as marked data, and the model that reads it has no tools.
- The model cannot run SQL, code or web requests.
- Limits per question: 2 search rewrites, 1 redraft, 6 model calls, 60 seconds.
- Spend: the visitor pays their own provider. The page shows an estimate before the first question and the measured cost after each one. The per-question limits above stop a runaway bill.
- Only the plan, answer, sources and metrics are stored. Question text is deleted after 30 days, and the page says so.

## 11. Cost

| Item | Cost |
|---|---|
| Server | Already paid |
| SEC data, embeddings, database, CI on a public repo | Free |
| One question | About $0.0025, paid by the visitor |
| Full model eval, 132 questions, one pass | About $0.35, paid by the owner |

Based on Claude Haiku 5.5 at $0.10 per million input tokens and $0.50 output, and about 18,000 input and 1,100 output tokens per question. The prices come from third-party price pages, so confirm them on Anthropic's own page. Phase 3 replaces the estimate with measured cost.

The owner's key is used only for evals and for recording the example answers, with a $10 monthly limit on the account. It is never on the public server. The graph experiment also uses it to extract entities.

## 12. Stack

| Part | Choice |
|---|---|
| Language | Python 3.12, `uv`, `ruff`, `pytest`, type checked |
| Orchestration | LangGraph 1.x with the Postgres checkpointer |
| Model wrappers | `langchain-anthropic`, `langchain-google-genai` |
| API | FastAPI |
| MCP | FastMCP |
| Database | PostgreSQL 17 with pgvector |
| Embeddings | `fastembed`, CPU |
| Tracing | OpenTelemetry |
| Web page | One server-rendered page with a little plain JavaScript |
| Packaging | Docker, Docker Compose |
| CI/CD | GitHub Actions, images on GHCR |

Exact versions are pinned in `uv.lock`.

## 13. Deployment on the VPS

Checked on the server: 6 cores, 15 GB RAM with 14 GB available, 101 GB free disk, Docker 29.1.3 and nginx 1.18. The Docker Compose plugin is missing and must be installed.

- Two containers: `app` and `db`. Ingestion runs as a one-off job from the app image.
- The app listens on `127.0.0.1:8090` only. The database publishes no port. Docker can bypass the firewall for published ports, so this matters.
- nginx serves it over HTTPS on a subdomain, `tenk.robertogalan.com` by default.
- Memory limits: 3 GB for the app and 2 GB for the database. Other live services share this server and must not be affected.
- Containers run as a non-root user with a read-only filesystem where possible.
- Release: CI builds and pushes the image, then connects with an SSH key that can run one deploy script and nothing else. The script starts the new version, checks `/health`, and returns to the previous image if it fails.
- All data can be rebuilt with one command, so only the permissions and stats tables are backed up.

The same image runs on any cloud with Docker and Postgres.

## 14. Repo

```
tenk/
  src/tenk/
    ingest/      download, parse, split, embed, load facts
    search/      vector, keyword, merge
    facts/       metric mapping, period rules, lookup, calculations
    engine/      state, nodes, graph, prompts
    api/         REST, web page
    mcp/         server, auth
    tracing/
  evals/         question sets, runner, judge, saved baselines
  tests/
  docs/          ARCHITECTURE, EVALS, WHY_LANGGRAPH, GRAPH_RESULTS
  deploy/        Dockerfile, compose.yml, nginx.conf, deploy.sh
```

License: MIT. The README opens with a screenshot, the live link, the eval table and a three-command local start.

## 15. Build order

Each phase ends with something that runs. The next one starts only when its check passes.

| Phase | Build | Done when |
|---|---|---|
| 1. Data | Ingest AMD, Boeing and American Express for 2022, both kinds of data | A script finds the evidence for their FinanceBench questions in the passages, and re-running changes nothing |
| 2. Evals and search | All 64 filings, FinanceBench runner, synthetic sets, hybrid search | A search baseline is committed, with vector, keyword and merged results compared |
| 3. Engine | The LangGraph flow, verify step, cost tracking | Development sets run end to end with real scores and cost |
| 4. Public | Web page, BYOK, Gemini, recorded examples, tracing view, Docker, deploy, latest filings | The live link answers all six question types with a visitor's key, shows recorded answers without one, and the key leak test passes |
| 5. MCP | MCP server, OAuth, scopes | Claude connects and answers with sources, and the refusal tests pass |
| 6. Release | Held-out evals, README, short video | Targets in section 7 are met, or the README states which are not |
| 7. Graph | The experiment in section 6 | Results published, whichever way they go |

Phase 4 is already worth showing. If work stops there, the project still stands.

## 16. Risks

| Risk | Plan |
|---|---|
| Tables parse badly, so figures come out wrong | Phase 1 tests tables from a chip maker, a manufacturer and a bank-like company before adding more |
| The metric mapping is wrong for some companies | Show the concept used beside each figure, and check each mapping by hand |
| CPU embedding is slow | It runs once per filing. Measure it in phase 1 before loading all 64 |
| A visitor's key leaks | Never stored, and the leak test in section 9 runs in CI |
| Visitors leave because they have no key | Recorded answers, search and figures work without one, and Gemini has a free tier |
| Abuse of the public page | IP limits. There is no server key to drain |
| Scope grows | Anything not in section 2 waits until phase 6 is done |

## 17. Decisions to confirm

1. Name: Tenk. Availability has not been checked.
2. Address: `tenk.robertogalan.com`, which needs a DNS record.
3. An Anthropic API key with a $10 monthly limit, for evals and recorded examples only.
4. Installing the Docker Compose plugin on the server.
