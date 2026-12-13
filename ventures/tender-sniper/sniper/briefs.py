"""Deterministic 1-page Go/No-Go Brief generator for Tender Sniper (Phase 1 English markets).

100% stdlib Python, $0 LLM cost. Produces structured JSON and scannable Markdown
Go/No-Go briefs for Pro ($79/mo) email/MCP delivery, strictly written to backend-only
output directories (never inside web/ or web/public/).
"""

from __future__ import annotations

import datetime
import json
import re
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

_VERDICT_LABELS: dict[str, str] = {
    "STRONG_GO": "STRONG GO",
    "REVIEW": "REVIEW",
    "PASS": "PASS",
}

_URGENCY_LABELS: dict[str, str] = {
    "URGENT_7D": "Urgent (<= 7 days)",
    "NEAR_14D": "Near-term (8–14 days)",
    "STANDARD_30D": "Standard (15–30 days)",
    "LONG_30D_PLUS": "Long horizon (> 30 days)",
    "UNKNOWN": "Unknown deadline",
}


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


def _compute_verdict(tender: dict[str, Any], fit_score: int, days_remaining: int | None) -> str:
    if tender.get("status") == "expired" or (days_remaining is not None and days_remaining < 0):
        return "PASS"
    if fit_score >= 75:
        return "STRONG_GO"
    if fit_score >= 50:
        return "REVIEW"
    return "PASS"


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
    eur_display = f"€{float(amount_eur):,.0f}" if amount_eur is not None else "N/A"
    if cur != "EUR" and amount_eur is not None:
        display = f"{original} (~{eur_display}) [{band}]"
    else:
        display = f"{original} [{band}]"

    return {
        "original": original,
        "currency": cur,
        "amount": float(amount),
        "amount_eur": float(amount_eur) if amount_eur is not None else None,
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
                "item": "Deadline feasibility",
                "status": "VERIFY",
                "detail": "Closing date not structured in feed; confirm exact submission deadline on official portal immediately.",
            }
        )
    elif days_remaining is not None and days_remaining < 0:
        checks.append(
            {
                "item": "Deadline feasibility",
                "status": "RISK",
                "detail": f"Deadline passed {abs(days_remaining)} day(s) ago; verify whether an addendum or extension was issued.",
            }
        )
    elif deadline_urgency == "URGENT_7D":
        checks.append(
            {
                "item": "Deadline feasibility",
                "status": "RISK",
                "detail": f"Only {days_remaining} day(s) remaining; confirm bid team capacity for rapid turnaround before committing.",
            }
        )
    elif deadline_urgency == "NEAR_14D":
        checks.append(
            {
                "item": "Deadline feasibility",
                "status": "VERIFY",
                "detail": f"{days_remaining} days remaining; initiate clarification questions and compliance paperwork immediately.",
            }
        )
    else:
        checks.append(
            {
                "item": "Deadline feasibility",
                "status": "OK",
                "detail": f"{days_remaining} days remaining — sufficient runway for full technical proposal and Q&A.",
            }
        )

    return checks


def _build_rationale(
    verdict: str,
    fit_score: int,
    market: str,
    budget_summary: dict[str, Any],
    capability_matches: dict[str, list[str]],
    deadline_urgency: str,
    days_remaining: int | None,
    score_reasons: list[str],
) -> str:
    cats = ", ".join(capability_matches["categories"]) or "it-consulting"
    kws = ", ".join(capability_matches["keywords"][:4])
    kw_clause = f" matching keywords ({kws})" if kws else ""
    if days_remaining is None:
        timing = "with an unstructured deadline (verify on portal)"
    elif days_remaining < 0:
        timing = f"but the deadline expired {abs(days_remaining)} day(s) ago"
    else:
        timing = f"with {days_remaining} day(s) remaining ({deadline_urgency})"

    if verdict == "STRONG_GO":
        lead = f"Strong Go ({fit_score}/100): High-fit {market} opportunity in {cats}{kw_clause}."
    elif verdict == "REVIEW":
        lead = f"Review ({fit_score}/100): Moderate-fit {market} opportunity in {cats}{kw_clause}."
    else:
        lead = f"Pass ({fit_score}/100): Low-fit or non-actionable {market} notice in {cats}."

    budget_clause = f"Budget is {budget_summary['display']}, {timing}."
    reasons_clause = f" Key signals: {'; '.join(score_reasons[:4])}." if score_reasons else ""
    return f"{lead} {budget_clause}{reasons_clause}".strip()


def generate_gonogo_brief(tender: dict[str, Any], today: datetime.date | None = None) -> dict[str, Any]:
    """Generate a deterministic 1-page Go/No-Go brief dict from a UnifiedTenderV1 record."""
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
    verdict = _compute_verdict(tender, fit_score=fit_score, days_remaining=days_remaining)
    budget_summary = _build_budget_summary(tender.get("budget"))
    capability_matches = _extract_capability_matches(tender)
    language = str(tender.get("language") or "und")
    eligibility_checklist = _build_eligibility_checklist(
        country_code=country_code,
        region=region,
        language=language,
        deadline_urgency=deadline_urgency,
        days_remaining=days_remaining,
    )
    score_reasons = [str(r) for r in (tender.get("score_reasons") or [])]
    rationale = _build_rationale(
        verdict=verdict,
        fit_score=fit_score,
        market=market,
        budget_summary=budget_summary,
        capability_matches=capability_matches,
        deadline_urgency=deadline_urgency,
        days_remaining=days_remaining,
        score_reasons=score_reasons,
    )

    return {
        "uid": uid,
        "slug": slug,
        "title": title,
        "buyer": buyer,
        "market": market,
        "country_code": country_code,
        "region": region,
        "verdict": verdict,
        "fit_score": fit_score,
        "budget_summary": budget_summary,
        "deadline_at": tender.get("deadline_at"),
        "deadline_urgency": deadline_urgency,
        "days_remaining": days_remaining,
        "capability_matches": capability_matches,
        "eligibility_checklist": eligibility_checklist,
        "rationale": rationale,
        "portal_url": str(tender.get("portal_url") or ""),
    }


