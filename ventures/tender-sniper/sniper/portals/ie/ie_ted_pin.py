"""Ireland Portal 3/5: EU TED v3 Ireland Prior Information & Call-for-Competition Notices."""

from __future__ import annotations

from sniper.connectors import TenderNotice
from sniper.platforms.ted_v3 import fetch_ted_v3_query

SOURCE_ID = "IE_TED_PIN"
MARKET = "ie"
DOMAIN = "api.ted.europa.eu"
ENABLED = True


def fetch(*, days_back: int = 90, limit: int = 60) -> list[TenderNotice]:
    return fetch_ted_v3_query(
        source=SOURCE_ID,
        cpv_expr="(classification-cpv=72* OR classification-cpv=48* OR classification-cpv=302*)",
        notice_type_expr="(notice-type=pin-cfc-standard OR notice-type=pin-only OR notice-type=cn-social)",
        buyer_country="IRL",
        days_back=max(days_back, 90),
        limit=limit,
        max_pages=2,
    )
