"""Australia Portal 1/5: AusTender Federal Government (tenders.gov.au)."""

from __future__ import annotations

from sniper.connectors import TenderNotice, fetch_au_austender

SOURCE_ID = "AU_AUSTENDER"
MARKET = "au"
DOMAIN = "www.tenders.gov.au"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 120) -> list[TenderNotice]:
    return fetch_au_austender(days_back=days_back, limit=limit)
