"""Shared OCDS v1 parser for UK devolved portals (Public Contracts Scotland & Sell2Wales).

Both portals expose the exact same official GetNotices OCDS API:
  GET {api_base}/GetNotices?dateFrom=MM-YYYY&noticeType=2&outputType=1
"""

from __future__ import annotations

import datetime
import urllib.parse
from typing import Any

from sniper.connectors import (
    INACTIVE_TENDER_STATUSES,
    IT_KEYWORD_RE,
    TenderNotice,
    _extract_ocds_classifications,
    _is_expired_deadline,
    _normalize_iso_date,
    _parse_float,
    _truncate_words,
)
from sniper.http_client import get_json


def fetch_devolved_uk_ocds(
    *,
    source: str,
    api_base: str,
    portal_notice_base: str,
    default_buyer: str,
    days_back: int = 60,
    limit: int = 120,
    timeout: int = 25,
    today: datetime.date | None = None,
) -> list[TenderNotice]:
    """Fetch open IT/Software tenders from a UK devolved OCDS GetNotices API."""
    ref_today = today or datetime.date.today()
    start_dt = ref_today - datetime.timedelta(days=min(days_back, 60))

    # Query current month and previous month when days_back spans a month boundary.
    months: list[str] = []
    cur = datetime.date(start_dt.year, start_dt.month, 1)
    end = datetime.date(ref_today.year, ref_today.month, 1)
    while cur <= end:
        months.append(cur.strftime("%m-%Y"))
        if cur.month == 12:
            cur = datetime.date(cur.year + 1, 1, 1)
        else:
            cur = datetime.date(cur.year, cur.month + 1, 1)

    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for month_str in reversed(months):
        if len(notices) >= limit:
            break
        params = urllib.parse.urlencode({"dateFrom": month_str, "noticeType": 2, "outputType": 1})
        url = f"{api_base.rstrip('/')}/GetNotices?{params}"
        data = get_json(url, timeout=timeout, min_interval=0.25)
        releases = data.get("releases") if isinstance(data, dict) else []
        if not isinstance(releases, list):
            continue

        for rel in releases:
            if not isinstance(rel, dict):
                continue
            tender = rel.get("tender") or {}
            ocid = str(rel.get("ocid") or tender.get("id") or rel.get("id") or "").strip()
            if not ocid or ocid in seen_ids:
                continue

            status = str(tender.get("status") or "").strip().lower()
            if status in INACTIVE_TENDER_STATUSES:
                continue

            deadline = _normalize_iso_date((tender.get("tenderPeriod") or {}).get("endDate"))
            if _is_expired_deadline(deadline, ref_today):
                continue

            title = str(tender.get("title") or "").strip()
            desc = str(tender.get("description") or "").strip()
            cpvs = _extract_ocds_classifications(tender)
            haystack = f"{title} {desc}"
            is_it_cpv = any(c.startswith(("72", "48")) for c in cpvs)
            is_it_kw = bool(IT_KEYWORD_RE.search(haystack))
            if not (is_it_cpv or is_it_kw):
                continue

            buyer = str((rel.get("buyer") or {}).get("name") or "").strip() or default_buyer
            pub_date = _normalize_iso_date(rel.get("date")) or ref_today.isoformat()
            val_obj = tender.get("value") or tender.get("minValue") or {}
            est_val = _parse_float(val_obj.get("amount"))
            currency = str(val_obj.get("currency") or "GBP").upper() if est_val is not None else None

            source_url = ""
            for doc in tender.get("documents") or []:
                if isinstance(doc, dict) and str(doc.get("url") or "").startswith(("http://", "https://")):
                    source_url = str(doc["url"]).strip()
                    break
            if not source_url:
                notice_id = str(tender.get("id") or ocid)
                source_url = f"{portal_notice_base.rstrip('/')}/{urllib.parse.quote(notice_id)}"

            seen_ids.add(ocid)
            notices.append(
                TenderNotice(
                    source=source,
                    external_id=ocid,
                    title=title or f"{default_buyer} Tender {ocid}",
                    buyer_name=buyer,
                    country="GBR",
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=est_val,
                    currency=currency,
                    cpv_codes=cpvs,
                    summary=_truncate_words(desc or title, max_len=1200),
                    source_url=source_url,
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break

    return notices
