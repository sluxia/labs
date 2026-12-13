"""Ireland Portal 1/5: EU TED v3 Ireland Contract Notices (api.ted.europa.eu)."""

from __future__ import annotations

from sniper.connectors import TenderNotice, fetch_ie_ted

SOURCE_ID = "IE_TED"
MARKET = "ie"
DOMAIN = "api.ted.europa.eu"
ENABLED = True


def fetch(*, days_back: int = 90, limit: int = 120) -> list[TenderNotice]:
    return fetch_ie_ted(days_back=days_back, limit=limit)
