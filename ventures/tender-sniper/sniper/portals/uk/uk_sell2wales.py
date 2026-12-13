"""UK Portal 4/5: Sell2Wales OCDS API (api.sell2wales.gov.wales)."""

from __future__ import annotations

from sniper.connectors import TenderNotice
from sniper.platforms.ocds_pcs import fetch_devolved_uk_ocds

SOURCE_ID = "UK_SELL2WALES"
MARKET = "uk"
DOMAIN = "api.sell2wales.gov.wales"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 80) -> list[TenderNotice]:
    return fetch_devolved_uk_ocds(
        source=SOURCE_ID,
        api_base="https://api.sell2wales.gov.wales/v1/Notices",
        portal_notice_base="https://www.sell2wales.gov.wales/search/show/search_view.aspx?ID=",
        default_buyer="Welsh Public Buyer",
        days_back=days_back,
        limit=limit,
    )
