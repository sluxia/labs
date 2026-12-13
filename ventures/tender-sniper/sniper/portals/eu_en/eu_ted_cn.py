"""EU English Portal 1/5: EU TED v3 Standard Contract Notices (api.ted.europa.eu)."""

from __future__ import annotations

from sniper.connectors import TenderNotice, fetch_eu_ted

SOURCE_ID = "EU_TED"
MARKET = "eu_en"
DOMAIN = "api.ted.europa.eu"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 120) -> list[TenderNotice]:
    return fetch_eu_ted(days_back=days_back, limit=limit)
