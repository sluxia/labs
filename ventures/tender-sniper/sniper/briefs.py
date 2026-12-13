"""Deterministic Preference-Driven Tender Brief generator (Phase 1 English markets).

100% stdlib Python, $0 LLM cost. Produces neutral, objective Tender Briefs in
structured JSON and scannable Markdown, evaluated against an optional customer
MatchProfile so buyers make their own bid decisions. Strictly written to
backend-only output directories (never inside web/ or web/public/).
"""

from __future__ import annotations

import datetime
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sniper.engine import HIGH_VALUE_PATTERNS, fetch_top_tenders
from sniper.normalize import classify_categories, normalize_country

_SAFE_STEM_RE = re.compile(r"[^a-zA-Z0-9._-]+")

_EXPLICIT_FLAGS: dict[str, str] = {
    "GB": "🇬🇧",
    "UK": "🇬🇧",
    "IE": "🇮🇪",
    "AU": "🇦🇺",
    "CA": "🇨🇦",
    "EU": "🇪🇺",
    "US": "🇺🇸",
}

_MARKET_ALIASES: dict[str, str] = {
    "GB": "UK",
    "GBR": "UK",
    "UK": "UK",
    "IRL": "IE",
    "IE": "IE",
    "AUS": "AU",
    "AU": "AU",
    "CAN": "CA",
    "CA": "CA",
    "EU_EN": "EU",
    "EU": "EU",
    "USA": "US",
    "US": "US",
}

_URGENCY_LABELS: dict[str, str] = {
    "URGENT_7D": "Urgent (<= 7 days)",
    "NEAR_14D": "Near-term (8–14 days)",
    "STANDARD_30D": "Standard (15–30 days)",
    "LONG_30D_PLUS": "Long horizon (> 30 days)",
    "UNKNOWN": "Unknown deadline",
}


def _to_str_tuple(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",")]
        return tuple(item for item in items if item)
    if isinstance(raw, (list, tuple, set)):
        out: list[str] = []
        for item in raw:
            text = str(item).strip()
            if text:
                out.append(text)
        return tuple(out)
    return ()


def _to_optional_float(raw: Any) -> float | None:
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    return float(raw)


def _to_optional_int(raw: Any) -> int | None:
    if raw is None or raw == "" or isinstance(raw, bool):
        return None
    return int(raw)


@dataclass(frozen=True)
class MatchProfile:
    """Customer-defined preferences for evaluating tender alignment."""

    markets: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    min_value_eur: float | None = None
    max_value_eur: float | None = None
    min_days_remaining: int | None = None
    must_have_keywords: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> MatchProfile:
        """Build a MatchProfile from a JSON-compatible dictionary."""
        if not isinstance(data, dict):
            return cls()
        return cls(
            markets=_to_str_tuple(data.get("markets")),
            categories=_to_str_tuple(data.get("categories")),
            min_value_eur=_to_optional_float(data.get("min_value_eur")),
            max_value_eur=_to_optional_float(data.get("max_value_eur")),
            min_days_remaining=_to_optional_int(data.get("min_days_remaining")),
            must_have_keywords=_to_str_tuple(data.get("must_have_keywords")),
            exclude_keywords=_to_str_tuple(data.get("exclude_keywords")),
        )

    def is_configured(self) -> bool:
        """Return True if at least one preference criterion is set."""
        return any(
            (
                bool(self.markets),
                bool(self.categories),
                self.min_value_eur is not None,
                self.max_value_eur is not None,
                self.min_days_remaining is not None,
                bool(self.must_have_keywords),
                bool(self.exclude_keywords),
            )
        )


def _country_flag(country_code: str) -> str:
    code = (country_code or "").strip().upper()
    if code in _EXPLICIT_FLAGS:
        return _EXPLICIT_FLAGS[code]
    if len(code) == 2 and code.isalpha():
        return "".join(chr(0x1F1E6 + ord(ch) - ord("A")) for ch in code)
    return "🌐"


