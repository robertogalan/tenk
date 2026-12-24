"""Turns a 10-K HTML document into an ordered list of text and table blocks, grouped by 10-K item."""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from lxml import html
from lxml.etree import _Element

ITEM = re.compile(r"^item\s*(\d{1,2}[abc]?)\s*[.:\-\u2013\u2014]?\s*(.*)$", re.I)
TITLES = {
    "1": ("business",), "1A": ("risk",), "1B": ("unresolved",), "1C": ("cyber",), "2": ("propert",),
    "3": ("legal",), "4": ("mine", "submission", "(removed"), "5": ("market",),
    "6": ("selected", "[reserved", "reserved", "(reserved"), "7": ("management",), "7A": ("quantitative",),
    "8": ("financial", "consolidated"), "9": ("change",), "9A": ("control",), "9B": ("other",),
    "9C": ("disclosure",), "10": ("director",), "11": ("executive",), "12": ("security",),
    "13": ("certain",), "14": ("principal",), "15": ("exhibit",), "16": ("form", "summary"),
}  # fmt: skip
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
    """True when all visible text is bold."""

    def check(element: _Element, bold: bool) -> bool:
        weight = re.search(r"font-weight:\s*(\w+)", element.get("style") or "")
        if weight:
            bold = weight.group(1) in ("bold", "700", "800", "900")
        elif element.tag in ("b", "strong"):
            bold = True
        if clean(element.text or "") and not bold:
            return False
        for child in element:
            if isinstance(child.tag, str) and not check(child, bold):
                return False
            if clean(child.tail or "") and not bold:
                return False
        return True

    return check(node, False)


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


def _item(text: str) -> str | None:
    """The 10-K item a line opens, such as "Item 7", or None. The title has to match the item."""
    found = ITEM.match(text) if len(text) <= 220 else None
    if not found:
        return None
    number, title = found.group(1).upper(), found.group(2).lower().lstrip("-\u2013\u2014.: ")
    if title and not title.startswith(TITLES.get(number, ())):
        return None
    return f"Item {number}"


def _positioned(body: _Element) -> Iterator[tuple[str, str, bool]]:
    """Lines of a page where every piece of text has its own coordinates: (kind, text, bold)."""
    pages: dict[_Element, list[tuple[float, float, str, bool]]] = {}
    for node in body.iter("div"):
        style = (node.get("style") or "").replace(" ", "")
        spot = re.search(r"left:([\d.]+)px;top:([\d.]+)px", style)
        text = clean(_join(node))
        parent = node.getparent()
        if (
            parent is not None
            and spot
            and "position:absolute" in style
            and text
            and len(node.findall("div")) < 5
        ):
            pages.setdefault(parent, []).append(
                (float(spot.group(2)), float(spot.group(1)), text, "font-weight:bold" in style)
            )
    for pieces in pages.values():
        lines: list[list[tuple[float, float, str, bool]]] = []
        for piece in sorted(pieces):
            if lines and abs(piece[0] - lines[-1][0][0]) <= 3:
                lines[-1].append(piece)
            else:
                lines.append([piece])
        paragraph: list[str] = []
        bold = False
        last_top = 0.0
        for line in lines:
            line.sort(key=lambda p: p[1])
            cells: list[str] = []
            for _, _, text, _ in line:
                if cells and (cells[-1] in ("$", "(", "($") or re.fullmatch(r"[)%]+|pts?", text)):
                    cells[-1] += text
                else:
                    cells.append(text)
            figures = [c for c in cells[1:] if NUMBER.match(c)]
            is_row = bool(figures) and len(figures) >= len(cells) - 2 and line[-1][1] - line[0][1] > 200
            line_bold = all(p[3] for p in line)
            if paragraph and (is_row or line_bold != bold or line[0][0] - last_top > 24):
                yield "text", " ".join(paragraph), bold
                paragraph = []
            if is_row:
                yield "row", " | ".join(cells), False
            else:
                paragraph.append(" ".join(cells))
            bold, last_top = line_bold, line[0][0]
        if paragraph:
            yield "text", " ".join(paragraph), bold


def _parse_positioned(body: _Element) -> list[Block]:
    blocks: list[Block] = []
    item = "Cover"
    for kind, text, bold in _positioned(body):
        if kind == "row":
            if not blocks or blocks[-1].kind != "table":
                blocks.append(Block("table", item, header=[], rows=[]))
            rows = blocks[-1].rows
            assert rows is not None
            rows.append(text)
            continue
        if NOISE.fullmatch(text) or PAGE_NUMBER.fullmatch(text):
            continue
        item = _item(text) or item
        blocks.append(Block("heading" if bold and len(text) <= 160 else "text", item, text))
    return blocks


def parse(document: bytes) -> list[Block]:
    # Older filings wrap the page in a <DOCUMENT> envelope.
    start = re.search(rb"<html", document, re.I)
    root = html.fromstring(document[start.start() :] if start else document)
    for node in [n for n in root.iter() if isinstance(n.tag, str) and n.tag.endswith("header")]:
        node.drop_tree()  # type: ignore[attr-defined]  # machine-readable data that is not shown on the page
    body = root.find(".//body")
    if body is None:
        raise ValueError("document has no body")
    if body.find(".//table") is None and b"position:absolute" in document:
        return _parse_positioned(body)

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
        else:
            text = clean(_join(node))
            if not text or NOISE.fullmatch(text):
                continue
            block = Block("heading" if len(text) <= 160 and _bold(node) else "text", item, text)
        opened = _item(block.text)
        if opened:
            item = opened
            block = Block("heading", item, block.text)
        blocks.append(block)
    if blocks and PAGE_NUMBER.fullmatch(blocks[-1].text):
        blocks.pop()
    return blocks
