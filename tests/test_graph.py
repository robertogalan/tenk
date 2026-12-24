import pytest
from conftest import GOOD, GROWTH, PLAN

from tenk.engine.run import answer
from tenk.graph_links import TABLE, build, key, walk

PASSAGE = "0000000001-23-000001:0"
ROWS = [
    ("Acme", "customer", "Coyote Inc.", "ACME", "coyote"),
    ("Coyote Inc.", "auditor", "Deloitte & Touche LLP", "coyote", "deloitte touche"),
    ("Acme", "auditor", "KPMG LLP", "ACME", "kpmg"),
]


@pytest.fixture
def links(pool):
    with pool.connection() as conn:
        conn.execute(TABLE)
        conn.execute("DELETE FROM links")
        for source, relation, target, a, b in ROWS:
            conn.execute(
                "INSERT INTO links VALUES (%s, %s, %s, %s, '41%%', 'Coyote', %s, %s)",
                (PASSAGE, source, relation, target, a, b),
            )
    return pool


def ends(found):
    return [(f["source"], f["target"]) for f in found]


def test_walk_follows_the_relations_in_order(links):
    with links.connection() as conn:
        two = walk(conn, ["Acme"], ["customer", "auditor"])
        assert ends(two) == [("Acme", "Coyote Inc."), ("Coyote Inc.", "Deloitte & Touche LLP")]
        assert ends(walk(conn, ["KPMG"], ["auditor"])) == [("Acme", "KPMG LLP")]
        assert len(walk(conn, ["Deloitte"], ["auditor"])) == 1  # part of a firm's name is enough
        assert walk(conn, ["Nobody"], ["auditor"]) == []
        assert walk(conn, [], ["customer"]) == []  # without names, the last step must be a loaded company


def test_names_become_tickers():
    companies = {"BA": "Boeing", "KO": "Coca-Cola"}
    assert key("The Boeing Company", companies) == "BA"
    assert key("The Coca-Cola Company", companies) == "KO"
    assert key("BA", companies) == "BA"
    assert key("Nestl\u00e9 S.A.", companies) == "nestle"


def test_a_link_must_quote_its_passage(pool, script):
    link = {"passage": "0", "source": "Acme", "relation": "customer", "target": "Coyote Inc."}
    script(
        Links=[
            {"links": [{**link, "quote": "largest customer is Coyote Inc."}, {**link, "quote": "invented"}]}
        ]
    )
    with pool.connection() as conn:
        assert build(conn, "gemini-3.1-flash-lite", "key")[0] == 1


def test_the_engine_uses_links_only_when_asked(links, script):
    made = script(AcrossPlan=[{**PLAN, "names": ["Acme"], "path": ["customer"]}], Plan=[PLAN],
                  Analysis=[GROWTH], Draft=[GOOD])  # fmt: skip
    for across in ("graph", "search", "off"):
        assert (
            answer("How much?", links, "gemini-3.1-flash-lite", "key", across=across)["status"] == "answered"
        )
    shown = ["Acme | customer | Coyote Inc." in s[2] for s in made.seen if s[0] == "Analysis"]
    assert shown == [True, False, False]