def _format_market(country_code: str, country_name: str, region: str) -> str:
    code = (country_code or "").strip().upper()
    name = (country_name or "").strip()
    reg = (region or "").strip().upper()
    if not name or not reg:
        norm_code, norm_name, norm_reg = normalize_country(code or reg)
        code = code or norm_code
        name = name or norm_name
        reg = reg or norm_reg
    flag = _country_flag(code)
    return f"{flag} {name} ({reg})"


def _normalize_market_token(token: str) -> str:
    cleaned = (token or "").strip().upper()
    return _MARKET_ALIASES.get(cleaned, cleaned)


def _word_boundary_match(keyword: str, haystack: str) -> bool:
    pattern = re.compile(rf"\b{re.escape(keyword.strip())}\b", re.IGNORECASE)
    return bool(pattern.search(haystack))


def _compute_days_remaining(tender: dict[str, Any], today: datetime.date | None = None) -> int | None:
    deadline_at = tender.get("deadline_at")
    if today is not None and isinstance(deadline_at, str) and deadline_at.strip():
        try:
            dl = datetime.date.fromisoformat(deadline_at.strip()[:10])
            return (dl - today).days
        except ValueError:
            pass

    raw_days = tender.get("days_remaining")
    if isinstance(raw_days, int) and not isinstance(raw_days, bool):
        return raw_days

    if isinstance(deadline_at, str) and deadline_at.strip():
        try:
            dl = datetime.date.fromisoformat(deadline_at.strip()[:10])
            ref = today or datetime.date.today()
            return (dl - ref).days
        except ValueError:
            return None
    return None


def _classify_urgency(days_remaining: int | None) -> str:
    if days_remaining is None:
        return "UNKNOWN"
    if days_remaining <= 7:
        return "URGENT_7D"
    if days_remaining <= 14:
        return "NEAR_14D"
    if days_remaining <= 30:
        return "STANDARD_30D"
    return "LONG_30D_PLUS"


def _build_budget_summary(budget: dict[str, Any] | None) -> dict[str, Any]:
    b = budget if isinstance(budget, dict) else {}
    amount = b.get("amount")
    currency = b.get("currency")
    amount_eur = b.get("amount_eur")
    band = str(b.get("band") or "undisclosed")

    if amount is None:
        return {
            "original": "Undisclosed",
            "currency": None,
            "amount": None,
            "amount_eur": None,
            "eur_display": "Undisclosed",
            "band": band,
            "display": f"Undisclosed [{band}]",
        }

    cur = str(currency or "EUR").upper()
    original = f"{cur} {float(amount):,.0f}"
    resolved_eur = float(amount_eur) if amount_eur is not None else (float(amount) if cur == "EUR" else None)
    eur_display = f"€{resolved_eur:,.0f}" if resolved_eur is not None else "N/A"
    if cur != "EUR" and resolved_eur is not None:
        display = f"{original} (~{eur_display}) [{band}]"
    else:
        display = f"{original} [{band}]"

    return {
        "original": original,
        "currency": cur,
        "amount": float(amount),
        "amount_eur": resolved_eur,
        "eur_display": eur_display,
        "band": band,
        "display": display,
    }


def _extract_capability_matches(tender: dict[str, Any]) -> dict[str, list[str]]:
    title = str(tender.get("title") or "")
    summary = str(tender.get("summary") or "")
    taxonomy = tender.get("taxonomy") if isinstance(tender.get("taxonomy"), dict) else {}
    cpv_codes = [str(c) for c in (taxonomy.get("cpv_codes") or [])]
    naics_codes = [str(c) for c in (taxonomy.get("naics_codes") or [])]
    categories = [str(c) for c in (taxonomy.get("categories") or [])]
    if not categories:
        categories = classify_categories(title, summary, cpv_codes, naics_codes)

    haystack = f"{title} {summary}"
    keywords = [kw for kw, pat in HIGH_VALUE_PATTERNS if pat.search(haystack)]

    return {
        "categories": categories,
        "keywords": keywords,
        "cpv_codes": cpv_codes,
        "naics_codes": naics_codes,
    }


