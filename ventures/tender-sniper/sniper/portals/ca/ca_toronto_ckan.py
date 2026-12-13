"""Canada Portal 3/5: City of Toronto Open Data CKAN procurement feeds."""

from __future__ import annotations

import datetime

from sniper.connectors import (
    IT_KEYWORD_RE,
    TenderNotice,
    _csv_first,
    _is_expired_deadline,
    _normalize_iso_date,
    _parse_float,
    _truncate_words,
)
from sniper.platforms.ckan import discover_ckan_resources, fetch_csv_rows

SOURCE_ID = "CA_TORONTO"
MARKET = "ca"
DOMAIN = "ckan0.cf.opendata.inter.prod-toronto.ca"
ENABLED = True

CKAN_API = "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action"


def fetch(*, days_back: int = 60, limit: int = 40) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    resources = discover_ckan_resources(CKAN_API, search_query="tender solicitation", formats=("CSV",), timeout=20)
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for res in resources[:2]:
        if len(notices) >= limit:
            break
        try:
            rows = fetch_csv_rows(res["url"], referer="https://open.toronto.ca/", timeout=20)
        except Exception:  # noqa: BLE001
            continue
        for row in rows:
            title = _csv_first(row, ("Description", "Title", "Call Description", "High Level Category"))
            if not title or not IT_KEYWORD_RE.search(title):
                continue
            deadline = _normalize_iso_date(_csv_first(row, ("Closing Date", "Close Date", "Deadline")))
            if not deadline or _is_expired_deadline(deadline, ref_today):
                continue
            ext_id = _csv_first(row, ("Call Number", "Document Number", "ID")) or title[:32]
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            pub_date = _normalize_iso_date(_csv_first(row, ("Issue Date", "Published Date"))) or ref_today.isoformat()
            val = _parse_float(_csv_first(row, ("Estimated Value", "Award Amount")))
            notices.append(
                TenderNotice(
                    source=SOURCE_ID,
                    external_id=f"CA-TO-{ext_id}",
                    title=title,
                    buyer_name="City of Toronto",
                    country="CAN",
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=val,
                    currency="CAD" if val is not None else None,
                    cpv_codes=[],
                    summary=_truncate_words(title, max_len=1200),
                    source_url=res["url"],
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break
    return notices
