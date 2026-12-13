"""Canada Portal 5/5: Saskatchewan SaskTenders provincial & municipal portal (sasktenders.ca)."""

from __future__ import annotations

import datetime
import html
import re
import urllib.parse

from sniper.connectors import (
    AU_IT_KEYWORD_RE,
    IT_KEYWORD_RE,
    TenderNotice,
    _is_expired_deadline,
    _truncate_words,
)
from sniper.http_client import get_text

SOURCE_ID = "CA_SASKTENDERS"
MARKET = "ca"
DOMAIN = "www.sasktenders.ca"
ENABLED = True

SEARCH_URL = "https://www.sasktenders.ca/Search?statusId=-3&pageSize=100"
PRINT_LINK_RE = re.compile(r'Competitions/Print\?id=([a-f0-9-]{8,})', re.IGNORECASE)
SCRIPT_STYLE_RE = re.compile(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", re.IGNORECASE | re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")
DATE_RE = re.compile(r"\b([A-Z][a-z]{2}\s+\d{1,2},\s+\d{4})\b")


def _parse_sask_date(raw: str | None) -> str | None:
    if not raw:
        return None
    m = DATE_RE.search(raw)
    if not m:
        return None
    try:
        return datetime.datetime.strptime(m.group(1), "%b %d, %Y").date().isoformat()
    except ValueError:
        return None


def fetch(*, days_back: int = 60, limit: int = 60) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    html_text = SCRIPT_STYLE_RE.sub(" ", get_text(SEARCH_URL, referer="https://www.sasktenders.ca/", timeout=25))
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    # Split around each competition Print link to extract structured competition blocks.
    matches = list(PRINT_LINK_RE.finditer(html_text))
    for i, m in enumerate(matches):
        cid = m.group(1)
        if cid in seen_ids:
            continue
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else min(len(html_text), start + 3500)
        block = html_text[start:end]
        plain = re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" | ", block))).strip()

        # Extract Organization Name, Competition #, Opens/Closes dates, and Synopsis.
        org_m = re.search(r"Organization Name\s*\|\s*([^|]+)", plain, re.I)
        buyer = org_m.group(1).strip() if org_m else "Government of Saskatchewan"

        # Title is typically the first substantial phrase before Organization Name.
        pre_org = plain.split("Organization Name")[0] if "Organization Name" in plain else plain[:300]
        parts = [p.strip() for p in pre_org.split("|") if len(p.strip()) >= 8 and "Print this competition" not in p and "Expand competition" not in p]
        title = parts[-1][:200] if parts else f"SaskTenders {cid[:8]}"

        syn_m = re.search(r"Synopsis:\s*\|\s*([^|]{15,800})", plain, re.I)
        summary = syn_m.group(1).strip() if syn_m else title
        if not IT_KEYWORD_RE.search(f"{title} {summary}"):
            continue

        closes_m = re.search(r"Closes\s*\|\s*([^|]+)", plain, re.I)
        opens_m = re.search(r"Opens\s*\|\s*([^|]+)", plain, re.I)
        deadline = _parse_sask_date(closes_m.group(1)) if closes_m else None
        if _is_expired_deadline(deadline, ref_today):
            continue
        pub_date = (_parse_sask_date(opens_m.group(1)) if opens_m else None) or ref_today.isoformat()

        seen_ids.add(cid)
        notices.append(
            TenderNotice(
                source=SOURCE_ID,
                external_id=f"CA-SK-{cid}",
                title=title,
                buyer_name=buyer,
                country="CAN",
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=None,
                currency=None,
                cpv_codes=[],
                summary=_truncate_words(summary, max_len=1200),
                source_url=urllib.parse.urljoin("https://www.sasktenders.ca/", f"Competitions/Print?id={cid}"),
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break
    return notices