def evaluate_match_profile(
    tender: dict[str, Any],
    profile: MatchProfile | None,
    days_remaining: int | None,
) -> dict[str, Any]:
    """Evaluate a tender against an optional customer MatchProfile."""
    if profile is None or not profile.is_configured():
        return {
            "configured": False,
            "matched_count": 0,
            "total_criteria": 0,
            "match_ratio": None,
            "summary": "No preferences set — showing full objective brief",
            "checks": [],
        }

    checks: list[dict[str, Any]] = []

    country_code = str(tender.get("country_code") or "").strip().upper()
    country_name = str(tender.get("country_name") or "").strip()
    region = str(tender.get("region") or "").strip().upper()
    if not country_code or not country_name or not region:
        norm_code, norm_name, norm_reg = normalize_country(country_code or region)
        country_code = country_code or norm_code
        country_name = country_name or norm_name
        region = region or norm_reg

    budget_summary = _build_budget_summary(tender.get("budget"))
    budget_eur = budget_summary["amount_eur"]
    capability_matches = _extract_capability_matches(tender)
    haystack = f"{tender.get('title') or ''} {tender.get('summary') or ''}"

    # 1. Markets
    if profile.markets:
        target_markets = {_normalize_market_token(m) for m in profile.markets}
        tender_markets = {
            _normalize_market_token(token)
            for token in (country_code, region)
            if token
        }
        matched = bool(target_markets & tender_markets)
        market_label = _format_market(country_code, country_name, region)
        detail = (
            f"Matches target market ({market_label})"
            if matched
            else f"{market_label} outside target markets ({', '.join(profile.markets)})"
        )
        checks.append(
            {
                "criterion": "markets",
                "label": "Market",
                "matched": matched,
                "detail": detail,
            }
        )

    # 2. Categories / Capabilities
    if profile.categories:
        target_cats = {c.strip().lower() for c in profile.categories if c.strip()}
        tender_cats = [c.strip().lower() for c in capability_matches["categories"] if c.strip()]
        overlap = [c for c in tender_cats if c in target_cats]
        matched = bool(overlap)
        detail = (
            f"Matches {', '.join(overlap)}"
            if matched
            else f"Tender categories ({', '.join(tender_cats) or 'none'}) outside target ({', '.join(profile.categories)})"
        )
        checks.append(
            {
                "criterion": "categories",
                "label": "Capabilities",
                "matched": matched,
                "detail": detail,
            }
        )

    # 3. Minimum value (EUR)
    if profile.min_value_eur is not None:
        if budget_eur is None:
            checks.append(
                {
                    "criterion": "min_value_eur",
                    "label": "Budget floor",
                    "matched": None,
                    "detail": "Budget undisclosed — verify in notice",
                }
            )
        elif budget_eur >= profile.min_value_eur:
            checks.append(
                {
                    "criterion": "min_value_eur",
                    "label": "Budget floor",
                    "matched": True,
                    "detail": f"€{budget_eur:,.0f} meets minimum €{profile.min_value_eur:,.0f}",
                }
            )
        else:
            checks.append(
                {
                    "criterion": "min_value_eur",
                    "label": "Budget floor",
                    "matched": False,
                    "detail": f"€{budget_eur:,.0f} below minimum €{profile.min_value_eur:,.0f}",
                }
            )

    # 4. Maximum value (EUR)
    if profile.max_value_eur is not None:
        if budget_eur is None:
            checks.append(
                {
                    "criterion": "max_value_eur",
                    "label": "Budget ceiling",
                    "matched": None,
                    "detail": "Budget undisclosed — verify in notice",
                }
            )
        elif budget_eur <= profile.max_value_eur:
            checks.append(
                {
                    "criterion": "max_value_eur",
                    "label": "Budget ceiling",
                    "matched": True,
                    "detail": f"€{budget_eur:,.0f} within ceiling €{profile.max_value_eur:,.0f}",
                }
            )
        else:
            checks.append(
                {
                    "criterion": "max_value_eur",
                    "label": "Budget ceiling",
                    "matched": False,
                    "detail": f"€{budget_eur:,.0f} exceeds ceiling €{profile.max_value_eur:,.0f}",
                }
            )

    # 5. Minimum lead time (days remaining)
    if profile.min_days_remaining is not None:
        if days_remaining is None:
            checks.append(
                {
                    "criterion": "min_days_remaining",
                    "label": "Lead time",
                    "matched": None,
                    "detail": "Deadline undisclosed — verify in notice",
                }
            )
        elif days_remaining >= profile.min_days_remaining:
            checks.append(
                {
                    "criterion": "min_days_remaining",
                    "label": "Lead time",
                    "matched": True,
                    "detail": f"{days_remaining} day(s) remaining meets {profile.min_days_remaining}-day minimum",
                }
            )
        else:
            checks.append(
                {
                    "criterion": "min_days_remaining",
                    "label": "Lead time",
                    "matched": False,
                    "detail": f"{days_remaining} day(s) remaining (below {profile.min_days_remaining}-day minimum)",
                }
            )

    # 6. Must-have keywords (word-boundary regex)
    if profile.must_have_keywords:
        found = [kw for kw in profile.must_have_keywords if _word_boundary_match(kw, haystack)]
        missing = [kw for kw in profile.must_have_keywords if kw not in found]
        matched = len(missing) == 0
        if matched:
            detail = f"Matched all required terms: {', '.join(found)}"
        elif found:
            detail = f"Matched {', '.join(found)}; missing {', '.join(missing)}"
        else:
            detail = f"Missing required terms: {', '.join(missing)}"
        checks.append(
            {
                "criterion": "must_have_keywords",
                "label": "Must-have keywords",
                "matched": matched,
                "detail": detail,
            }
        )

    # 7. Excluded keywords (word-boundary regex)
    if profile.exclude_keywords:
        triggered = [kw for kw in profile.exclude_keywords if _word_boundary_match(kw, haystack)]
        matched = len(triggered) == 0
        detail = (
            "No excluded terms detected"
            if matched
            else f"Contains excluded terms: {', '.join(triggered)}"
        )
        checks.append(
            {
                "criterion": "exclude_keywords",
                "label": "Excluded terms",
                "matched": matched,
                "detail": detail,
            }
        )

    total_criteria = len(checks)
    matched_count = sum(1 for c in checks if c["matched"] is True)
    unverified_count = sum(1 for c in checks if c["matched"] is None)
    match_ratio = round(matched_count / total_criteria, 4) if total_criteria else None

    if unverified_count > 0:
        summary = f"Matches {matched_count} of {total_criteria} criteria ({unverified_count} to verify)"
    else:
        summary = f"Matches {matched_count} of {total_criteria} criteria"

    return {
        "configured": True,
        "matched_count": matched_count,
        "total_criteria": total_criteria,
        "match_ratio": match_ratio,
        "summary": summary,
        "checks": checks,
    }


