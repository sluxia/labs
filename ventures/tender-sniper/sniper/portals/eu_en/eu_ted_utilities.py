"""EU English Portal 3/5: EU TED v3 Computer Hardware, Systems & Utilities IT Notices."""

from __future__ import annotations

from sniper.connectors import TenderNotice
from sniper.platforms.ted_v3 import fetch_ted_v3_query

SOURCE_ID = "EU_TED_UTILITIES"
MARKET = "eu_en"
DOMAIN = "api.ted.europa.eu"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 80) -> list[TenderNotice]:
    return fetch_ted_v3_query(
        source=SOURCE_ID,
        cpv_expr="(classification-cpv=302* OR classification-cpv=488* OR classification-cpv=722*)",
        notice_type_expr="(notice-type=cn-standard OR notice-type=cn-desg)",
        days_back=days_back,
        limit=limit,
        max_pages=2,
    )
