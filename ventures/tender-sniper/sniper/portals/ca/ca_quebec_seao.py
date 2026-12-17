"""Canada Portal 4/5: Données Québec SEAO CKAN Open Tenders (donneesquebec.ca)."""

from __future__ import annotations

import datetime

from sniper.connectors import (
    IT_KEYWORD_RE,
    TenderNotice,
    _is_expired_deadline,
    _normalize_iso_date,
    _parse_float,
    _truncate_words,
)
from sniper.http_client import get_json
from sniper.llm_refiner import is_non_english_notice
from sniper.platforms.ckan import discover_ckan_resources

SOURCE_ID = "CA_QUEBEC_SEAO"
MARKET = "ca"
DOMAIN = "www.donneesquebec.ca"
ENABLED = True

CKAN_API = "https://www.donneesquebec.ca/recherche/api/3/action"
PACKAGE_ID = "systeme-electronique-dappel-doffres-seao"


def fetch(*, days_back: int = 60, limit: int = 40) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    resources = discover_ckan_resources(CKAN_API, package_id=PACKAGE_ID, formats=("JSON",), timeout=20)
    # Pick the newest weekly/monthly SEAO OCDS JSON release file.
    json_res = sorted(resources, key=lambda r: str(r.get("last_modified") or r.get("created") or ""), reverse=True)
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for res in json_res[:1]:
        data = get_json(res["url"], referer="https://www.donneesquebec.ca/", timeout=25)
        releases = data.get("releases") if isinstance(data, dict) else []
        if not isinstance(releases, list):
            continue
        for rel in releases:
            if not isinstance(rel, dict):
                continue
            tender = rel.get("tender") or {}
            ocid = str(rel.get("ocid") or tender.get("id") or "").strip()
            if not ocid or ocid in seen_ids:
                continue
            deadline = _normalize_iso_date((tender.get("tenderPeriod") or {}).get("endDate"))
            if not deadline or _is_expired_deadline(deadline, ref_today):
                continue
            title = str(tender.get("title") or "").strip()
            desc = str(tender.get("description") or "").strip()
            if is_non_english_notice(title, desc)[0]:
                continue
            if not IT_KEYWORD_RE.search(f"{title} {desc}"):
                continue
            buyer = str((rel.get("buyer") or {}).get("name") or "Government of Quebec").strip()
            pub_date = _normalize_iso_date(rel.get("date")) or ref_today.isoformat()
            val = _parse_float((tender.get("value") or {}).get("amount"))
            seen_ids.add(ocid)
            notices.append(
                TenderNotice(
                    source=SOURCE_ID,
                    external_id=ocid,
                    title=title,
                    buyer_name=buyer,
                    country="CAN",
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=val,
                    currency="CAD" if val is not None else None,
                    cpv_codes=[],
                    summary=_truncate_words(desc or title, max_len=1200),
                    source_url=f"https://seao.gouv.qc.ca/avis-recherche?ocid={ocid}",
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break
    return notices