def _build_eligibility_checklist(
    country_code: str,
    region: str,
    language: str,
    deadline_urgency: str,
    days_remaining: int | None,
) -> list[dict[str, str]]:
    code = (country_code or "").strip().upper()
    reg = (region or "").strip().upper()
    checks: list[dict[str, str]] = []

    if code == "GB" or reg == "UK":
        checks.extend(
            [
                {
                    "item": "UK Find a Tender (FTS) / G-Cloud registration",
                    "status": "REQUIRED",
                    "detail": "Confirm active supplier account on UK FTS / Contracts Finder and verify whether G-Cloud or CCS framework membership is required.",
                },
                {
                    "item": "Cyber Essentials / UK GDPR readiness",
                    "status": "REQUIRED",
                    "detail": "Verify Cyber Essentials (or Cyber Essentials Plus) certification and UK GDPR / Data Protection Act 2018 compliance.",
                },
                {
                    "item": "UK Social Value Model (PPN 06/20)",
                    "status": "VERIFY",
                    "detail": "Prepare 10%+ Social Value response if buyer is a UK central government department.",
                },
            ]
        )
    elif code == "AU" or reg == "AU":
        checks.extend(
            [
                {
                    "item": "AusTender & DTA Digital Marketplace panel",
                    "status": "REQUIRED",
                    "detail": "Confirm active AusTender supplier registration and verify whether DTA Digital Marketplace / ICT panel membership applies.",
                },
                {
                    "item": "IRAP / ISM security & ABN readiness",
                    "status": "REQUIRED",
                    "detail": "Verify Australian Information Security Manual (ISM) / IRAP alignment and ABN or local delivery entity requirements.",
                },
            ]
        )
    elif code == "CA" or reg == "CA":
        checks.extend(
            [
                {
                    "item": "CanadaBuys / PWGSC-PSPC supplier registration",
                    "status": "REQUIRED",
                    "detail": "Confirm active CanadaBuys (SAP Ariba) supplier profile and Procurement Business Number (PBN).",
                },
                {
                    "item": "PSPC Contract Security Program clearance",
                    "status": "VERIFY",
                    "detail": "Check whether Reliability Status or Secret-level organizational/personnel security clearance is mandated.",
                },
                {
                    "item": "Canadian federal bilingual (EN/FR) compliance",
                    "status": "VERIFY",
                    "detail": "Confirm whether deliverables, UI, or support must be provided in both English and French.",
                },
            ]
        )
    elif code == "IE":
        checks.extend(
            [
                {
                    "item": "eTenders Ireland & ESPD qualification",
                    "status": "REQUIRED",
                    "detail": "Confirm active eTenders.gov.ie supplier account and prepare European Single Procurement Document (ESPD).",
                },
                {
                    "item": "Irish Revenue eTax Clearance & EU GDPR",
                    "status": "REQUIRED",
                    "detail": "Verify Irish Revenue Tax Clearance Access Number (TCAN) readiness and EU GDPR compliance.",
                },
            ]
        )
    elif code == "EU" or reg == "EU":
        checks.extend(
            [
                {
                    "item": "EU TED / national portal & ESPD qualification",
                    "status": "REQUIRED",
                    "detail": "Confirm registration on the buyer's national e-procurement portal and prepare the European Single Procurement Document (ESPD).",
                },
                {
                    "item": "EU cross-border language & GDPR check",
                    "status": "VERIFY",
                    "detail": "Confirm full tender dossier and bid submission are accepted in English and verify EU GDPR data-residency clauses.",
                },
            ]
        )
    else:
        checks.append(
            {
                "item": "Official portal supplier registration",
                "status": "REQUIRED",
                "detail": "Confirm supplier registration and local public procurement eligibility on the buyer portal.",
            }
        )

    lang = (language or "und").strip().lower()
    if lang == "en":
        checks.append(
            {
                "item": "Submission language",
                "status": "OK",
                "detail": "English-language notice confirmed (`en`).",
            }
        )
    else:
        checks.append(
            {
                "item": "Submission language",
                "status": "VERIFY",
                "detail": f"Notice language is `{lang}`; confirm whether English-language proposals are accepted.",
            }
        )

    if deadline_urgency == "UNKNOWN":
        checks.append(
            {
                "item": "Submission timeline",
                "status": "VERIFY",
                "detail": "Closing date not structured in feed; confirm exact submission deadline on official portal.",
            }
        )
    elif days_remaining is not None and days_remaining < 0:
        checks.append(
            {
                "item": "Submission timeline",
                "status": "ATTENTION",
                "detail": f"Published deadline elapsed {abs(days_remaining)} day(s) ago; verify whether an addendum or extension was issued.",
            }
        )
    elif deadline_urgency == "URGENT_7D":
        checks.append(
            {
                "item": "Submission timeline",
                "status": "ATTENTION",
                "detail": f"Short turnaround ({days_remaining} day(s) remaining); confirm bid team capacity for rapid preparation.",
            }
        )
    elif deadline_urgency == "NEAR_14D":
        checks.append(
            {
                "item": "Submission timeline",
                "status": "VERIFY",
                "detail": f"{days_remaining} days remaining; allow time for clarification questions and compliance documents.",
            }
        )
    else:
        checks.append(
            {
                "item": "Submission timeline",
                "status": "OK",
                "detail": f"{days_remaining} days remaining for technical proposal preparation and buyer Q&A.",
            }
        )

    return checks


