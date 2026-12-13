"""UK Portal 2/5: GOV.UK Contracts Finder (contractsfinder.service.gov.uk)."""

from __future__ import annotations

from sniper.connectors import TenderNotice, fetch_uk_contracts_finder

SOURCE_ID = "UK_CF"
MARKET = "uk"
DOMAIN = "www.contractsfinder.service.gov.uk"
ENABLED = True


def fetch(*, days_back: int = 60, limit: int = 120) -> list[TenderNotice]:
    return fetch_uk_contracts_finder(days_back=days_back, limit=limit)
