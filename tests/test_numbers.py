import pytest

from tenk.engine.calc import CalcError, evaluate
from tenk.engine.numbers import numbers, unsupported


def test_formulas():
    assert evaluate("(a - b) / b * 100", {"a": 1200, "b": 1000}) == 20
    assert evaluate("avg(a, b) * 365", {"a": 1, "b": 3}) == 730
    assert evaluate("(-a) ** 2", {"a": 3}) == 9


@pytest.mark.parametrize("bad", [
    "a / 0", "1577 + a", "__import__('os')", "a.real", "b", "a ** 999", "(1).__class__", "avg()", "[a][0]", "a if a else a",
])  # fmt: skip
def test_formulas_that_must_fail(bad):
    with pytest.raises(CalcError):
        evaluate(bad, {"a": 5})


def test_numbers_are_read_with_their_marks():
    found = numbers("Sales were $1,577.5 million, up 3.2%, on 12 items (45).")
    assert [(n.value, n.marked) for n in found] == [(1577.5, True), (3.2, True), (12, False), (45, False)]


@pytest.mark.parametrize("text", [
    "Net loss was $4,935 million", "a loss of 4.9 billion", "about $4.94 billion", "3 segments", "in fiscal 2022",
])  # fmt: skip
def test_supported(text):
    assert unsupported(text, ["2022 | Net loss | ($4,935)"], [], "") == []


@pytest.mark.parametrize("text", ["$4,936 million", "5.1 billion", "12.5%", "$7", "in fiscal 2019"])
def test_not_supported(text):
    assert unsupported(text, ["2022 | Net loss | ($4,935)"], [], "") != []


def test_a_year_is_found_inside_a_label():
    assert unsupported("in fiscal 2022", ["FY2022 report"], [], "") == []