def _build_notable_considerations(
    budget_summary: dict[str, Any],
    language: str,
    deadline_urgency: str,
    days_remaining: int | None,
    criteria_match: dict[str, Any],
) -> list[str]:
    notes: list[str] = []

    if days_remaining is None:
        notes.append("Closing date not structured in feed — confirm exact deadline on official portal.")
    elif days_remaining < 0:
        notes.append(
            f"Published deadline elapsed {abs(days_remaining)} day(s) ago — check official portal for extensions or addenda."
        )
    elif deadline_urgency == "URGENT_7D":
        notes.append(f"Short turnaround ({days_remaining} day(s) remaining).")
    elif deadline_urgency == "NEAR_14D":
        notes.append(f"Near-term closing window ({days_remaining} days remaining).")

    if budget_summary.get("amount") is None:
        notes.append("Estimated value not disclosed in notice.")

    lang = (language or "und").strip().lower()
    if lang != "en":
        notes.append(f"Notice language is `{lang}` — verify whether English-language submissions are accepted.")

    if criteria_match.get("configured"):
        for check in criteria_match.get("checks") or []:
            if check.get("matched") is False:
                notes.append(f"Preference variance ({check['label']}): {check['detail']}.")
            elif check.get("matched") is None:
                notes.append(f"Needs verification ({check['label']}): {check['detail']}.")

    if not notes:
        notes.append("No immediate timeline, budget, or language gaps identified in notice metadata.")

    return notes


