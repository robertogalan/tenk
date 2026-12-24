"""Grades an answer against the reference: by code when it is one number, by a model otherwise."""

import re

from pydantic import BaseModel, SecretStr

from tenk.engine.models import Model, Usage
from tenk.engine.numbers import numbers

PROMPT = """You grade an answer to a question about a company's annual report against a reference answer.

correct is true when the answer reaches the same conclusion as the reference:
- Figures match after rounding (within about 1%) and in any unit: $1.6 billion equals $1,577 million at that rounding.
- For yes or no questions the yes or no matches, and the main reason does not contradict the reference.
- For lists, the main items of the reference are there. Extra correct detail is fine.
- Different wording is fine. A refusal or "not found" is wrong unless the reference says the same.
Judge only against the reference and not against your own knowledge. Give the reason in one sentence."""


class Grade(BaseModel):
    reason: str
    correct: bool


def plain_number(reference: str) -> float | None:
    text = reference.strip()
    if not re.fullmatch(r"-?\$?\s?-?[\d,]+(\.\d+)?\s?%?", text):
        return None
    return numbers(text)[0].value


def same_number(reference: str, value: str | None) -> bool:
    """The answer's single figure equals the reference, rounded or in another scale, with the same sign."""
    want = plain_number(reference)
    got = numbers(value or "")
    if want is None or len(got) != 1:
        return False
    if (reference.strip().lstrip("$").startswith("-")) != bool(re.search(r"^\W*[-(\u2212]", value or "")):
        return False
    scale = 1000 if "billion" in (value or "").lower() else 1
    found = got[0].value * scale
    return abs(found - want) <= max(0.005 * want, 0.5 * 10 ** -min(got[0].decimals, 2) if scale == 1 else 0)


def grade(question: str, reference: str, result: dict, judge: Model) -> tuple[bool, str, Usage]:
    if result["status"] == "answered" and same_number(reference, result["value"]):
        return True, "same number", Usage()
    text = result["answer"] + (f"\nFigure: {result['value']}" if result["value"] else "")
    text += "".join(f"\n- {c['text']}" for c in result["claims"])
    user = f"<question>\n{question}\n</question>\n<reference>\n{reference}\n</reference>\n<answer>\n{text}\n</answer>"
    made, usage = judge.ask(Grade, PROMPT, user)
    return made.correct, made.reason, usage


def judge_model(name: str, key: str) -> Model:
    return Model(name, SecretStr(key))
