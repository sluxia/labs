"""Australia Portal 2/5: Buying for Victoria State Tenders (tenders.vic.gov.au)."""

from __future__ import annotations

from sniper.connectors import TenderNotice
from sniper.platforms.readytech_tenders import fetch_readytech_au_portal

SOURCE_ID = "AU_VIC"
MARKET = "au"
DOMAIN = "www.tenders.vic.gov.au"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 80) -> list[TenderNotice]:
    return fetch_readytech_au_portal(
        source=SOURCE_ID,
        base_url="https://www.tenders.vic.gov.au",
        default_buyer="Victorian Government Agency",
        max_pages=4,
        limit=limit,
    )
