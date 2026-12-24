const view = document.getElementById("view");
const el = (tag, props = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, "");
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((c) => c != null && c !== false));
  return node;
};
const show = (...nodes) => view.replaceChildren(...nodes);

async function get(path) {
  const response = await fetch(path);
  const body = await response.json();
  if (!response.ok) throw new Error(body.message ?? "The server refused the request.");
  return body;
}

// --- Model and key -------------------------------------------------------------------------------
const KEY = "tenk-key-";
const model = document.getElementById("model");
const keyInput = document.getElementById("key");
const panel = document.getElementById("key-panel");
const keyButton = document.getElementById("key-button");
let setup;

const chosen = () => setup.models.find((m) => m.id === model.value);
const savedKey = () => sessionStorage.getItem(KEY + chosen().provider) ?? "";
const hasKey = () => Boolean(savedKey()) || chosen().key_in_env;

function drawKey() {
  const { provider, key_in_env } = chosen();
  keyInput.value = savedKey();
  document.getElementById("key-note").textContent = key_in_env && !savedKey()
    ? "Using the key from your .env file. A key pasted here is used first."
    : `Your ${provider === "google" ? "Google Gemini" : "Anthropic"} key stays in this tab and is forgotten when you close it. It is sent with each question and never saved. A separate key with a low spending limit is a good idea.`;
}
function openKey(open) {
  panel.hidden = !open;
  keyButton.setAttribute("aria-expanded", String(open));
  if (open) keyInput.focus();
}
keyButton.addEventListener("click", () => openKey(panel.hidden));
model.addEventListener("change", () => { sessionStorage.setItem("tenk-model", model.value); drawKey(); });
keyInput.addEventListener("input", () => {
  const value = keyInput.value.trim();
  if (value) sessionStorage.setItem(KEY + chosen().provider, value);
  else sessionStorage.removeItem(KEY + chosen().provider);
});

// --- Asking --------------------------------------------------------------------------------------
const STEPS = {
  guard: "Check the question", plan: "Plan", ask_user: "Your reply", look_up_figures: "Look up figures",
  find_passages: "Search the reports", check_evidence: "Check the evidence", search_again: "Search again",
  calculate: "Calculate", draft: "Write the answer", verify: "Check every number",
};

async function stream(path, body, onEvent) {
  const headers = { "Content-Type": "application/json" };
  if (savedKey()) headers["X-Model-Key"] = savedKey();
  const response = await fetch(path, { method: "POST", headers, body: JSON.stringify(body) });
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(problem.message ?? "The question could not be sent.");
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    const parts = (rest + value).split("\n\n");
    rest = parts.pop();
    for (const part of parts) onEvent(JSON.parse(part.slice(6)));
  }
}

function askForm(text = "") {
  const box = el("textarea", { name: "question", rows: 2, maxlength: 1500, required: true, "aria-label": "Your question", placeholder: "How did Boeing's gross margin change in fiscal 2022?" });
  box.value = text;
  const form = el("form", { class: "ask" }, box, el("button", { class: "main-button" }, "Ask"));
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  form.addEventListener("submit", (e) => { e.preventDefault(); if (box.value.trim()) ask(box.value.trim()); });
  return form;
}

