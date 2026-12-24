"""Turns a 10-K HTML document into an ordered list of text and table blocks, grouped by 10-K item."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from lxml import html
from lxml.etree import _Element

ITEM = re.compile(r"^item\s*(\d{1,2}[abc]?)\s*[.:\-\u2013\u2014]?\s*(.*)$", re.I)
NUMBER = re.compile(r"^[($\-\u2013\u2014]*\s*\$?\s*[\d,]*\.?\d+\s*[)%]*$|^[\-\u2013\u2014]$")
BULLET = re.compile(r"^[\u2022\u25cf\u25aa\u00b7\-\u2013*]$|^\(?[a-z0-9]{1,3}[.)]$", re.I)
PAGE_NUMBER = re.compile(r"[\divxF\-]{1,5}")
NOISE = re.compile(r"table of contents|index|part\s+[iv]+", re.I)
YEAR = re.compile(r"^(19|20)\d\d$")


@dataclass
class Block:
    kind: str  # "text", "heading" or "table"
    item: str
    text: str = ""
    header: list[str] | None = None  # table only: rows above the first data row
    rows: list[str] | None = None


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\u200b", "").replace("\xa0", " ")).strip()


def _join(node: _Element) -> str:
    """All text. Line breaks and nested blocks count as spaces."""
    parts = [node.text or ""]
    for child in node:
        if isinstance(child.tag, str):
            parts.append(" " if child.tag in ("br", "div", "p", "tr", "td", "li") else "")
            parts.append(_join(child))
        parts.append(child.tail or "")
    return "".join(parts)


@dataclass
class Cell:
    start: int
    end: int
    text: str


def _cells(tr: _Element) -> list[Cell]:
    """Non-empty cells with their grid position. "$", ")" and "%" are joined to their number."""
    cells: list[Cell] = []
    position = 0
    for td in tr:
        if td.tag not in ("td", "th"):
            continue
        start, position = position, position + int(td.get("colspan") or 1)
        value = clean(_join(td))
        if not value:
            continue
        if cells and (re.fullmatch(r"[)%]+|pts", value) or cells[-1].text in ("$", "($", "(")):
            cells[-1].text += value
            cells[-1].end = position
        else:
            cells.append(Cell(start, position, value))
    return cells


def _columns(rows: list[list[Cell]]) -> list[tuple[int, int]]:
    """Grid ranges that hold figures, or nothing if the table is too irregular to tell."""
    spans = sorted((c.start, c.end) for row in rows for c in row[1:] if NUMBER.match(c.text))
    columns: list[tuple[int, int]] = []
    for start, end in spans:
        if columns and start < columns[-1][1]:
            columns[-1] = (columns[-1][0], max(end, columns[-1][1]))
        else:
            columns.append((start, end))
    for row in rows:
        for low, high in columns:
            if sum(c.start < high and c.end > low for c in row[1:] if NUMBER.match(c.text)) > 1:
                return []
    return columns


def table_rows(table: _Element) -> list[list[str]]:
    """Rows as cells. An empty figure cell is written as "(blank)" so later figures keep their column."""
    grid = [row for row in (_cells(tr) for tr in table.iter("tr")) if row]
    columns = _columns(grid)
    rows = []
    for row in grid:
        label, *values = row
        if columns and values and all(NUMBER.match(v.text) for v in values):
            placed = [
                next((v.text for v in values if v.start < high and v.end > low), "(blank)")
                for low, high in columns
                if low >= label.end
            ]
            if sum(p != "(blank)" for p in placed) == len(values):
                rows.append([label.text, *placed])
                continue
        rows.append([c.text for c in row])
    return rows


def _is_data_row(cells: list[str]) -> bool:
    values = [c for c in cells[1:] if NUMBER.match(c)]
    return bool(values) and not all(YEAR.match(v) for v in values)


def _table_block(table: _Element, item: str) -> Block | None:
    rows = table_rows(table)
    if not rows:
        return None
    if not any(_is_data_row(r) for r in rows):
        # Layout tables: bullets and two-column text.
        lines = [" ".join(r) for r in rows]
        single = len(rows) == 1 or all(BULLET.match(r[0]) for r in rows)
        if single:
            return Block("text", item, "\n".join(lines))
        return Block("table", item, header=[], rows=[" | ".join(r) for r in rows])
    first = next(i for i, r in enumerate(rows) if _is_data_row(r))
    # A label with no figures directly above the data ("Current assets:") belongs to the data.
    while first > 0 and len(rows[first - 1]) == 1 and first - 1 > 0:
        first -= 1
    lines = [" | ".join(r) for r in rows]
    return Block("table", item, header=lines[:first], rows=lines[first:])


def _hidden(node: _Element) -> bool:
    return "display:none" in (node.get("style") or "").replace(" ", "")


def _bold(node: _Element) -> bool:
    spans = [s for s in node.iter("span") if (s.text or "").strip()]
    return bool(spans) and all(re.search(r"font-weight:\s*(700|bold)", s.get("style") or "") for s in spans)


def _walk(node: _Element) -> Iterator[tuple[str, _Element]]:
    for child in node:
        if not isinstance(child.tag, str) or _hidden(child):
            continue
        if child.tag == "table":
            yield "table", child
        elif child.tag == "hr":
            yield "page", child
        elif next(child.iter("table"), None) is not None or next(child.iter("hr"), None) is not None:
            yield from _walk(child)
        elif any(g.tag in ("div", "p", "li") for g in child if isinstance(g.tag, str)):
            yield from _walk(child)
        else:
            yield "text", child


def parse(document: bytes) -> list[Block]:
    root = html.fromstring(document)
    for node in [n for n in root.iter() if isinstance(n.tag, str) and n.tag.endswith("header")]:
        node.drop_tree()  # type: ignore[attr-defined]  # machine-readable data that is not shown on the page
    body = root.find(".//body")
    if body is None:
        raise ValueError("document has no body")

    blocks: list[Block] = []
    item = "Cover"
    for kind, node in _walk(body):
        if kind == "page":
            # The page number is the last line before a page break.
            if blocks and blocks[-1].kind != "table" and PAGE_NUMBER.fullmatch(blocks[-1].text):
                blocks.pop()
            continue
        block: Block | None
        if kind == "table":
            block = _table_block(node, item)
            if block is None:
                continue
            candidate = block.text if block.kind == "text" else ""
        else:
            candidate = clean(_join(node))
            if not candidate or NOISE.fullmatch(candidate):
                continue
            heading = len(candidate) <= 160 and _bold(node)
            block = Block("heading" if heading else "text", item, candidate)
        found = ITEM.match(candidate) if len(candidate) <= 220 else None
        if found and (block.kind == "heading" or kind == "table" or candidate.isupper()):
            item = f"Item {found.group(1).upper()}"
            block = Block("heading", item, candidate)
        blocks.append(block)
    if blocks and PAGE_NUMBER.fullmatch(blocks[-1].text):
        blocks.pop()
    return blocks
