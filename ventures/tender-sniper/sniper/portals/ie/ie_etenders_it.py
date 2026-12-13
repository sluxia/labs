"""Ireland Portal 4/5: eTenders Ireland IT Keyword Search (etenders.gov.ie)."""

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

SOURCE_ID = "IE_ETENDERS_IT"
MARKET = "ie"
DOMAIN = "www.etenders.gov.ie"
ENABLED = True

IT_QUERIES = ("software", "cloud", "cyber", "digital", "data")


def fetch(*, days_back: int = 60, limit: int = 80) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    min_pub_date = ref_today - datetime.timedelta(days=days_back)
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for kw in IT_QUERIES:
        if len(notices) >= limit:
            break
        qs = urllib.parse.urlencode({"searchType": "cftFTS", "title": kw})
        url = f"https://www.etenders.gov.ie/epps/quickSearchAction.do?{qs}"
        try:
            html_text = get_text(url, referer="https://www.etenders.gov.ie/epps/home.do", timeout=20, min_interval=0.25)
        except Exception:  # noqa: BLE001
            continue
        parsed = _parse_etenders_ie_html(html_text)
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

            seen_ids.add(rid)
            notices.append(
                TenderNotice(
                    source=SOURCE_ID,
                    external_id=f"IE-ETENDERS-{rid}",
                    title=title,
                    buyer_name=item["buyer_name"] or "Irish Public Buyer",
                    country="IRL",
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=None,
                    currency=None,
                    cpv_codes=[],
                    summary=_truncate_words(summary or title, max_len=1200),
                    source_url=item["source_url"],
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break
    return notices
