from datetime import date

from tenk.facts.load import annual_facts


def entry(**changes):
    base = {
        "start": "2022-01-01",
        "end": "2022-12-31",
        "val": 5,
        "accn": "a",
        "fy": 2023,
        "form": "10-K",
        "filed": "2024-02-01",
    }
    return {**base, **changes}


def load(*entries):
    return annual_facts({"cik": 1, "facts": {"us-gaap": {"Revenues": {"units": {"USD": list(entries)}}}}})


def test_the_period_comes_from_the_dates_and_not_from_fy():
    assert load(entry())[0][3:5] == (date(2022, 1, 1), date(2022, 12, 31))


def test_quarters_and_other_forms_are_left_out():
    assert load(entry(start="2022-10-01"), entry(form="10-Q")) == []


def test_52_and_53_week_years_are_kept():
    assert len(load(entry(start="2021-12-26"), entry(start="2021-12-27", accn="b"))) == 2


def test_a_restated_value_is_kept_next_to_the_original():
    assert [r[5] for r in load(entry(), entry(val=6, accn="b"))] == [5, 6]