def generate_brief(
    tender: dict[str, Any],
    today: datetime.date | None = None,
    profile: MatchProfile | None = None,
) -> dict[str, Any]:
    """Generate a deterministic, neutral Tender Brief dict from a UnifiedTenderV1 record."""
    uid = str(tender.get("uid") or "")
    slug = str(tender.get("slug") or "")
    title = str(tender.get("title") or "Untitled Tender")

    buyer_raw = tender.get("buyer")
    if isinstance(buyer_raw, dict):
        buyer = str(buyer_raw.get("name") or "Unknown Buyer")
    else:
        buyer = str(buyer_raw or "Unknown Buyer")

    country_code = str(tender.get("country_code") or "").strip().upper()
    country_name = str(tender.get("country_name") or "").strip()
    region = str(tender.get("region") or "").strip().upper()
    if not country_code or not country_name or not region:
        norm_code, norm_name, norm_reg = normalize_country(country_code or region)
        country_code = country_code or norm_code
        country_name = country_name or norm_name
        region = region or norm_reg

    market = _format_market(country_code, country_name, region)
    fit_score = int(tender.get("fit_score") or 0)
    days_remaining = _compute_days_remaining(tender, today=today)
    deadline_urgency = _classify_urgency(days_remaining)
    budget_summary = _build_budget_summary(tender.get("budget"))
    capability_matches = _extract_capability_matches(tender)
    language = str(tender.get("language") or "und")
    criteria_match = evaluate_match_profile(tender, profile=profile, days_remaining=days_remaining)
    eligibility_checklist = _build_eligibility_checklist(
        country_code=country_code,
        region=region,
        language=language,
        deadline_urgency=deadline_urgency,
        days_remaining=days_remaining,
    )
    notable_considerations = _build_notable_considerations(
        budget_summary=budget_summary,
        language=language,
        deadline_urgency=deadline_urgency,
        days_remaining=days_remaining,
        criteria_match=criteria_match,
    )
    scope_summary = (
        str(tender.get("summary") or "").strip()
        or "No scope summary provided in notice — inspect the official buyer notice for full specifications."
    )

    objective_facts = {
        "buyer": buyer,
        "market": market,
        "country_code": country_code,
        "region": region,
        "language": language,
        "budget": budget_summary,
        "deadline_at": tender.get("deadline_at"),
        "days_remaining": days_remaining,
        "deadline_urgency": deadline_urgency,
        "deadline_urgency_label": _URGENCY_LABELS.get(deadline_urgency, deadline_urgency),
        "categories": capability_matches["categories"],
        "keywords": capability_matches["keywords"],
        "cpv_codes": capability_matches["cpv_codes"],
        "naics_codes": capability_matches["naics_codes"],
    }

    return {
        "brief_type": "tender_brief",
        "uid": uid,
        "slug": slug,
        "title": title,
        "buyer": buyer,
        "market": market,
        "country_code": country_code,
        "region": region,
        "fit_score": fit_score,
        "criteria_match": criteria_match,
        "objective_facts": objective_facts,
        "scope_summary": scope_summary,
        "budget_summary": budget_summary,
        "deadline_at": tender.get("deadline_at"),
        "deadline_urgency": deadline_urgency,
        "days_remaining": days_remaining,
        "capability_matches": capability_matches,
        "eligibility_checklist": eligibility_checklist,
        "notable_considerations": notable_considerations,
        "portal_url": str(tender.get("portal_url") or ""),
    }


