"""Canada Portal 2/5: Open Canada CKAN API mirror for Tender Notices (open.canada.ca)."""

from __future__ import annotations

import datetime

from sniper.connectors import (
    INACTIVE_TENDER_STATUSES,
    IT_KEYWORD_RE,
    TenderNotice,
    _csv_first,
    _is_expired_deadline,
    _normalize_iso_date,
    _parse_float,
    _split_codes,
    _truncate_words,
)
from sniper.platforms.ckan import discover_ckan_resources, fetch_csv_rows

SOURCE_ID = "CA_OPEN_CANADA"
MARKET = "ca"
DOMAIN = "open.canada.ca"
ENABLED = True

CKAN_API = "https://open.canada.ca/data/api/3/action"
PACKAGE_ID = "6abd20d4-7a1c-4b38-baa2-9525d0bb2fd2"


def fetch(*, days_back: int = 60, limit: int = 100) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    min_pub = ref_today - datetime.timedelta(days=max(days_back, 90))
    resources = discover_ckan_resources(CKAN_API, package_id=PACKAGE_ID, formats=("CSV",), timeout=25)
    # Pick the "open" or "new" tender notice CSV first.
    open_res = [
        r for r in resources
        if "opentender" in str(r.get("url") or "").lower() or "newtender" in str(r.get("url") or "").lower()
    ] or resources[:1]

    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()
    for res in open_res[:1]:
        rows = fetch_csv_rows(res["url"], referer="https://open.canada.ca/", timeout=30)
        for row in rows:
            ext_id = _csv_first(row, ("referenceNumber-numeroReference", "solicitationNumber-numeroSollicitation", "id"))
            if not ext_id or ext_id in seen_ids:
                continue
            title = _csv_first(row, ("title-titre-eng", "title-eng", "title"))
            if not title:
                continue
            status = _csv_first(row, ("tenderStatus-statutAppelOffres-eng", "status")).lower()
            if status and status in INACTIVE_TENDER_STATUSES:
                continue
            deadline = _normalize_iso_date(_csv_first(row, ("tenderClosingDate-appelOffresDateCloture", "closingDate")))
            if _is_expired_deadline(deadline, ref_today):
                continue
            pub_date = _normalize_iso_date(_csv_first(row, ("publicationDate-datePublication", "publicationDate")))
            if pub_date:
                try:
                    if datetime.date.fromisoformat(pub_date) < min_pub:
                        continue
                except ValueError:
                    pass
            else:
                pub_date = ref_today.isoformat()

            desc = _csv_first(row, ("tenderDescription-descriptionAppelOffres-eng", "description-eng", "description"))
            unspsc = _split_codes(_csv_first(row, ("unspsc", "UNSPSC")))
            gsin = _split_codes(_csv_first(row, ("gsin-nibs", "gsin")))
            haystack = f"{title} {desc}"
            if not (
                any(c.startswith(("4320", "4321", "4322", "4323", "8111", "8116")) for c in unspsc)
                or any(c.upper().startswith(("D3", "N70")) for c in gsin)
                or IT_KEYWORD_RE.search(haystack)
            ):
                continue

            buyer = _csv_first(row, ("procurementEntityName-nomEntiteAchats-eng", "contractingEntityName-nomEntitContractante-eng")) or "Government of Canada"
            est_val = _parse_float(_csv_first(row, ("estimatedValue-valeurEstimee", "contractValue-valeurContrat")))
            src_url = _csv_first(row, ("noticeURL-URLavis-eng", "noticeURL-eng")) or res["url"]

            seen_ids.add(ext_id)
            notices.append(
                TenderNotice(
                    source=SOURCE_ID,
                    external_id=ext_id,
                    title=title,
                    buyer_name=buyer,
                    country="CAN",
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=est_val,
                    currency="CAD" if est_val is not None else None,
                    cpv_codes=sorted(set(unspsc + gsin)),
                    summary=_truncate_words(desc or title, max_len=1200),
                    source_url=src_url,
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break
    return notices
