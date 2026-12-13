"""Australia Portal 6/6: Northern Territory Quotations & Tenders Online (tendersonline.nt.gov.au)."""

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
    _parse_austender_date,
    _truncate_words,
)
from sniper.http_client import get_text

SOURCE_ID = "AU_NT"
MARKET = "au"
DOMAIN = "tendersonline.nt.gov.au"
ENABLED = True

CURRENT_URL = "https://tendersonline.nt.gov.au/Tender/Search/Current"
LINK_RE = re.compile(r'href="([^"]*/Tender/Details/(\d+)[^"]*)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")


def fetch(*, days_back: int = 60, limit: int = 40) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    html_text = get_text(CURRENT_URL, referer="https://tendersonline.nt.gov.au/", timeout=20)
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for m in LINK_RE.finditer(html_text):
        href, tid, raw_title = m.groups()
        if tid in seen_ids:
            continue
        title = re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", raw_title or ""))).strip()
        if not title or "test elodgement" in title.lower():
            continue
        window = html_text[max(0, m.start() - 250) : min(len(html_text), m.end() + 600)]
        win_text = re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", window))).strip()
        if not (IT_KEYWORD_RE.search(win_text) or AU_IT_KEYWORD_RE.search(win_text)):
            continue
        deadline = _parse_austender_date(win_text)
        if _is_expired_deadline(deadline, ref_today):
            continue

        seen_ids.add(tid)
        notices.append(
            TenderNotice(
                source=SOURCE_ID,
                external_id=f"AU-NT-{tid}",
                title=title,
                buyer_name="Northern Territory Government",
                country="AUS",
                published_date=ref_today.isoformat(),
                deadline_date=deadline,
                estimated_value=None,
                currency=None,
                cpv_codes=[],
                summary=_truncate_words(title, max_len=1200),
                source_url=urllib.parse.urljoin("https://tendersonline.nt.gov.au", href),
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break
    return notices
