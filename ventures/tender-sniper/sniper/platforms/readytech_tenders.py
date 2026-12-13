"""Shared parser for Australian state portals using the /tender/search?preset=open HTML engine.

Confirmed identical HTML structure across:
- Buying for Victoria (https://www.tenders.vic.gov.au)
- Tenders ACT (https://www.tenders.act.gov.au)
- SA Tenders and Contracts (https://www.tenders.sa.gov.au)
"""

from __future__ import annotations

import datetime
import html
import re
import urllib.parse
from typing import Any

from sniper.connectors import (
    AU_IT_KEYWORD_RE,
    IT_KEYWORD_RE,
    TenderNotice,
    _is_expired_deadline,
    _parse_austender_date,
    _truncate_words,
)
from sniper.http_client import get_text

TENDER_ROW_RE = re.compile(
    r'<a[^>]+href="([^"]*/tender/view\?id=(\d+)[^"]*)"[^>]*class="[^"]*tenderRowTitle[^"]*"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
FALLBACK_LINK_RE = re.compile(
    r'<a[^>]+href="([^"]*/tender/view\?id=(\d+)[^"]*)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
ISSUED_BY_RE = re.compile(r"Issued\s+by:\s*([^<\n]+)", re.IGNORECASE)
UNSPSC_RE = re.compile(r"UNSPSC:\s*(\d{8})\s*-\s*([^<\n]+)", re.IGNORECASE)
CLOSE_DATE_RE = re.compile(r"(?:Closes|Closing\s+Date|Close\s+Date)[^0-9]*(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|\d{1,2}-[A-Za-z]{3}-\d{4}|\d{4}-\d{2}-\d{2})", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")


def _clean_html_snippet(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", raw or ""))).strip()


def _parse_au_state_date(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip()
    iso = _parse_austender_date(text)
    if iso:
        return iso
    for fmt in ("%d %b %Y", "%d %B %Y"):
        try:
            return datetime.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_readytech_search_html(html_text: str, base_url: str) -> list[dict[str, Any]]:
    """Extract open tender rows from a /tender/search?preset=open HTML page."""
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    matches = list(TENDER_ROW_RE.finditer(html_text)) or list(FALLBACK_LINK_RE.finditer(html_text))
    for match in matches:
        href, tid, raw_title = match.groups()
        if tid in seen_ids:
            continue
        title = _clean_html_snippet(raw_title)
        if not title or len(title) < 4:
            continue

        # Inspect surrounding table row window (~1400 chars around link) for buyer, UNSPSC, close date.
        win_start = max(0, match.start() - 400)
        win_end = min(len(html_text), match.end() + 1000)
        window = html_text[win_start:win_end]

        buyer_m = ISSUED_BY_RE.search(window)
        buyer = _clean_html_snippet(buyer_m.group(1)) if buyer_m else ""

        unspsc_codes: list[str] = []
        cat_labels: list[str] = []
        for um in UNSPSC_RE.finditer(window):
            unspsc_codes.append(um.group(1))
            cat_labels.append(_clean_html_snippet(um.group(2)))

        close_m = CLOSE_DATE_RE.search(window)
        deadline = _parse_au_state_date(close_m.group(1)) if close_m else None

        seen_ids.add(tid)
        items.append(
            {
                "external_id": tid,
                "title": title,
                "buyer_name": buyer,
                "cpv_codes": sorted(set(unspsc_codes)),
                "category_text": "; ".join(cat_labels),
                "deadline_date": deadline,
                "source_url": urllib.parse.urljoin(base_url, href),
            }
        )
    return items


def fetch_readytech_au_portal(
    *,
    source: str,
    base_url: str,
    default_buyer: str,
    max_pages: int = 5,
    limit: int = 80,
    timeout: int = 25,
    today: datetime.date | None = None,
) -> list[TenderNotice]:
    """Fetch open IT/Software tenders from a ReadyTech /tender/search?preset=open AU state portal."""
    ref_today = today or datetime.date.today()
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for page in range(1, max(max_pages, 1) + 1):
        if len(notices) >= limit:
            break
        url = f"{base_url.rstrip('/')}/tender/search?preset=open" + (f"&page={page}" if page > 1 else "")
        try:
            html_text = get_text(url, referer=base_url, timeout=timeout, min_interval=0.25)
        except Exception:  # noqa: BLE001
            if page > 1:
                break
            raise

        rows = parse_readytech_search_html(html_text, base_url=base_url)
        if not rows:
            break

        new_on_page = 0
        for row in rows:
            tid = f"{source}-{row['external_id']}"
            if tid in seen_ids:
                continue
            new_on_page += 1

            deadline = row["deadline_date"]
            if _is_expired_deadline(deadline, ref_today):
                continue

            haystack = f"{row['title']} {row['category_text']}"
            is_it_unspsc = any(c.startswith(("4320", "4321", "4322", "4323", "8111", "8116")) for c in row["cpv_codes"])
            is_it_kw = bool(IT_KEYWORD_RE.search(haystack) or AU_IT_KEYWORD_RE.search(haystack))
            if not (is_it_unspsc or is_it_kw):
                continue

            seen_ids.add(tid)
            summary = row["title"]
            if row["category_text"]:
                summary = f"{row['title']} — {row['category_text']}"

            notices.append(
                TenderNotice(
                    source=source,
                    external_id=tid,
                    title=row["title"],
                    buyer_name=row["buyer_name"] or default_buyer,
                    country="AUS",
                    published_date=ref_today.isoformat(),
                    deadline_date=deadline,
                    estimated_value=None,
                    currency=None,
                    cpv_codes=row["cpv_codes"],
                    summary=_truncate_words(summary, max_len=1200),
                    source_url=row["source_url"],
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break

        if new_on_page == 0:
            break

    return notices
