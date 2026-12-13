"""UK Portal 1/5: GOV.UK Find a Tender Service (find-tender.service.gov.uk)."""

from __future__ import annotations

from sniper.connectors import TenderNotice, fetch_uk_find_a_tender

SOURCE_ID = "UK_FTS"
MARKET = "uk"
DOMAIN = "www.find-tender.service.gov.uk"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 120) -> list[TenderNotice]:
    return fetch_uk_find_a_tender(days_back=days_back, limit=limit)
