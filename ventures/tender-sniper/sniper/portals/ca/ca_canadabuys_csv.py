"""Canada Portal 1/5: CanadaBuys Official Open Tender CSV (canadabuys.canada.ca)."""

from __future__ import annotations

from sniper.connectors import TenderNotice, fetch_ca_canadabuys

SOURCE_ID = "CA_CANADABUYS"
MARKET = "ca"
DOMAIN = "canadabuys.canada.ca"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 120) -> list[TenderNotice]:
    return fetch_ca_canadabuys(days_back=days_back, limit=limit)