let current = 0;
async function ask(question, reply) {
  const turn = ++current;
  if (!hasKey()) {
    openKey(true);
    return home(question, `Asking needs a key for ${chosen().label}. Paste one above, or open a recorded answer below.`);
  }
  const steps = el("ol", { class: "steps", "aria-live": "polite" }, el("li", { class: "now" }, el("b", {}, "Working")));
  const sheet = el("section", { class: "sheet" }, el("p", { class: "asked" }, question), steps);
  show(el("div", { class: "answer-page" }, sheet));
  const fail = (message) => sheet.append(el("p", { class: "error", role: "alert" }, message), el("p", {}, el("button", { class: "plain", type: "button", onclick: () => ask(question) }, "Ask again")));
  const onEvent = (event) => {
    if (turn !== current) return;
    if (event.type === "step") {
      steps.lastChild.before(el("li", {}, el("b", {}, STEPS[event.node] ?? event.node), event.note));
    } else {
      if (event.type !== "started") steps.lastChild.remove();
      if (event.type === "result") location.hash = `#/answer/${event.id}`;
      if (event.type === "error") fail(event.message);
      if (event.type === "ask") {
        const box = el("input", { name: "reply", maxlength: 300, required: true, "aria-label": "Your reply" });
        const form = el("form", { class: "ask" }, box, el("button", { class: "main-button" }, "Reply"));
        form.addEventListener("submit", (e) => { e.preventDefault(); ask(question, { id: event.id, text: box.value.trim() }); });
        sheet.append(el("p", { class: "reply quiet" }, event.question), form);
        box.focus();
      }
    }
  };
  try {
    if (reply) await stream(`/api/ask/${reply.id}/reply`, { text: reply.text }, onEvent);
    else await stream("/api/ask", { question, model: model.value }, onEvent);
  } catch (error) {
    if (turn === current) { steps.lastChild?.remove(); fail(error.message); }
  }
}

// --- Showing an answer ---------------------------------------------------------------------------
const digits = (text) => (text.match(/\d[\d,]*(?:\.\d+)?/g) ?? []).filter((d) => !/^(19|20)\d\d$/.test(d));

function marked(text, wanted) {
  return text.split(/(\d[\d,]*(?:\.\d+)?)/).map((part, i) => (i % 2 && wanted.has(part) ? el("mark", {}, part) : part));
}

function secLink(source) {
  const line = source.text.split("\n").find((l) => l.length > 20 && !l.includes("|")) ?? "";
  const words = line.split(" ").slice(0, 8).join(" ");
  return source.kind !== "figure" && words ? `${source.url}#:~:text=${encodeURIComponent(words)}` : source.url;
}

function sourceBody(source, wanted) {
  if (source.kind === "calculation") return el("p", { class: "formula" }, marked(source.text, wanted));
  if (source.kind !== "table") return el("p", { class: "body" }, marked(source.text, wanted));
  const rows = source.text.split("\n").map((line) => line.split(" | "));
  const width = Math.max(...rows.map((r) => r.length));
  return el("div", { class: "scroll", tabindex: 0 }, el("table", {}, el("tbody", {}, rows.map((cells) =>
    cells.length === 1
      ? el("tr", { class: "text" }, el("td", { colspan: width }, marked(cells[0], wanted)))
      : el("tr", {}, Array.from({ length: width }, (_, i) => {
          const at = i - (width - cells.length);
          const text = i === 0 ? cells[0] : at > 0 ? cells[at] : "";
          return el("td", {}, marked(text === "(blank)" ? "" : text, wanted));
        }))))));
}

function answerPage(run) {
  const order = [...new Set(run.claims?.flatMap((c) => c.sources) ?? [])];
  for (const s of run.sources ?? []) if (!order.includes(s.id)) order.push(s.id);
  const byId = Object.fromEntries((run.sources ?? []).map((s) => [s.id, s]));
  const side = el("div", {});
  const buttons = [];
  const open = (id, claim, button) => {
    const source = byId[id];
    for (const b of buttons) b.setAttribute("aria-pressed", String(b === button));
    side.replaceChildren(el("section", { class: "sheet source", "aria-label": "Source" },
      el("h2", {}, source.title),
      el("p", { class: "where" }, source.url
        ? el("a", { href: secLink(source), target: "_blank", rel: "noreferrer" }, "Open the filing on SEC.gov")
        : "Computed by code from the figures below"),
      sourceBody(source, new Set(digits(claim))),
      (source.sources ?? []).filter((s) => byId[s]).map((s) => el("section", { class: "input" }, el("h2", {}, byId[s].title),
        el("p", { class: "where" }, el("a", { href: secLink(byId[s]), target: "_blank", rel: "noreferrer" }, "Open the filing on SEC.gov")),
        sourceBody(byId[s], new Set(digits(source.text)))))));
  };
  const claims = (run.claims ?? []).map((claim) => el("li", {}, claim.text, claim.sources.map((id) => {
    const button = el("button", { class: "note", type: "button", "aria-pressed": "false", "aria-label": `Show source ${order.indexOf(id) + 1}` }, String(order.indexOf(id) + 1));
    button.addEventListener("click", () => { open(id, claim.text, button); if (matchMedia("(max-width: 62rem)").matches) side.scrollIntoView({ block: "start" }); });
    buttons.push(button);
    return button;
  })));
  const sheet = el("section", { class: "sheet" },
    el("p", { class: "asked" }, run.question),
    el("h1", { class: run.status === "answered" ? "reply" : "reply quiet" }, run.answer ?? "This question did not finish."),
    claims.length > 0 && el("ul", { class: "claims" }, claims),
    how(run));
  show(el("div", { class: "answer-page" }, sheet, side), askForm());
  if (buttons.length) open(run.claims[0].sources[0], run.claims[0].text, buttons[0]);
  view.focus({ preventScroll: true });
}

