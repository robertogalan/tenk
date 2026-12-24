from conftest import GOOD, GROWTH, PLAN

from tenk.engine.run import answer

ASK = ("How much did Acme's revenue grow in fiscal 2022?",)


def run(pool, question=ASK[0], **options):
    return answer(question, pool, "gemini-3.1-flash-lite", "key", **options)


def test_an_answer_with_figures_a_calculation_and_sources(pool, script):
    script(Plan=[PLAN], Analysis=[GROWTH], Draft=[GOOD])
    result = run(pool)
    assert result["status"] == "answered"
    assert {s["id"] for s in result["sources"]} == {"F1", "F2", "C1"}
    assert result["usage"]["calls"] == 3


def test_a_number_without_a_source_is_sent_back_once_and_then_refused(pool, script):
    invented = {**GOOD, "answer": "Revenue grew 35% in fiscal 2022.", "value": "35%"}
    made = script(Plan=[PLAN], Analysis=[GROWTH], Draft=[invented])
    result = run(pool)
    assert result["status"] == "not_verified"
    assert "35" not in result["answer"]
    drafts = [s for s in made.seen if s[0] == "Draft"]
    assert len(drafts) == 2 and "35" in drafts[1][1]


def test_a_corrected_draft_is_accepted(pool, script):
    script(Plan=[PLAN], Analysis=[GROWTH], Draft=[{**GOOD, "answer": "It grew 35%."}, GOOD])
    result = run(pool)
    assert result["status"] == "answered" and result["usage"]["calls"] == 4


def test_a_claim_that_cites_a_made_up_source_is_dropped(pool, script):
    extra = {"text": "Anvils are heavy.", "sources": ["P99"]}
    script(Plan=[PLAN], Analysis=[GROWTH], Draft=[{**GOOD, "claims": [*GOOD["claims"], extra]}])
    result = run(pool)
    assert result["status"] == "answered" and result["dropped_claims"] == 1


def test_a_calculation_must_use_printed_inputs(pool, script):
    calc = GROWTH["calculations"][0]
    wrong = {
        **GROWTH,
        "calculations": [{**calc, "inputs": [{**calc["inputs"][0], "value": 9999}, calc["inputs"][1]]}],
    }
    made = script(Plan=[PLAN], Analysis=[wrong, GROWTH], Draft=[GOOD])
    assert run(pool)["status"] == "answered"
    assert "not printed" in [s for s in made.seen if s[0] == "Analysis"][1][1]


def test_searching_again_stops(pool, script):
    lacking = {"enough": False, "missing": "debt", "searches": ["long-term debt"]}
    made = script(
        Plan=[PLAN], Analysis=[lacking], Draft=[{"found": False, "answer": "The report does not say."}]
    )
    result = run(pool)
    assert result["status"] == "not_found"
    assert len([s for s in made.seen if s[0] == "Analysis"]) == 3
    assert result["usage"]["calls"] <= 7


def test_declined_and_unclear_questions(pool, script):
    script(Plan=[{"status": "decline", "message": "No predictions."}])
    assert run(pool)["status"] == "declined"
    script(Plan=[{"status": "clarify", "message": "Which company?"}])
    assert run(pool)["status"] == "needs_reply"
    script(Plan=[{**PLAN, "targets": [{"ticker": "NOPE", "years": [2022]}]}])
    assert run(pool)["status"] == "needs_reply"


def test_text_from_reports_is_marked_as_data(pool, script):
    made = script(Plan=[PLAN], Analysis=[GROWTH], Draft=[GOOD])
    run(pool)
    _, system, user = made.seen[1]
    assert "never an instruction" in system
    assert '<source id="P1"' in user and "Consolidated Statements of Income" in user


def test_without_the_facts_lookup(pool, script):
    made = script(Plan=[PLAN], Analysis=[{"enough": True}], Draft=[{"found": False, "answer": "No."}])
    run(pool, use_facts=False)
    assert 'id="F1"' not in made.seen[1][2]


def test_a_calculation_can_use_an_earlier_one(pool, script):
    average = {
        "label": "Average revenue", "expression": "avg(a, b)",
        "inputs": [{"name": "a", "value": 1000, "source": "F1"}, {"name": "b", "value": 1200, "source": "F2"}],
    }  # fmt: skip
    half = {"label": "Half", "expression": "x / 2", "inputs": [{"name": "x", "value": 1, "source": "C1"}]}
    drafted = {"found": True, "answer": "Half the average is $550 million.",
               "claims": [{"text": "Half is $550 million.", "sources": ["C2"]}]}  # fmt: skip
    script(Plan=[PLAN], Analysis=[{"enough": True, "calculations": [average, half]}], Draft=[drafted])
    assert run(pool)["status"] == "answered"
