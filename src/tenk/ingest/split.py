"""Groups blocks into passages. A passage never crosses a 10-K item, and tables keep their header."""

import re
from dataclasses import dataclass

from tenk.ingest.parse import Block

TARGET = 1500
TABLE_MAX = 2000


@dataclass(frozen=True)
class Passage:
    item: str
    heading: str
    kind: str
    body: str


def _sentences(text: str) -> list[str]:
    """Pieces of at most TARGET characters, cut between sentences where possible."""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?;])\s+", text):
        while len(sentence) > TARGET:
            cut = sentence.rfind(" ", 0, TARGET)
            cut = cut if cut > 0 else TARGET
            parts.append(sentence[:cut])
            sentence = sentence[cut:].strip()
        parts.append(sentence)
    pieces: list[str] = []
    for part in parts:
        if pieces and len(pieces[-1]) + len(part) + 1 <= TARGET:
            pieces[-1] += " " + part
        else:
            pieces.append(part)
    return [p for p in pieces if p]


def _table(block: Block, caption: str) -> list[str]:
    head = [caption] if caption else []
    head += block.header or []
    out: list[str] = []
    current: list[str] = []
    size = sum(len(h) + 1 for h in head)
    for row in block.rows or []:
        if current and size + sum(len(r) + 1 for r in current) + len(row) > TABLE_MAX:
            out.append("\n".join(head + current))
            current = []
        current.append(row)
    out.append("\n".join(head + current))
    return out


def split(blocks: list[Block]) -> list[Passage]:
    passages: list[Passage] = []
    buffer: list[str] = []
    item, heading = "Cover", ""
    start_heading = ""

    def flush() -> None:
        if buffer:
            passages.append(Passage(item, start_heading, "text", "\n".join(buffer)))
            buffer.clear()

    for block in blocks:
        if block.item != item:
            flush()
            item, heading = block.item, ""
        if block.kind == "table":
            # A short lead-in belongs to the table. After longer text, only the last line is repeated.
            caption = ""
            if sum(map(len, buffer)) <= 300:
                caption = "\n".join(buffer)
                buffer.clear()
            elif len(buffer[-1]) <= 300:
                caption = buffer[-1]
            flush()
            passages += [Passage(item, heading, "table", body) for body in _table(block, caption)]
            continue
        if block.kind == "heading":
            if sum(map(len, buffer)) > TARGET // 2:
                flush()
            heading = block.text
        for piece in _sentences(block.text):
            if buffer and sum(len(b) + 1 for b in buffer) + len(piece) > TARGET:
                flush()
            if not buffer:
                start_heading = heading
            buffer.append(piece)
    flush()
    return passages