function how(run) {
  const spans = (run.spans ?? []).filter((s) => s.name !== "question");
  if (!spans.length) return null;
  const end = Math.max(...spans.map((s) => s.at + s.ms));
  const { usage } = run;
  return el("details", { class: "how" }, el("summary", {}, "How this was answered"),
    el("div", { class: "spans" }, spans.map((s) => {
      const isModel = s.name.startsWith("model:");
      const bar = el("div", { class: "bar" });
      bar.style.left = `${(100 * s.at) / end}%`;
      bar.style.width = `${(100 * s.ms) / end}%`;
      const tokens = isModel ? `${s.attributes["tokens.input"] ?? 0} tokens in, ${s.attributes["tokens.output"] ?? 0} out` : "";
      return el("div", { class: isModel ? "span model" : "span", title: tokens },
        el("span", {}, isModel ? "Model call" : STEPS[s.name] ?? s.name), el("div", { class: "track" }, bar),
        el("span", {}, s.ms < 1000 ? `${Math.round(s.ms)} ms` : `${(s.ms / 1000).toFixed(1)} s`));
    })),
    el("p", { class: "totals" }, `${run.model}, ${usage.calls} model calls, ${(usage.input_tokens + usage.output_tokens).toLocaleString("en")} tokens, about $${usage.cost.toFixed(4)}`));
}

// --- Pages ---------------------------------------------------------------------------------------
async function home(text = "", problem = "") {
  const [examples, runs] = await Promise.all([get("/api/examples"), get("/api/runs")]);
  const list = (rows) => el("ul", { class: "questions" }, rows);
  show(
    el("section", { class: "intro" }, el("h1", {}, "Ask an annual report. Check the answer."),
      el("p", {}, "Every figure links to the page of the filing it came from. If the reports do not say, Tenk tells you.")),
    askForm(text),
    problem && el("p", { class: "error", role: "alert" }, problem),
    el("div", { class: "lists" },
      examples.length > 0 && el("section", {}, el("h2", {}, "Recorded answers, no key needed"),
        list(examples.map((e, i) => el("li", {}, el("a", { href: `#/example/${i}` }, e.question))))),
      runs.length > 0 && el("section", {}, el("h2", {}, "Your recent questions"),
        list(runs.slice(0, 8).filter((r) => r.status !== "needs_reply").map((r) => el("li", {}, el("a", { href: `#/answer/${r.id}` }, r.question)))))));
}

function select(name, label, options) {
  return el("label", {}, label, el("select", { name }, options.map(([value, text]) => el("option", { value }, text))));
}
const companyOptions = () => setup.companies.map((c) => [c.ticker, c.name]);

