"""Ireland Portal 2/5: eTenders Ireland Public Portal (etenders.gov.ie)."""

from __future__ import annotations

from sniper.connectors import TenderNotice, fetch_ie_etenders

SOURCE_ID = "IE_ETENDERS"
MARKET = "ie"
DOMAIN = "www.etenders.gov.ie"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 120) -> list[TenderNotice]:
    return fetch_ie_etenders(days_back=days_back, limit=limit)
