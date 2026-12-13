"""EU English Portal 5/5: UN Global Marketplace English International IT Tenders (ungm.org)."""

from __future__ import annotations

import datetime
import html
import re
import urllib.parse

from sniper.connectors import (
    IT_KEYWORD_RE,
    TenderNotice,
    _is_expired_deadline,
    _parse_austender_date,
    _truncate_words,
)
from sniper.http_client import get_text

SOURCE_ID = "EU_UNGM"
MARKET = "eu_en"
DOMAIN = "www.ungm.org"
ENABLED = True

UNGM_SEARCH_URL = "https://www.ungm.org/Public/Notice"
NOTICE_LINK_RE = re.compile(
    r'<a[^>]+href="(/Public/Notice/(\d+))"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
TAG_RE = re.compile(r"<[^>]+>")


def fetch(*, days_back: int = 60, limit: int = 50) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    html_text = get_text(UNGM_SEARCH_URL, referer="https://www.ungm.org/", timeout=20, use_cookies=True)
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for m in NOTICE_LINK_RE.finditer(html_text):
        href, nid, raw_title = m.groups()
        if nid in seen_ids:
            continue
        title = re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", raw_title or ""))).strip()
        if not title or not IT_KEYWORD_RE.search(title):
            continue
        window = html_text[max(0, m.start() - 200) : min(len(html_text), m.end() + 500)]
        win_text = re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", window))).strip()
        deadline = _parse_austender_date(win_text)
        if _is_expired_deadline(deadline, ref_today):
            continue

        seen_ids.add(nid)
        notices.append(
            TenderNotice(
                source=SOURCE_ID,
                external_id=f"UNGM-{nid}",
                title=title,
                buyer_name="United Nations Agency",
                country="EU",
                published_date=ref_today.isoformat(),
                deadline_date=deadline,
                estimated_value=None,
                currency=None,
                cpv_codes=[],
                summary=_truncate_words(title, max_len=1200),
                source_url=urllib.parse.urljoin("https://www.ungm.org", href),
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break
    return notices
