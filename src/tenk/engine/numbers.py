"""Finds the numbers in a text and checks that each one comes from a source."""

import re
from dataclasses import dataclass

FOUND = re.compile(r"(?<![\w.])[$\u20ac]?\(?-?[$\u20ac]?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?!\w*[-/]\d)")
SCALES = (1.0, 1e3, 1e6, 1e9, 1e-3, 1e-6, 1e-9)


@dataclass(frozen=True)
class Number:
    text: str
    value: float
    decimals: int
    marked: bool  # carries a currency or percent sign


def numbers(text: str) -> list[Number]:
    found = []
    for m in FOUND.finditer(text):
        fraction = m.group(2) or ""
        after = text[m.end() : m.end() + 9].lower()
        marked = bool(re.search(r"[$\u20ac]", m.group(0))) or bool(re.match(r"\)?\s?(%|percent)", after))
        found.append(
            Number(
                m.group(0), float(m.group(1).replace(",", "") + fraction), max(0, len(fraction) - 1), marked
            )
        )
    return found


def matches(number: Number, value: float) -> bool:
    """True if the number is this value, rounded or in thousands, millions or billions. Signs are ignored:
    text says "a loss of 3" where a table prints (3)."""
    size = abs(value)
    for scale in SCALES:
        if scale != 1 and number.value * 10**number.decimals < 10:
            continue  # one digit fits almost anything once scaled
        if abs(size * scale - number.value) <= 0.5000001 * 10**-number.decimals:
            return True
    return False


YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


def unsupported(text: str, sources: list[str], values: list[float], question: str) -> list[str]:
    """Numbers in the text that appear in no source, no calculation and not in the question."""
    known = [n.value for s in [*sources, question] for n in numbers(s)] + values
    years = {y for s in [*sources, question] for y in YEAR.findall(s)}  # also finds the year in "FY2022"
    missing = []
    for n in numbers(text):
        if n.text in years:
            continue
        small_count = not n.marked and n.decimals == 0 and n.value <= 10
        if not small_count and not any(matches(n, k) for k in known):
            missing.append(n.text)
    return missing
