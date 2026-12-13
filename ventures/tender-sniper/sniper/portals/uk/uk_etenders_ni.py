"""UK Portal 5/5: eTendersNI Northern Ireland public portal (etendersni.gov.uk)."""

from __future__ import annotations

import datetime
import urllib.parse

from sniper.connectors import (
    AU_IT_KEYWORD_RE,
    INACTIVE_TENDER_STATUSES,
    IT_KEYWORD_RE,
    TenderNotice,
    _is_expired_deadline,
    _parse_etenders_ie_html,
    _truncate_words,
)
from sniper.http_client import get_text

SOURCE_ID = "UK_ETENDERS_NI"
MARKET = "uk"
DOMAIN = "etendersni.gov.uk"
ENABLED = True

SEARCH_URL = "https://etendersni.gov.uk/epps/quickSearchAction.do?searchType=cftFTS"


def fetch(*, days_back: int = 60, limit: int = 60) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    min_pub_date = ref_today - datetime.timedelta(days=days_back)
    html_text = get_text(SEARCH_URL, referer="https://etendersni.gov.uk/epps/home.do", timeout=25, use_cookies=True)
    parsed = _parse_etenders_ie_html(html_text)

    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()
    for item in parsed["items"]:
        rid = item["resource_id"]
        if rid in seen_ids:
            continue
        status = str(item.get("status") or "").strip().lower()
        if status and status in INACTIVE_TENDER_STATUSES:
            continue
        deadline = item["deadline_date"]
        if _is_expired_deadline(deadline, ref_today):
            continue
        pub_date = item["published_date"] or ref_today.isoformat()
        try:
            if datetime.date.fromisoformat(pub_date) < min_pub_date:
                continue
        except ValueError:
            pass

        title = item["title"]
        summary = item.get("summary") or ""
        haystack = f"{title} {summary}"
        if not (IT_KEYWORD_RE.search(haystack) or AU_IT_KEYWORD_RE.search(haystack)):
            continue

        source_url = urllib.parse.urljoin("https://etendersni.gov.uk/epps/", item["source_url"].split("/epps/")[-1])
        seen_ids.add(rid)
        notices.append(
            TenderNotice(
                source=SOURCE_ID,
                external_id=f"UK-NI-{rid}",
                title=title,
                buyer_name=item["buyer_name"] or "Northern Ireland Public Buyer",
                country="GBR",
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=None,
                currency=None,
                cpv_codes=[],
                summary=_truncate_words(summary or title, max_len=1200),
                source_url=source_url,
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break
    return notices
