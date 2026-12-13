"""UK Portal 3/5: Public Contracts Scotland OCDS API (api.publiccontractsscotland.gov.uk)."""

from __future__ import annotations

from sniper.connectors import TenderNotice
from sniper.platforms.ocds_pcs import fetch_devolved_uk_ocds

SOURCE_ID = "UK_SCOTLAND_PCS"
MARKET = "uk"
DOMAIN = "api.publiccontractsscotland.gov.uk"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 80) -> list[TenderNotice]:
    return fetch_devolved_uk_ocds(
        source=SOURCE_ID,
        api_base="https://api.publiccontractsscotland.gov.uk/v1/Notices",
        portal_notice_base="https://www.publiccontractsscotland.gov.uk/search/show/search_view.aspx?ID=",
        default_buyer="Scottish Public Buyer",
        days_back=days_back,
        limit=limit,
    )
