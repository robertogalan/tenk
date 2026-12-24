"""The question flow, as a LangGraph state graph. See docs/ARCHITECTURE.md for the picture."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Literal

import psycopg
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from opentelemetry import trace
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from tenk.engine import prompts
from tenk.engine.calc import CalcError, evaluate
from tenk.engine.models import Model, Usage
from tenk.engine.numbers import numbers, unsupported
from tenk.engine.state import AcrossPlan, Analysis, Draft, Plan, State
from tenk.facts.lookup import METRICS, get_fact, year_ends
from tenk.graph_links import walk
from tenk.search.search import Hit, passages, search, statement

MAX_CALLS = 7
MAX_SEARCH_ROUNDS = 2
MAX_DRAFTS = 2
MAX_FILINGS = 8
MAX_QUESTION = 1500

tracer = trace.get_tracer("tenk")


@dataclass
class Context:
    """Per-run objects. LangGraph does not save this, which is why the model key lives here."""

    pool: ConnectionPool
    model: Model
    usage: Usage
    use_facts: bool = True
    across: Literal["off", "search", "graph"] = "off"  # the experiment in docs/GRAPH_RESULTS.md


Run = Runtime[Context]


def ask_model[T: BaseModel](run: Run, name: str, schema: type[T], system: str, user: str) -> T:
    with tracer.start_as_current_span(f"model:{name}") as span:
        answer, usage = run.context.model.ask(schema, system, user)
        run.context.usage.add(usage)
        span.set_attribute("model", run.context.model.name)
        span.set_attribute("tokens.input", usage.input_tokens)
        span.set_attribute("tokens.output", usage.output_tokens)
        return answer


def traced(name: str, node: Callable[[State, Run], dict]) -> Any:
    def wrapper(state: State, runtime: Run) -> dict:
        with tracer.start_as_current_span(name):
            return node(state, runtime)

    wrapper.__name__ = name
    return wrapper


# --- nodes -------------------------------------------------------------------------------------------


def guard(state: State, runtime: Run) -> dict:
    question = " ".join(state["question"].split())
    if not question or len(question) > MAX_QUESTION:
        return {"result": _refusal(f"Ask a question of up to {MAX_QUESTION} characters.", "declined")}
    return {"question": question, "rounds": 0, "drafts": 0, "clarifications": state.get("clarifications", 0)}


def loaded(conn: psycopg.Connection) -> dict[str, tuple[str, dict[int, str]]]:
    """ticker -> company name and its reports, as fiscal year -> accession number."""
    found: dict[str, tuple[str, dict[int, str]]] = {}
    for ticker, name, year, accession in conn.execute(
        "SELECT ticker, name, fiscal_year, accession FROM filings JOIN companies USING (cik) ORDER BY 2, 3"
    ):
        found.setdefault(ticker, (name, {}))[1][year] = accession
    return found


def plan(state: State, runtime: Run) -> dict:
    with runtime.context.pool.connection() as conn:
        reports = loaded(conn)
    catalogue = "\n".join(
        f"{ticker}: {name}: {', '.join(map(str, years))}" for ticker, (name, years) in reports.items()
    )
    system = prompts.PLAN.format(catalogue=catalogue, metrics=", ".join(METRICS))
    across = runtime.context.across != "off"
    if across:
        system += prompts.ACROSS
    made = ask_model(runtime, "plan", AcrossPlan if across else Plan, system, state["question"])
    if made.status == "decline":
        return {"plan": made.model_dump(), "result": _refusal(made.message, "declined")}
    targets = [t for t in made.targets if t.ticker in reports]
    if made.status == "ok" and not targets and not (isinstance(made, AcrossPlan) and made.path):
        made.status, made.message = "clarify", "Which company do you mean?"
    if made.status == "clarify" and state["clarifications"] >= 2:
        return {"plan": made.model_dump(), "result": _refusal(made.message, "declined")}
    made.targets = targets
    return {"plan": made.model_dump()}


def ask_user(state: State, runtime: Run) -> dict:
    reply = interrupt({"question": state["plan"]["message"]})
    return {
        "question": f"{state['question']}\n(Clarification: {str(reply)[:300]})",
        "clarifications": state["clarifications"] + 1,
    }


def _filings(conn: psycopg.Connection, targets: list[dict]) -> dict[tuple[str, int], str]:
    """The reports to read. For a year that is not loaded, one of the next two reports also prints it."""
    reports = loaded(conn)
    chosen: dict[tuple[str, int], str] = {}
    for target in targets:
        years = reports[target["ticker"]][1]
        wanted = target["years"] or [max(years)]
        for year in wanted:
            near = next((y for y in (year, year + 1, year + 2) if y in years), None)
            if near is not None:
                chosen[target["ticker"], near] = years[near]
    return dict(list(chosen.items())[:MAX_FILINGS])


def look_up_figures(state: State, runtime: Run) -> dict:
    if not runtime.context.use_facts:
        return {"facts": []}
    found: list[dict] = []
    with runtime.context.pool.connection() as conn:
        filings = _filings(conn, state["plan"]["targets"])
        for want in state["plan"]["figures"][:24]:
            ticker, metric, year = want["ticker"], want["metric"], want["year"]
            end = year_ends(conn, ticker).get(year)
            if metric not in METRICS or end is None:
                continue
            # Take every year from the newest report in play, so that the years are comparable.
            newest = max((y for t, y in filings if t == ticker), default=None)
            fact = None
            if newest is not None:
                fact = get_fact(conn, ticker, metric, end, as_filed_in=filings[ticker, newest])
            fact = fact or get_fact(conn, ticker, metric, end)
            if fact is None:
                continue
            per_share = "/" in fact.unit
            value = float(fact.value) if per_share else float(fact.value) / 1_000_000
            unit = "USD per share" if per_share else f"million {fact.unit}"
            url = conn.execute("SELECT url FROM filings WHERE accession = %s", (fact.accession,)).fetchone()
            text = f"{ticker} {metric} for fiscal {year} (year ended {end}): {value:,.10g} {unit}"
            entry = {
                "kind": "figure",
                "title": f"{ticker} {metric.replace('_', ' ')}, fiscal {year}",
                "text": f"{text}. Reported as {fact.concept}.",
                "value": value,
                "url": url[0] if url else None,
            }
            if entry not in found:
                found.append(entry)
    return {"facts": [{"id": f"F{i}", **f} for i, f in enumerate(found, 1)]}


def _passage(hit: Hit) -> dict:
    return {
        "key": hit.id,
        "kind": hit.kind,
        "title": f"{hit.company}, fiscal {hit.fiscal_year} report, {hit.item}"
        + (f", {hit.heading[:120]}" if hit.heading else ""),
        "text": hit.body,
        "url": hit.url,
        "period": f"{date.fromisoformat(hit.period_end):%B %-d, %Y}",
    }


def _find(conn: psycopg.Connection, state: State, queries: list[str], statements: list) -> list[Hit]:
    filings = list(_filings(conn, state["plan"]["targets"]).values())
    if not filings:
        return []
    each = max(3, 8 // len(filings))
    hits: list[Hit] = []
    for accession in filings:
        for which in statements:
            hits += statement(conn, accession, which)
        hits += search(conn, queries, [accession], each)
    return hits


def find_passages(state: State, runtime: Run) -> dict:
    made = state["plan"]
    queries = [state["question"], *made["searches"][:3]]
    with runtime.context.pool.connection() as conn:
        hits = _find(conn, state, queries, made["statements"])
        if runtime.context.across == "search" and made.get("path"):
            latest = [years[max(years)] for _, years in loaded(conn).values()]
            hits += search(conn, queries, latest, 20)
        links = walk(conn, made["names"], made["path"]) if runtime.context.across == "graph" else []
        shown = {h.id: h for h in passages(conn, [link["passage"] for link in links])}
    numbered = _numbered([], hits)
    for link in links:
        hit = shown[link["passage"]]
        detail = f" ({link['detail']})" if link["detail"] else ""
        text = f'{link["source"]} | {link["relation"]} | {link["target"]}{detail}\nThe report says: "{link["quote"]}"'
        entry = {**_passage(hit), "key": f"link:{link['keys']}", "kind": "text", "text": text}
        numbered.append({"id": f"P{len(numbered) + 1}", **entry})
    known = {t for link in links for t in link["keys"]}
    return {"passages": numbered, "linked": sorted(known)}


def _numbered(old: list[dict], hits: list[Hit]) -> list[dict]:
    passages = list(old)
    seen = {p["key"] for p in old}
    for hit in hits:
        if hit.id not in seen:
            seen.add(hit.id)
            passages.append({"id": f"P{len(passages) + 1}", **_passage(hit)})
    return passages


def _sources(state: State, *extra: str) -> str:
    parts = [f"<question>\n{state['question']}\n</question>"]
    for s in [*state.get("facts", []), *state.get("passages", [])]:
        ended = f' year-ended="{s["period"]}"' if "period" in s else ""
        parts.append(f'<source id="{s["id"]}" from="{s["title"]}"{ended}>\n{s["text"]}\n</source>')
    return "\n\n".join([*parts, *extra])


def check_evidence(state: State, runtime: Run) -> dict:
    errors = state.get("calculation_errors") or []
    problems = "Your last calculations failed. Fix them:\n- " + "\n- ".join(errors) if errors else ""
    system = prompts.ANALYZE.format(problems=problems)
    made = ask_model(runtime, "check evidence", Analysis, system, _sources(state))
    return {"analysis": made.model_dump()}


def search_again(state: State, runtime: Run) -> dict:
    queries = state["analysis"]["searches"][:3] or [state["analysis"]["missing"]]
    with runtime.context.pool.connection() as conn:
        if state.get("linked"):  # also read the companies the links led to
            extra = [{"ticker": t, "years": []} for t in loaded(conn) if t in state["linked"]]
            state = {**state, "plan": {**state["plan"], "targets": [*state["plan"]["targets"], *extra]}}
        hits = _find(conn, state, queries, [])
    return {"passages": _numbered(state["passages"], hits), "rounds": state["rounds"] + 1}


def calculate(state: State, runtime: Run) -> dict:
    sources = {s["id"]: s for s in [*state["facts"], *state["passages"]]}
    done: list[dict] = []
    errors: list[str] = []
    for calc in state["analysis"]["calculations"][:12]:
        values: dict[str, float] = {}
        try:
            for item in calc["inputs"]:
                earlier = next((c for c in done if item["source"] in (c["id"], c["title"])), None)
                if earlier:  # take our own result, not the number the model wrote down
                    values[item["name"]], item["source"] = earlier["value"], earlier["id"]
                    item["value"] = earlier["value"]
                    continue
                source = sources.get(item["source"])
                if source is None:
                    raise CalcError(f"source {item['source']} does not exist")
                printed = [n.value for n in numbers(source["text"])]
                if not any(abs(abs(item["value"]) - p) < 1e-9 for p in printed):
                    raise CalcError(f"{item['value']} is not printed in {item['source']}")
                values[item["name"]] = item["value"]
            value = evaluate(calc["expression"], values)
        except CalcError as error:
            errors.append(f"{calc['label']}: {error}")
            continue
        shown = f"{value:,.{calc['decimals']}f}{'%' if calc['unit'] == '%' else ' ' + calc['unit']}".strip()
        inputs = ", ".join(f"{i['name']} = {i['value']:,.10g} ({i['source']})" for i in calc["inputs"])
        done.append(
            {
                "id": f"C{len(done) + 1}",
                "kind": "calculation",
                "title": calc["label"],
                "text": f"{calc['label']} = {shown}\n{calc['expression']}\n{inputs}",
                "value": value,
                "sources": sorted({i["source"] for i in calc["inputs"]}),
                "url": None,
            }
        )
    return {
        "calculations": done,
        "calculation_errors": errors,
        "calculation_tries": state.get("calculation_tries", 0) + 1,
    }


def draft(state: State, runtime: Run) -> dict:
    problems = state.get("problems") or []
    note = "Your last draft had these problems. Fix them:\n- " + "\n- ".join(problems) if problems else ""
    results = [
        f'<source id="{c["id"]}" from="calculation">\n{c["text"]}\n</source>' for c in state["calculations"]
    ]
    made = ask_model(runtime, "draft", Draft, prompts.DRAFT.format(problems=note), _sources(state, *results))
    return {"draft": made.model_dump(), "drafts": state["drafts"] + 1}


def _support(ids: list[str], sources: dict[str, dict]) -> tuple[list[str], list[float]]:
    """Texts and values behind some source ids. A calculation also brings the sources of its inputs."""
    wanted = set(ids)
    for key in ids:
        wanted |= set(sources[key].get("sources", [])) if key in sources else set()
    picked = [sources[k] for k in wanted if k in sources]
    texts = [f"{s['title']} {s.get('period', '')}\n{s['text']}" for s in picked]
    return texts, [s["value"] for s in picked if "value" in s]


def verify(state: State, runtime: Run) -> dict:
    """Every cited id must exist and every number must come from the cited sources. No model involved."""
    made = state["draft"]
    sources = {s["id"]: s for s in [*state["facts"], *state["passages"], *state["calculations"]]}
    if not made["found"]:
        return {"problems": [], "result": _refusal(made["answer"], "not_found")}
    problems: list[str] = []
    good: list[dict] = []
    for claim in made["claims"]:
        claim = {**claim, "sources": [s.strip("[]() ") for s in claim["sources"]]}
        wrong = [s for s in claim["sources"] if s not in sources]
        texts, values = _support(claim["sources"], sources)
        loose = unsupported(claim["text"], texts, values, state["question"])
        if not claim["sources"]:
            problems.append(f'No source for: "{claim["text"]}"')
        elif wrong:
            problems.append(f"These source ids do not exist: {', '.join(wrong)}")
        elif loose:
            problems.append(f'{", ".join(loose)} is not in {", ".join(claim["sources"])}: "{claim["text"]}"')
        else:
            good.append(claim)
    headline = " ".join(filter(None, [made["answer"], made["value"]]))

    def missing() -> tuple[list[str], list[str]]:
        ids = list(dict.fromkeys(s for c in good for s in c["sources"]))
        return ids, unsupported(headline, *_support(ids, sources), state["question"])

    cited, loose = missing()
    for calc in state["calculations"]:  # a result used in the answer but left out of the claims
        if loose and calc["id"] not in cited:
            if len(unsupported(headline, *_support([*cited, calc["id"]], sources), state["question"])) < len(
                loose
            ):
                good.append({"text": calc["text"].split("\n")[0], "sources": [calc["id"]]})
                cited, loose = missing()
    if loose:
        problems.append(f"The answer uses {', '.join(loose)}, which no claim supports")
    if not good:
        problems.append("The answer has no supported claims")
    if problems and state["drafts"] < MAX_DRAFTS and runtime.context.usage.calls < MAX_CALLS:
        return {"problems": problems}
    if loose or not good:
        text = (
            "The sources were found, but the answer could not be verified against them, so it is not shown."
        )
        return {"problems": problems, "result": _refusal(text, "not_verified")}
    used = set(cited) | {s for c in cited for s in sources[c].get("sources", [])}
    result = {
        "status": "answered",
        "answer": made["answer"],
        "value": made["value"],
        "claims": good,
        "sources": [{k: v for k, v in s.items() if k != "key"} for i, s in sources.items() if i in used],
        "dropped_claims": len(made["claims"]) - len(good),
    }
    return {"problems": problems, "result": result}


def _refusal(text: str, status: str) -> dict:
    return {"status": status, "answer": text, "value": None, "claims": [], "sources": [], "dropped_claims": 0}


# --- routes ------------------------------------------------------------------------------------------


def after_guard(state: State) -> Literal["plan", "__end__"]:
    return "__end__" if state.get("result") else "plan"


def after_plan(state: State) -> list[str] | str:
    if state.get("result"):
        return END
    if state["plan"]["status"] == "clarify":
        return "ask_user"
    return ["look_up_figures", "find_passages"]


def after_check(state: State, runtime: Run) -> Literal["search_again", "calculate"]:
    room = runtime.context.usage.calls < MAX_CALLS - 2
    if not state["analysis"]["enough"] and state["rounds"] < MAX_SEARCH_ROUNDS and room:
        return "search_again"
    return "calculate"


def after_calculate(state: State, runtime: Run) -> Literal["fix_calculation", "draft"]:
    first_failure = state["calculation_errors"] and state["calculation_tries"] == 1
    return "fix_calculation" if first_failure and runtime.context.usage.calls < MAX_CALLS - 3 else "draft"


def after_verify(state: State) -> Literal["draft", "__end__"]:
    return "__end__" if state.get("result") else "draft"


def build(checkpointer: Any = None) -> Any:
    graph = StateGraph(State, context_schema=Context)
    for node in (
        guard, plan, ask_user, look_up_figures, find_passages, check_evidence, search_again, calculate, draft,
        verify,
    ):  # fmt: skip
        graph.add_node(node.__name__, traced(node.__name__, node))
    graph.add_edge(START, "guard")
    graph.add_conditional_edges("guard", after_guard)
    graph.add_conditional_edges("plan", after_plan, ["ask_user", "look_up_figures", "find_passages", END])
    graph.add_edge("ask_user", "plan")
    graph.add_edge(["look_up_figures", "find_passages"], "check_evidence")
    graph.add_conditional_edges("check_evidence", after_check)
    graph.add_edge("search_again", "check_evidence")
    graph.add_conditional_edges(
        "calculate", after_calculate, {"fix_calculation": "check_evidence", "draft": "draft"}
    )
    graph.add_edge("draft", "verify")
    graph.add_conditional_edges("verify", after_verify)
    return graph.compile(checkpointer=checkpointer)


def usage_dict(usage: Usage, model: str) -> dict:
    return {**asdict(usage), "cost": round(usage.cost(model), 6)}
