"""Registry of all Phase 1 per-domain tender portal modules (minimum 5 per market).

To disable or remove any portal, remove or comment out its single entry in
`PHASE_1_PORTALS` (or set `ENABLED = False` inside its dedicated domain file).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from sniper.connectors import TenderNotice
from sniper.portals.au import au_act, au_austender, au_nt, au_sa, au_tas, au_vic
from sniper.portals.ca import (
    ca_canadabuys_csv,
    ca_open_canada_ckan,
    ca_quebec_seao,
    ca_sasktenders,
    ca_toronto_ckan,
)
from sniper.portals.eu_en import (
    eu_ec_sedia,
    eu_oecd,
    eu_ted_cn,
    eu_ted_utilities,
    eu_ungm_intl,
)
from sniper.portals.ie import (
    ie_data_gov_ckan,
    ie_etenders,
    ie_etenders_it,
    ie_ted,
    ie_ted_pin,
)
from sniper.portals.uk import (
    uk_contracts_finder,
    uk_etenders_ni,
    uk_fts,
    uk_scotland_pcs,
    uk_sell2wales,
)


@dataclass(frozen=True, slots=True)
class PortalSpec:
    source_id: str
    market: str
    domain: str
    fetch: Callable[..., list[TenderNotice]]
    enabled: bool = True


def _spec(mod: Any) -> PortalSpec:
    return PortalSpec(
        source_id=mod.SOURCE_ID,
        market=mod.MARKET,
        domain=mod.DOMAIN,
        fetch=mod.fetch,
        enabled=bool(getattr(mod, "ENABLED", True)),
    )


# 25 dedicated per-domain portal files (5 per Phase 1 Rich English market).
PHASE_1_PORTALS: tuple[PortalSpec, ...] = (
    # UK (5)
    _spec(uk_fts),
    _spec(uk_contracts_finder),
    _spec(uk_scotland_pcs),
    _spec(uk_sell2wales),
    _spec(uk_etenders_ni),
    # Ireland (5)
    _spec(ie_ted),
    _spec(ie_etenders),
    _spec(ie_etenders_it),
    _spec(ie_ted_pin),
    _spec(ie_data_gov_ckan),
    # Australia (6 distinct federal + state/territory domains)
    _spec(au_austender),
    _spec(au_vic),
    _spec(au_act),
    _spec(au_sa),
    _spec(au_tas),
    _spec(au_nt),
    # Canada (5 distinct federal + provincial + municipal domains)
    _spec(ca_canadabuys_csv),
    _spec(ca_open_canada_ckan),
    _spec(ca_sasktenders),
    _spec(ca_toronto_ckan),
    _spec(ca_quebec_seao),
    # EU English (5 distinct European & international domains)
    _spec(eu_ted_cn),
    _spec(eu_ec_sedia),
    _spec(eu_ted_utilities),
    _spec(eu_oecd),
    _spec(eu_ungm_intl),
)


def get_enabled_portals(markets: set[str] | None = None) -> list[PortalSpec]:
    """Return enabled Phase 1 portals, optionally filtered by market slug."""
    out = [p for p in PHASE_1_PORTALS if p.enabled]
    if markets:
        allowed = {m.lower() for m in markets}
        out = [p for p in out if p.market in allowed]
    return out
