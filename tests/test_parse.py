from tenk.ingest.parse import parse, table_rows
from tenk.ingest.split import TABLE_MAX, TARGET, split

BOLD = '<span style="font-weight:700">{}</span>'


def doc(*parts: str) -> bytes:
    return f"<html><body>{''.join(parts)}</body></html>".encode()


def row(*cells: str) -> str:
    return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"


INCOME = (
    "<table>"
    + row("(In millions)", "", "2022", "", "", "2021", "")
    + row("Net revenue", "$", "23,601", "", "$", "16,434", "")
    + row("Interest expense", "", "(88", ")", "", "(34", ")")
    + "</table>"
)


def rows_of(table: str) -> list[list[str]]:
    from lxml import html

    return table_rows(html.fromstring(table))


def test_signs_are_joined_to_their_number():
    assert rows_of(INCOME)[1:] == [
        ["Net revenue", "$23,601", "$16,434"],
        ["Interest expense", "(88)", "(34)"],
    ]


def test_an_empty_cell_keeps_later_figures_in_their_year():
    table = (
        "<table>"
        + row("Year", "2022", "2021", "2020")
        + row("Sales", "5", "6", "7")
        + row("Acquisitions", "", "(6)", "")
        + "</table>"
    )
    assert rows_of(table)[2] == ["Acquisitions", "(blank)", "(6)", "(blank)"]


def test_items_page_numbers_and_hidden_text():
    blocks = parse(
        doc(
            '<div style="display:none">secret</div>',
            "<div>" + BOLD.format("Item 1. Business") + "</div>",
            "<div>We make chips.</div>",
            "<div>41</div><hr/>",
            "<div>Table of Contents</div>",
            "<div>" + BOLD.format("ITEM 1A. RISK FACTORS") + "</div>",
            "<div>Demand may fall.</div>",
        )
    )
    assert [(b.item, b.text) for b in blocks] == [
        ("Item 1", "Item 1. Business"),
        ("Item 1", "We make chips."),
        ("Item 1A", "ITEM 1A. RISK FACTORS"),
        ("Item 1A", "Demand may fall."),
    ]


def test_a_mention_of_an_item_does_not_start_a_section():
    blocks = parse(doc("<div>Item 1A of this report describes our risks.</div>"))
    assert blocks[0].item == "Cover"


def test_passages_never_cross_items_and_respect_the_size_limit():
    long = "This sentence is repeated to fill space. " * 200
    passages = split(
        parse(
            doc(
                "<div>" + BOLD.format("Item 1. Business") + "</div>",
                f"<div>{long}</div>",
                "<div>" + BOLD.format("Item 2. Properties") + "</div>",
                "<div>We rent offices.</div>",
            )
        )
    )
    assert max(len(p.body) for p in passages) <= TARGET
    assert "".join(p.body for p in passages).count("repeated") == 200
    assert not any("Properties" in p.body and "repeated" in p.body for p in passages)


def test_a_long_table_repeats_its_caption_and_header():
    body = "".join(row(f"Line number {i}", "1,000", "2,000") for i in range(200))
    table = "<table>" + row("(In millions)", "2022", "2021") + body + "</table>"
    passages = split(parse(doc("<div>Debt was as follows:</div>", table)))
    assert len(passages) > 1
    for p in passages:
        assert p.body.startswith("Debt was as follows:\n(In millions) | 2022 | 2021\n")
        assert len(p.body) <= TABLE_MAX + 100
