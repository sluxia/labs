"""Deterministic 3-tier cross-portal deduplication and richest-field merging.

Prevents duplicate tender notices from leaking into SQLite or public pages when
the same contract is syndicated across multiple portals (e.g., UK Find a Tender +
UK Contracts Finder, EU TED + Ireland eTenders, CanadaBuys CSV + Open Canada CKAN)
or re-issued as an amendment with a new notice ID.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, replace
from typing import Any

from sniper.connectors import TenderNotice

# Higher priority = preferred canonical record when merging duplicates across portals.
SOURCE_AUTHORITY: dict[str, int] = {
    "UK_FTS": 100,
    "UK_CF": 90,
    "UK_SCOTLAND_PCS": 88,
    "UK_SELL2WALES": 88,
    "UK_ETENDERS_NI": 85,
    "EU_TED": 95,
    "EU_TED_PIN": 82,
    "EU_TED_UTILITIES": 86,
    "EU_DOFFIN_NO": 84,
    "EU_UNGM": 80,
    "IE_TED": 94,
    "IE_ETENDERS": 90,
    "IE_ETENDERS_DPS": 85,
    "IE_TED_PIN": 82,
    "IE_DATA_GOV": 78,
    "AU_AUSTENDER": 95,
    "AU_VIC": 90,
    "AU_ACT": 88,
    "AU_SA": 88,
    "AU_TAS": 86,
    "CA_CANADABUYS": 95,
    "CA_OPEN_CANADA": 90,
    "CA_TORONTO": 86,
    "CA_QUEBEC_SEAO": 86,
    "CA_ALBERTA_APC": 86,
}

# Extracts explicit procurement reference codes embedded in titles (e.g. CA18812, RFP2026-ERMS, CFT 4049, AG3952C).
TITLE_REF_RE = re.compile(
    r"^(?:(?:CFT|RFT|RFP|RFQ|ITT|PIN|ATM|PROCF|TII|WS|HCC|TRCD|FSCS|ICT|CA)\s*[-_:#]?\s*[A-Z0-9][A-Z0-9._/\-]{2,24}|[A-Z]{2,5}\d{3,8}[A-Z0-9\-]*)\b",
    re.IGNORECASE,
)

# Strips leading location / reference / TED CPV prefixes before title fingerprinting.
PREFIX_STRIP_PATTERNS = (
    re.compile(r"^[A-Z]{2}-[A-Za-z\s]+:\s*", re.IGNORECASE),  # GB-Middlesbrough: ...
    re.compile(r"^(?:[A-Z]{2,6}[\-_]?\d[\w\-/]{1,20})\s*[-–—:]\s*", re.IGNORECASE),  # CA18812 - ...
    re.compile(r"^[A-Za-z\s]+\s+[–—-]\s+[^–—-]{4,80}\s+[–—-]\s+"),  # Ireland – Software services – Actual Title
)

STOP_WORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "that", "this", "provision",
    "supply", "services", "service", "contract", "tender", "framework", "system",
    "systems", "solution", "solutions", "notice", "request", "public", "national",
    "support", "delivery", "implementation", "management", "platform",
})

NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass(slots=True)
class DedupStats:
    input_count: int
    output_count: int
    merged_count: int
    merged_by_tier: dict[str, int]


def _norm_country(raw: str) -> str:
    c = (raw or "").strip().upper()
    mapping = {"GBR": "GB", "UK": "GB", "IRL": "IE", "AUS": "AU", "CAN": "CA", "USA": "US"}
    return mapping.get(c, c[:2] if len(c) >= 2 else "XX")


def _norm_buyer(raw: str) -> str:
    text = NON_ALNUM_RE.sub(" ", (raw or "").lower()).strip()
    for suffix in (" limited", " ltd", " council", " authority", " department", " agency", " government"):
        if text.endswith(suffix) and len(text) > len(suffix) + 4:
            text = text[: -len(suffix)].strip()
    return text[:48]


def _strip_title_prefixes(title: str) -> str:
    t = (title or "").strip()
    for pat in PREFIX_STRIP_PATTERNS:
        t = pat.sub("", t).strip()
    return t


def _norm_title(title: str) -> str:
    cleaned = _strip_title_prefixes(title)
    return NON_ALNUM_RE.sub(" ", cleaned.lower()).strip()


def _title_tokens(title: str) -> set[str]:
    norm = _norm_title(title)
    return {tok for tok in norm.split() if len(tok) >= 3 and tok not in STOP_WORDS}


def _extract_reference(notice: TenderNotice) -> str | None:
    m = TITLE_REF_RE.match((notice.title or "").strip())
    if m:
        ref = NON_ALNUM_RE.sub("", m.group(0).lower())
        if len(ref) >= 5 and any(ch.isdigit() for ch in ref):
            return ref
    return None


def _deadlines_compatible(d1: str | None, d2: str | None, max_gap_days: int = 14) -> bool:
    if not d1 or not d2:
        return True
    try:
        dt1 = datetime.date.fromisoformat(d1[:10])
        dt2 = datetime.date.fromisoformat(d2[:10])
        return abs((dt1 - dt2).days) <= max_gap_days
    except ValueError:
        return True


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _merge_pair(primary: TenderNotice, secondary: TenderNotice) -> TenderNotice:
    """Merge two notices representing the same tender, preserving richest metadata."""
    p_rank = SOURCE_AUTHORITY.get(primary.source, 50)
    s_rank = SOURCE_AUTHORITY.get(secondary.source, 50)

    # Prefer higher-authority source; tie-break by having budget, then longer summary.
    if (s_rank, secondary.estimated_value is not None, len(secondary.summary or "")) > (
        p_rank,
        primary.estimated_value is not None,
        len(primary.summary or ""),
    ):
        winner, donor = secondary, primary
    else:
        winner, donor = primary, secondary

    merged_cpvs = sorted({*(winner.cpv_codes or []), *(donor.cpv_codes or [])})
    est_val = winner.estimated_value if winner.estimated_value is not None else donor.estimated_value
    currency = winner.currency if winner.estimated_value is not None else donor.currency

    # Prefer latest valid deadline (amendments often extend closing dates).
    deadline = winner.deadline_date or donor.deadline_date
    if winner.deadline_date and donor.deadline_date:
        deadline = max(winner.deadline_date, donor.deadline_date)

    summary = winner.summary if len(winner.summary or "") >= len(donor.summary or "") else donor.summary
    buyer = winner.buyer_name
    if buyer.lower().endswith("public buyer") and donor.buyer_name and not donor.buyer_name.lower().endswith("public buyer"):
        buyer = donor.buyer_name

    return replace(
        winner,
        buyer_name=buyer,
        deadline_date=deadline,
        estimated_value=est_val,
        currency=currency,
        cpv_codes=merged_cpvs,
        summary=summary,
    )


def deduplicate_notices(notices: list[TenderNotice]) -> tuple[list[TenderNotice], DedupStats]:
    """Deduplicate TenderNotices across portals and amendments in 3 deterministic tiers."""
    clusters: list[dict[str, Any]] = []
    by_exact_id: dict[tuple[str, str], int] = {}
    by_ref: dict[tuple[str, str], int] = {}
    by_fingerprint: dict[tuple[str, str, str], int] = {}
    by_country_buyer: dict[tuple[str, str], list[int]] = {}
    merged_by_tier: dict[str, int] = {"exact_id": 0, "reference": 0, "fingerprint": 0, "jaccard": 0}

    for notice in notices:
        cc = _norm_country(notice.country)
        buyer = _norm_buyer(notice.buyer_name)
        norm_t = _norm_title(notice.title)
        tokens = _title_tokens(notice.title)
        ref = _extract_reference(notice)

        match_idx: int | None = None
        match_tier: str | None = None

        # Tier 0: Exact (source, external_id)
        exact_key = (notice.source, notice.external_id)
        if exact_key in by_exact_id:
            match_idx = by_exact_id[exact_key]
            match_tier = "exact_id"

        # Tier 1: Exact procurement reference within same country + compatible deadline
        if match_idx is None and ref:
            ref_key = (cc, ref)
            cand_idx = by_ref.get(ref_key)
            if cand_idx is not None and _deadlines_compatible(clusters[cand_idx]["notice"].deadline_date, notice.deadline_date):
                match_idx = cand_idx
                match_tier = "reference"

        # Tier 2: Normalized (country, buyer, stripped title) fingerprint
        fp_key = (cc, buyer, norm_t[:60]) if buyer and len(norm_t) >= 12 else None
        if match_idx is None and fp_key and fp_key in by_fingerprint:
            cand_idx = by_fingerprint[fp_key]
            if _deadlines_compatible(clusters[cand_idx]["notice"].deadline_date, notice.deadline_date):
                match_idx = cand_idx
                match_tier = "fingerprint"

        # Tier 3: High-threshold token Jaccard (>= 0.85) within same country + same buyer
        if match_idx is None and buyer and len(tokens) >= 4:
            for cand_idx in by_country_buyer.get((cc, buyer), []):
                cand = clusters[cand_idx]
                if not _deadlines_compatible(cand["notice"].deadline_date, notice.deadline_date):
                    continue
                if _jaccard(tokens, cand["tokens"]) >= 0.85:
                    match_idx = cand_idx
                    match_tier = "jaccard"
                    break

        if match_idx is not None and match_tier is not None:
            merged_notice = _merge_pair(clusters[match_idx]["notice"], notice)
            clusters[match_idx]["notice"] = merged_notice
            clusters[match_idx]["tokens"] |= tokens
            clusters[match_idx]["sources"].add(notice.source)
            merged_by_tier[match_tier] += 1
            by_exact_id[exact_key] = match_idx
            if ref:
                by_ref[(cc, ref)] = match_idx
            if fp_key:
                by_fingerprint[fp_key] = match_idx
            continue

        idx = len(clusters)
        clusters.append({"notice": notice, "tokens": set(tokens), "sources": {notice.source}})
        by_exact_id[exact_key] = idx
        if ref:
            by_ref[(cc, ref)] = idx
        if fp_key:
            by_fingerprint[fp_key] = idx
        if buyer:
            by_country_buyer.setdefault((cc, buyer), []).append(idx)

    deduped = [c["notice"] for c in clusters]
    stats = DedupStats(
        input_count=len(notices),
        output_count=len(deduped),
        merged_count=len(notices) - len(deduped),
        merged_by_tier=merged_by_tier,
    )
    return deduped, stats