def render_brief_markdown(brief: dict[str, Any]) -> str:
    """Render a scannable 1-page Markdown Go/No-Go brief for Pro email/MCP delivery."""
    verdict = str(brief.get("verdict") or "PASS")
    verdict_label = _VERDICT_LABELS.get(verdict, verdict)
    budget = brief.get("budget_summary") or {}
    budget_display = budget.get("display", "Undisclosed [undisclosed]") if isinstance(budget, dict) else str(budget)

    urgency = str(brief.get("deadline_urgency") or "UNKNOWN")
    urgency_label = _URGENCY_LABELS.get(urgency, urgency)
    deadline_at = brief.get("deadline_at") or "Check official portal"
    days_remaining = brief.get("days_remaining")
    days_str = f"{days_remaining} day(s)" if isinstance(days_remaining, int) else "Unknown"

    caps = brief.get("capability_matches") or {}
    categories = ", ".join(f"`{c}`" for c in (caps.get("categories") or [])) or "`it-consulting`"
    keywords = ", ".join(f"`{k}`" for k in (caps.get("keywords") or [])) or "None matched"
    codes = [*(caps.get("cpv_codes") or []), *(caps.get("naics_codes") or [])]
    codes_str = ", ".join(f"`{c}`" for c in codes) if codes else "N/A"

    lines = [
        f"# Go/No-Go Brief: {brief.get('title', 'Untitled Tender')}",
        "",
        f"> **Verdict:** `{verdict}` ({verdict_label}) · **Fit Score:** **{brief.get('fit_score', 0)}/100** · **Market:** {brief.get('market', '')}",
        "",
        "## Opportunity Snapshot",
        "",
        "| Field | Value |",
        "| :--- | :--- |",
        f"| **UID** | `{brief.get('uid', '')}` |",
        f"| **Buyer** | {brief.get('buyer', 'Unknown Buyer')} |",
        f"| **Market** | {brief.get('market', '')} |",
        f"| **Budget** | {budget_display} |",
        f"| **Deadline** | {deadline_at} ({days_str} · `{urgency}` — {urgency_label}) |",
        f"| **Official Portal** | {brief.get('portal_url', '')} |",
        "",
        "## Executive Rationale",
        "",
        str(brief.get("rationale") or ""),
        "",
        "## Capability Matches",
        "",
        f"- **IT Categories:** {categories}",
        f"- **Matched Keywords:** {keywords}",
        f"- **CPV / NAICS Codes:** {codes_str}",
        "",
        "## Eligibility & Readiness Checklist",
        "",
    ]

    for check in brief.get("eligibility_checklist") or []:
        status = str(check.get("status") or "VERIFY").upper()
        box = "x" if status == "OK" else " "
        item = str(check.get("item") or "")
        detail = str(check.get("detail") or "")
        lines.append(f"- [{box}] **[{status}] {item}:** {detail}")

    lines.extend(
        [
            "",
            "---",
            f"**Official Buyer Notice:** {brief.get('portal_url', '')}",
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
            f"Refusing to export backend-only Go/No-Go briefs into web directory: {resolved}"
        )


def export_briefs(
    db_path: Path,
    out_dir: Path,
    min_score: int = 35,
    limit: int = 20,
    today: datetime.date | None = None,
) -> list[dict[str, Any]]:
    """Export backend-only Markdown & JSON Go/No-Go briefs into `out_dir / 'briefs'`."""
    _assert_backend_only_path(out_dir)

    tenders = fetch_top_tenders(db_path=db_path, limit=limit, min_score=min_score)
    briefs_dir = out_dir / "briefs"
    briefs_dir.mkdir(parents=True, exist_ok=True)

    exported: list[dict[str, Any]] = []
    index_items: list[dict[str, Any]] = []

    for idx, tender in enumerate(tenders, 1):
        brief = generate_gonogo_brief(tender, today=today)
        stem = _safe_stem(tender, idx)
        md_name = f"{stem}.md"
        json_name = f"{stem}.json"

        (briefs_dir / md_name).write_text(render_brief_markdown(brief), encoding="utf-8")
        (briefs_dir / json_name).write_text(json.dumps(brief, indent=2, ensure_ascii=False), encoding="utf-8")

        exported.append(brief)
        index_items.append(
            {
                "uid": brief["uid"],
                "slug": brief["slug"],
                "verdict": brief["verdict"],
                "fit_score": brief["fit_score"],
                "market": brief["market"],
                "deadline_urgency": brief["deadline_urgency"],
                "markdown_file": md_name,
                "json_file": json_name,
            }
        )

    index_payload = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "total_briefs": len(exported),
        "min_score": min_score,
        "limit": limit,
        "briefs": index_items,
    }
    (briefs_dir / "index.json").write_text(
        json.dumps(index_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return exported