def render_brief_markdown(brief: dict[str, Any]) -> str:
    """Render a clean, scannable 1-page Markdown Tender Brief for backend delivery."""
    facts = brief.get("objective_facts") if isinstance(brief.get("objective_facts"), dict) else {}
    budget = facts.get("budget") or brief.get("budget_summary") or {}
    budget_display = budget.get("display", "Undisclosed [undisclosed]") if isinstance(budget, dict) else str(budget)

    urgency = str(facts.get("deadline_urgency") or brief.get("deadline_urgency") or "UNKNOWN")
    urgency_label = _URGENCY_LABELS.get(urgency, urgency)
    deadline_at = facts.get("deadline_at") or brief.get("deadline_at") or "Check official portal"
    days_remaining = facts.get("days_remaining", brief.get("days_remaining"))
    days_str = f"{days_remaining} day(s)" if isinstance(days_remaining, int) else "Unknown"

    categories_list = facts.get("categories") or (brief.get("capability_matches") or {}).get("categories") or []
    categories = ", ".join(f"`{c}`" for c in categories_list) or "`it-consulting`"
    keywords_list = facts.get("keywords") or (brief.get("capability_matches") or {}).get("keywords") or []
    keywords = ", ".join(f"`{k}`" for k in keywords_list) or "None detected"
    codes = [
        *(facts.get("cpv_codes") or (brief.get("capability_matches") or {}).get("cpv_codes") or []),
        *(facts.get("naics_codes") or (brief.get("capability_matches") or {}).get("naics_codes") or []),
    ]
    codes_str = ", ".join(f"`{c}`" for c in codes) if codes else "N/A"

    lines = [
        f"# Tender Brief — {brief.get('title', 'Untitled Tender')}",
        "",
    ]

    criteria_match = brief.get("criteria_match") if isinstance(brief.get("criteria_match"), dict) else {}
    if criteria_match.get("configured"):
        matched_count = criteria_match.get("matched_count", 0)
        total_criteria = criteria_match.get("total_criteria", 0)
        lines.extend(
            [
                f"## Your Criteria Match ({matched_count}/{total_criteria} met)",
                "",
            ]
        )
        for check in criteria_match.get("checks") or []:
            matched = check.get("matched")
            icon = "✓" if matched is True else ("✗" if matched is False else "?")
            label = str(check.get("label") or check.get("criterion") or "")
            detail = str(check.get("detail") or "")
            lines.append(f"- {icon} **{label}:** {detail}")
        lines.append("")

    lines.extend(
        [
            "## Objective Facts",
            "",
            "| Field | Value |",
            "| :--- | :--- |",
            f"| **Buyer** | {facts.get('buyer') or brief.get('buyer', 'Unknown Buyer')} |",
            f"| **Market** | {facts.get('market') or brief.get('market', '')} |",
            f"| **Budget** | {budget_display} |",
            f"| **Deadline** | {deadline_at} ({days_str}) |",
            f"| **Urgency** | `{urgency}` — {urgency_label} |",
            f"| **Categories** | {categories} |",
            f"| **Keywords** | {keywords} |",
            f"| **CPV / NAICS** | {codes_str} |",
            "",
            "## Scope Summary",
            "",
            str(brief.get("scope_summary") or ""),
            "",
            "## Market Readiness Checklist",
            "",
        ]
    )

    for check in brief.get("eligibility_checklist") or []:
        status = str(check.get("status") or "VERIFY").upper()
        box = "x" if status == "OK" else " "
        item = str(check.get("item") or "")
        detail = str(check.get("detail") or "")
        lines.append(f"- [{box}] **[{status}] {item}:** {detail}")

    lines.extend(
        [
            "",
            "## Notable Considerations",
            "",
        ]
    )

    for note in brief.get("notable_considerations") or []:
        lines.append(f"- {note}")

    lines.extend(
        [
            "",
            "## Official Notice",
            "",
            str(brief.get("portal_url") or ""),
            "",
        ]
    )
    return "\n".join(lines)


