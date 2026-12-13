"""Australia Portal 3/5: Tenders ACT Government (tenders.act.gov.au)."""

from __future__ import annotations

from sniper.connectors import TenderNotice
from sniper.platforms.readytech_tenders import fetch_readytech_au_portal

SOURCE_ID = "AU_ACT"
MARKET = "au"
DOMAIN = "www.tenders.act.gov.au"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 60) -> list[TenderNotice]:
    return fetch_readytech_au_portal(
        source=SOURCE_ID,
        base_url="https://www.tenders.act.gov.au",
        default_buyer="ACT Government",
        max_pages=3,
        limit=limit,
    )
