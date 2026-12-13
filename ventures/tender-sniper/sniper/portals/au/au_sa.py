"""Australia Portal 4/5: SA Tenders and Contracts (tenders.sa.gov.au)."""

from __future__ import annotations

from sniper.connectors import TenderNotice
from sniper.platforms.readytech_tenders import fetch_readytech_au_portal

SOURCE_ID = "AU_SA"
MARKET = "au"
DOMAIN = "www.tenders.sa.gov.au"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 60) -> list[TenderNotice]:
    return fetch_readytech_au_portal(
        source=SOURCE_ID,
        base_url="https://www.tenders.sa.gov.au",
        default_buyer="Government of South Australia",
        max_pages=3,
        limit=limit,
    )