def _safe_stem(tender: dict[str, Any], index: int) -> str:
    raw = str(tender.get("slug") or tender.get("uid") or f"brief-{index}")
    cleaned = _SAFE_STEM_RE.sub("-", raw).strip("-.")
    return cleaned or f"brief-{index}"


def _assert_backend_only_path(out_dir: Path) -> None:
    resolved = out_dir.resolve()
    if any(part.lower() == "web" for part in resolved.parts):
        raise ValueError(
            f"Refusing to export backend-only tender briefs into web directory: {resolved}"
        )


def export_briefs(
    db_path: Path,
    out_dir: Path,
    min_score: int = 35,
    limit: int = 20,
    today: datetime.date | None = None,
    profile: MatchProfile | None = None,
) -> list[dict[str, Any]]:
    """Export backend-only Markdown & JSON Tender Briefs into `out_dir / 'briefs'`."""
    _assert_backend_only_path(out_dir)

    tenders = fetch_top_tenders(db_path=db_path, limit=limit, min_score=min_score)
    briefs_dir = out_dir / "briefs"
    briefs_dir.mkdir(parents=True, exist_ok=True)

    exported: list[dict[str, Any]] = []
    index_items: list[dict[str, Any]] = []

    for idx, tender in enumerate(tenders, 1):
        brief = generate_brief(tender, today=today, profile=profile)
        stem = _safe_stem(tender, idx)
        md_name = f"{stem}.md"
        json_name = f"{stem}.json"

        (briefs_dir / md_name).write_text(render_brief_markdown(brief), encoding="utf-8")
        (briefs_dir / json_name).write_text(json.dumps(brief, indent=2, ensure_ascii=False), encoding="utf-8")

        exported.append(brief)
        cm = brief["criteria_match"]
        index_items.append(
            {
                "uid": brief["uid"],
                "slug": brief["slug"],
                "brief_type": brief["brief_type"],
                "market": brief["market"],
                "deadline_urgency": brief["deadline_urgency"],
                "criteria_match_summary": cm["summary"],
                "criteria_matched": cm["matched_count"],
                "criteria_total": cm["total_criteria"],
                "markdown_file": md_name,
                "json_file": json_name,
            }
        )

    index_payload = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "total_briefs": len(exported),
        "min_score": min_score,
        "limit": limit,
        "profile_configured": bool(profile and profile.is_configured()),
        "briefs": index_items,
    }
    (briefs_dir / "index.json").write_text(
        json.dumps(index_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return exported
