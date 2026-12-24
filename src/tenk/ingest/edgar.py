"""Downloads from SEC EDGAR: at most 5 requests a second, and every file is cached on disk."""

import json
import re
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from lxml import html
from lxml.etree import _Element

from tenk.config import DATA, user_agent

MIN_GAP_S = 0.2
_last = 0.0


@dataclass(frozen=True)
class Filing:
    accession: str
    form: str
    period_end: date
    filed: date
    url: str


def fetch(url: str, cache: str, refresh: bool = False) -> bytes:
    global _last
    path: Path = DATA / cache
    if path.exists() and not refresh:
        return path.read_bytes()
    for attempt in range(4):
        time.sleep(max(0.0, _last + MIN_GAP_S - time.monotonic()))
        _last = time.monotonic()
        response = httpx.get(url, headers={"User-Agent": user_agent()}, timeout=60, follow_redirects=True)
        if response.status_code not in (429, 500, 502, 503):
            break
        time.sleep(2**attempt)
    response.raise_for_status()
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".part")
    partial.write_bytes(response.content)
    partial.replace(path)
    return response.content


def _json(url: str, cache: str, refresh: bool) -> Any:
    return json.loads(fetch(url, cache, refresh))


def find_filing(cik: int, period_end: str, refresh: bool = False) -> Filing:
    """The original 10-K for a fiscal year end. Amendments (10-K/A) are not used."""
    name = f"CIK{cik:010d}.json"
    index = _json(f"https://data.sec.gov/submissions/{name}", f"submissions/{name}", refresh)
    pages = [index["filings"]["recent"]]
    older = [f["name"] for f in index["filings"]["files"]]
    while pages:
        page = pages.pop()
        for i, form in enumerate(page["form"]):
            if form == "10-K" and page["reportDate"][i] == period_end:
                accession = page["accessionNumber"][i]
                folder = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}"
                return Filing(
                    accession=accession,
                    form=form,
                    period_end=date.fromisoformat(period_end),
                    filed=date.fromisoformat(page["filingDate"][i]),
                    url=f"{folder}/{page['primaryDocument'][i]}",
                )
        if older:
            name = older.pop(0)
            pages.append(_json(f"https://data.sec.gov/submissions/{name}", f"submissions/{name}", refresh))
    raise LookupError(f"No 10-K for CIK {cik} with fiscal year end {period_end}")


def documents(filing: Filing) -> list[tuple[str, bytes]]:
    """The report, plus the annual report to shareholders when the financial statements are in there.

    Some companies file their statements as exhibit 13 and only point to it from the 10-K.
    """
    folder, name = filing.url.rsplit("/", 1)
    files = [(filing.url, fetch(filing.url, f"filings/{filing.accession}.htm"))]
    index = fetch(f"{folder}/{filing.accession}-index.html", f"filings/{filing.accession}-index.html")
    for row in html.fromstring(index).iter("tr"):
        cells = [clean_cell(td) for td in row.findall("td")]
        link = row.find(".//a")
        if len(cells) > 3 and link is not None and re.match(r"EX-13(\D|$)", cells[3]):
            exhibit = (link.get("href") or "").rsplit("/", 1)[-1]
            if exhibit.endswith((".htm", ".html")) and exhibit != name:
                url = f"{folder}/{exhibit}"
                files.append((url, fetch(url, f"filings/{filing.accession}-{exhibit}")))
    return files


def clean_cell(cell: _Element) -> str:
    return " ".join("".join(str(t) for t in cell.itertext()).split())


def company_facts(cik: int, refresh: bool = False) -> dict[str, Any]:
    name = f"CIK{cik:010d}.json"
    return _json(f"https://data.sec.gov/api/xbrl/companyfacts/{name}", f"facts/{name}", refresh)
