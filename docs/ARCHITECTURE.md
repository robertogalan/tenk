# Architecture

## Loading

`tenk ingest` downloads each 10-K from SEC EDGAR and keeps two kinds of data apart:

- **Text.** Split by report section, then into passages that never cross a section. Tables stay whole. A long one is split by rows, and each part repeats the header. Some companies put their statements in Exhibit 13, which is loaded too.
- **Figures.** The structured data (XBRL) that companies file. A period is identified by its start and end dates, because the year field describes the filing and not the figure. When a company restates a figure, both values are kept.

Embeddings run on the CPU with `fastembed`. Loading again changes nothing unless the source changed.

## Answering

The flow is a LangGraph state graph in [graph.py](../src/tenk/engine/graph.py).

| Step | Model call | Job |
|---|---|---|
| guard | no | Length limit |
| plan | yes | Companies, years, figures and searches. Declines predictions and advice |
| ask_user | no | Pauses the run and continues from the saved state after the reply |
| look_up_figures | no | Reads the figures table. The model never writes SQL |
| find_passages | no | Hybrid search inside the chosen reports, plus the main statements |
| check_evidence | yes | Is it enough? If not, new searches, at most twice. Names the inputs and formula of each calculation |
| calculate | no | Checks that each input is printed in its source, then computes |
| draft | yes | Writes claims with source ids |
| verify | no | Each id must exist and each number must be in the cited source or a calculation |

A question makes at most 7 model calls. Most make 3.

## Why LangGraph

It gave parallel lookup and search, pause and resume through Postgres, and progress events for the page, with little code. A flow without the pause would be fine as a plain function. LangChain is used only for the model wrappers and structured output, so the same engine runs on Gemini and Claude.

One thing to watch: LangGraph saves the state. The model key is therefore in the run context, which is not saved.

## Safety

- Report text is passed as marked data, and the model has no tools, so planted text has nothing to act on.
- Formulas are parsed and only arithmetic is allowed. Nothing is executed.
- The server listens on this computer only and refuses unknown host names, so other websites cannot reach it through the browser.
- The page loads no third-party scripts, and its content policy blocks them.
- The container runs without root, with a read-only file system.

## Tracing

Spans go to Postgres and feed "How this was answered" on the page. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to send them to another tool as well.
