from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field


class Target(BaseModel):
    ticker: str
    years: list[int]


class Figure(BaseModel):
    ticker: str
    metric: str
    year: int


class Plan(BaseModel):
    status: Literal["ok", "clarify", "decline"]
    message: str = ""
    targets: list[Target] = Field(default_factory=list)
    figures: list[Figure] = Field(default_factory=list)
    statements: list[Literal["income", "balance", "cash_flow"]] = Field(default_factory=list)
    searches: list[str] = Field(default_factory=list)


class AcrossPlan(Plan):
    names: list[str] = Field(default_factory=list)
    path: list[
        Literal[
            "auditor",
            "executive",
            "worked_at",
            "board",
            "competitor",
            "customer",
            "supplier",
            "partner",
            "acquired",
        ]
    ] = Field(default_factory=list)


class Input(BaseModel):
    name: str
    value: float
    source: str


class Calculation(BaseModel):
    label: str = Field(description="what is calculated, for example: Quick ratio FY2022")
    inputs: list[Input]
    expression: str
    unit: str = Field(default="", description="%, days, USD millions, or empty for a ratio")
    decimals: int = Field(default=2, ge=0, le=6)


class Analysis(BaseModel):
    enough: bool
    missing: str = ""
    searches: list[str] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)


class Claim(BaseModel):
    text: str
    sources: list[str]


class Draft(BaseModel):
    found: bool
    answer: str
    value: str | None = None
    claims: list[Claim] = Field(default_factory=list)


class State(TypedDict, total=False):
    """Everything here is saved by the checkpointer, so the model key must never be in it."""

    question: str
    clarifications: int
    plan: dict[str, Any]
    facts: list[dict[str, Any]]
    passages: list[dict[str, Any]]
    linked: list[str]
    rounds: int
    analysis: dict[str, Any]
    calculations: list[dict[str, Any]]
    calculation_errors: list[str]
    calculation_tries: int
    draft: dict[str, Any]
    problems: list[str]
    drafts: int
    result: dict[str, Any]
