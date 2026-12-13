"""EU English Portal 2/5: European Commission Funding & Tenders SEDIA API (api.tech.ec.europa.eu)."""

from __future__ import annotations

import datetime
import urllib.parse

from sniper.connectors import (
    IT_KEYWORD_RE,
    TenderNotice,
    _is_expired_deadline,
    _normalize_iso_date,
    _truncate_words,
)
from sniper.http_client import post_json

SOURCE_ID = "EU_EC_SEDIA"
MARKET = "eu_en"
DOMAIN = "api.tech.ec.europa.eu"
ENABLED = True

SEDIA_URL = "https://api.tech.ec.europa.eu/search-api/prod/rest/search?apiKey=SEDIA&text=software+OR+cloud+OR+digital+OR+cyber&pageSize=50&pageNumber=1"


def fetch(*, days_back: int = 60, limit: int = 60) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    # type=0 => Tenders, status=31094502 => Open for submission
    payload = {
        "bool": {
            "must": [
                {"terms": {"type": ["0"]}},
                {"terms": {"status": ["31094502"]}},
            ]
        }
    }
    data = post_json(
        SEDIA_URL,
        payload,
        referer="https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/calls-for-tenders",
        timeout=25,
    )
    results = data.get("results") if isinstance(data, dict) else []
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for item in results or []:
        if not isinstance(item, dict):
            continue
        meta = item.get("metadata") or {}
        ref_list = meta.get("identifier") or []
        ext_id = str(ref_list[0] if isinstance(ref_list, list) and ref_list else item.get("reference") or "").strip()
        if not ext_id or ext_id in seen_ids:
            continue

        title_list = meta.get("title") or []
        title = str(title_list[0] if isinstance(title_list, list) and title_list else item.get("summary") or "").strip()
        desc_list = meta.get("descriptionByte") or meta.get("description") or []
        desc = str(desc_list[0] if isinstance(desc_list, list) and desc_list else item.get("content") or title).strip()
        if not title or not IT_KEYWORD_RE.search(f"{title} {desc}"):
            continue

        dl_list = meta.get("deadlineDate") or []
        deadline = _normalize_iso_date(dl_list[0] if isinstance(dl_list, list) and dl_list else None)
        if _is_expired_deadline(deadline, ref_today):
            continue

        pub_list = meta.get("startDate") or meta.get("publicationDate") or []
        pub_date = _normalize_iso_date(pub_list[0] if isinstance(pub_list, list) and pub_list else None) or ref_today.isoformat()

        ca_list = meta.get("contractingAuthority") or meta.get("frameworkProgramme") or []
        buyer = str(ca_list[0] if isinstance(ca_list, list) and ca_list else "European Commission").strip()

        url_slug = urllib.parse.quote(ext_id)
        seen_ids.add(ext_id)
        notices.append(
            TenderNotice(
                source=SOURCE_ID,
                external_id=f"EC-SEDIA-{ext_id}",
                title=title,
                buyer_name=buyer,
                country="EU",
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=None,
                currency=None,
                cpv_codes=[],
                summary=_truncate_words(desc or title, max_len=1200),
                source_url=f"https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/tender-details/{url_slug}",
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break
    return notices