function figures() {
  const years = Array.from({ length: 13 }, (_, i) => 2026 - i);
  const out = el("div", { class: "figure-result", "aria-live": "polite" });
  const form = el("form", { class: "tool-form" }, select("ticker", "Company", companyOptions()),
    select("metric", "Figure", setup.metrics.map((m) => [m, m.replaceAll("_", " ")])),
    select("year", "Fiscal year", years.map((y) => [y, y])), el("button", { class: "main-button" }, "Look up"));
  form.elements.year.value = 2025;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const f = await get(`/api/facts?${new URLSearchParams(new FormData(form))}`);
      const money = f.unit === "USD";
      const say = (v) => (money ? `$${(v / 1e6).toLocaleString("en")} million` : `${v.toLocaleString("en")} ${f.unit.replace("/shares", " per share")}`);
      out.replaceChildren(el("strong", {}, say(f.value)), el("p", {}, `Year ended ${f.period_end}. Reported as ${f.concept}.`),
        f.earlier_values.length > 0 && el("p", {}, `Restated. Earlier filings said ${f.earlier_values.map(say).join(", ")}.`));
    } catch (error) { out.replaceChildren(el("p", {}, error.message)); }
  });
  show(el("section", { class: "intro" }, el("h1", {}, "Look up a reported figure"), el("p", {}, "Straight from the structured data companies file with their reports. No model involved.")), form, out);
}

function searchPage() {
  const out = el("div", { class: "results", "aria-live": "polite" });
  const form = el("form", { class: "tool-form" },
    el("label", { class: "wide" }, "Words or a question", el("input", { name: "q", required: true, maxlength: 500 })),
    select("ticker", "Company", [["", "All companies"], ...companyOptions()]), el("button", { class: "main-button" }, "Search"));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const query = new URLSearchParams([...new FormData(form)].filter(([, v]) => v));
    try {
      const hits = await get(`/api/search?${query}`);
      out.replaceChildren(...(hits.length ? hits.map((h) => el("section", { class: "sheet" },
        el("h2", {}, `${h.company}, fiscal ${h.fiscal_year}, ${h.item}${h.heading ? `, ${h.heading}` : ""}`),
        el("p", { class: "where" }, el("a", { href: secLink({ ...h, text: h.body }), target: "_blank", rel: "noreferrer" }, "Open the filing on SEC.gov")),
        sourceBody({ kind: h.kind, text: h.body }, new Set()))) : [el("p", {}, "Nothing found. Try other words.")]));
    } catch (error) { out.replaceChildren(el("p", { class: "error" }, error.message)); }
  });
  show(el("section", { class: "intro" }, el("h1", {}, "Search the reports"), el("p", {}, "Meaning and exact words together. No model involved.")), form, out);
}

async function route() {
  const [, page = "", id] = location.hash.split("/");
  for (const link of document.querySelectorAll(".top nav a")) {
    const at = link.getAttribute("href").slice(2);
    if (at === page || (at === "" && ["answer", "example"].includes(page))) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  try {
    if (page === "answer") answerPage(await get(`/api/runs/${id}`));
    else if (page === "example") answerPage((await get("/api/examples"))[Number(id)]);
    else if (page === "figures") figures();
    else if (page === "search") searchPage();
    else await home();
  } catch (error) {
    show(el("p", { class: "error", role: "alert" }, error.message), el("p", {}, el("a", { href: "#/" }, "Back to the start")));
  }
}

async function start() {
  try { setup = await get("/api/setup"); } catch {
    return show(el("p", { class: "error" }, "The server is not answering. Check that it is running, then reload."));
  }
  model.append(...setup.models.map((m) => el("option", { value: m.id }, m.label)));
  const before = sessionStorage.getItem("tenk-model");
  if (setup.models.some((m) => m.id === before)) model.value = before;
  drawKey();
  const reports = setup.companies.reduce((n, c) => n + c.years.length, 0);
  document.getElementById("loaded").textContent = reports
    ? `${reports} annual reports from ${setup.companies.length} companies loaded`
    : "No reports are loaded yet. Run: tenk ingest";
  addEventListener("hashchange", () => { current++; route(); });
  route();
}
start();
