"""Ireland Portal 5/5: Ireland Open Data CKAN procurement datasets (data.gov.ie)."""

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

SOURCE_ID = "IE_DATA_GOV"
MARKET = "ie"
DOMAIN = "data.gov.ie"
ENABLED = True

CKAN_API = "https://data.gov.ie/api/3/action"


def fetch(*, days_back: int = 60, limit: int = 40) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    resources = discover_ckan_resources(CKAN_API, search_query="etenders procurement", formats=("CSV",), timeout=20)
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for res in resources[:2]:
        if len(notices) >= limit:
            break
        try:
            rows = fetch_csv_rows(res["url"], referer="https://data.gov.ie/", timeout=20)
        except Exception:  # noqa: BLE001
            continue
        for row in rows:
            title = _csv_first(row, ("Title", "title", "Name", "Description"))
            if not title or not IT_KEYWORD_RE.search(title):
                continue
            deadline = _normalize_iso_date(_csv_first(row, ("Deadline", "ClosingDate", "deadline", "closing_date")))
            if not deadline or _is_expired_deadline(deadline, ref_today):
                continue
            ext_id = _csv_first(row, ("ID", "Id", "Reference", "ResourceId")) or title[:32]
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            buyer = _csv_first(row, ("Authority", "Buyer", "Organisation", "Organization")) or "Irish Public Buyer"
            pub_date = _normalize_iso_date(_csv_first(row, ("Published", "PublicationDate", "published_date"))) or ref_today.isoformat()
            val = _parse_float(_csv_first(row, ("Value", "EstimatedValue", "Amount")))
            src_url = _csv_first(row, ("URL", "Url", "Link")) or res["url"]
            notices.append(
                TenderNotice(
                    source=SOURCE_ID,
                    external_id=f"IE-DATAGOV-{ext_id}",
                    title=title,
                    buyer_name=buyer,
                    country="IRL",
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=val,
                    currency="EUR" if val is not None else None,
                    cpv_codes=[],
                    summary=_truncate_words(title, max_len=1200),
                    source_url=src_url,
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break
    return notices
