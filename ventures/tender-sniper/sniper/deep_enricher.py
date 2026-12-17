"""Deep Tender Enrichment Engine (Full Notice Harvesting + Env-Driven AI Analyst).

Turns raw procurement snippets into decision-ready agency bid intelligence:
1. Harvests the FULL official notice (UK FTS OCDS JSON release package or full
   HTML notice text for TED, Contracts Finder, eTenders, CanadaBuys, AusTender),
   deterministically extracting direct document links, buyer reference codes,
   procurement contact details, award weightings, and Q&A deadlines.
2. Runs an env-driven LLM analyst (ZERO hardcoded model strings anywhere in code):
   - Primary:  Gemini (`GEMINI_API_KEY` + `GEMINI_MODEL`)
   - Fallback: Groq   (`GROQ_API_KEY`   + `GROQ_MODEL`)
   If either key or model env var is missing for a provider, that provider is
   cleanly skipped (never guessed or defaulted).
3. Outputs a flexible structured + dynamic key-value JSON object stored in
   `live_tenders.analysis_json` (D1) so new tender facts render automatically
   with zero database migrations or frontend rebuilds.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from sniper.http_client import get_json, get_text

MAX_GEMINI_CHARS = 90_000
MAX_GROQ_CHARS = 6_500  # Keeps total prompt + system + output well under Groq Free Plan 8K TPM (prevents HTTP 413)

ANALYSIS_SYSTEM_PROMPT = (
    "You are a senior B2B public-sector IT bid director helping software, cloud, data, "
    "cybersecurity, and AI agencies win government contracts.\n"
    "Analyze the provided official tender notice (and any attached specification text) and return ONLY "
    "a single valid JSON object with these exact top-level keys:\n"
    "{\n"
    '  "is_true_it_deliverable": true | false,\n'
    '  "veto_reason": "<short reason if false, else empty string>",\n'
    '  "executive_summary": "<2-3 plain-English sentences on what the buyer actually wants built, migrated, or operated — zero procurement legalese, no em dashes, no exclamation marks.>",\n'
    '  "deliverables": ["<3-5 concrete technical or operational deliverables>"],\n'
    '  "tech_stack_signals": ["<specific platforms, cloud providers, languages, ERP/CRM/CMS products, APIs, or security/data standards mentioned (e.g. Azure, Open Banking, SAP Ariba, ISO 27001, GDPR)>"],\n'
    '  "bid_strategy": {\n'
    '    "ideal_agency_profile": "<1 sentence describing the agency size/specialty best positioned to win>",\n'
    '    "pricing_and_scoring_angle": "<1-2 sentences on how to approach the Quality vs Price split and stand out>",\n'
    '    "clarification_questions": ["<2-3 sharp, high-value Q&A questions an agency should submit to the buyer before the enquiry cutoff>"]\n'
    '  },\n'
    '  "how_to_bid": {\n'
    '    "portal_name": "<e.g. SAP Ariba, Sell2Wales, ProContract, Find a Tender, eTenders, CanadaBuys, AusTender>",\n'
    '    "submission_portal_url": "<exact URL from the notice where bids are submitted, or empty string>",\n'
    '    "buyer_reference": "<exact tender/buyer reference code to paste into the portal, e.g. CAVC26111 or BIP1092009759, or empty string>",\n'
    '    "contact_name": "<procurement officer name if present, else empty string>",\n'
    '    "contact_email": "<procurement contact email if present, else empty string>",\n'
    '    "instructions": "<1 concise sentence on how to access documents and submit>"\n'
    '  },\n'
    '  "documents": [{"title": "<actual tender document title>", "url": "<exact document URL from the notice>"}],\n'
    '  "award_criteria": [{"name": "<e.g. Technical, Cost, Social Value>", "type": "<Quality|Cost|Price|Other>", "weight_pct": 50}],\n'
    '  "key_dates": {\n'
    '    "enquiry_deadline": "<ISO or human date/time if stated, else empty string>",\n'
    '    "submission_deadline": "<ISO or human date/time if stated, else empty string>",\n'
    '    "award_date": "<estimated award date if stated, else empty string>",\n'
    '    "contract_start": "<start date if stated, else empty string>",\n'
    '    "contract_end": "<end date if stated, else empty string>",\n'
    '    "contract_duration": "<e.g. 3 years initial + 2 year extension, else empty string>"\n'
    '  },\n'
    '  "mandatory_requirements": ["<concrete certifications, clearances, turnover floors, insurance, or residency rules explicitly stated>"],\n'
    '  "incumbent_signals": "<note if this looks like a renewal, incumbent replacement, or existing vendor license (e.g. ServiceNow, Darktrace, SAP), else empty string>",\n'
    '  "red_flags": ["<real commercial or bid risks ONLY: tight timeline, incumbent bias, high turnover bar, complex integration, short runway. NEVER mention scraping, HTML, APIs, or data harvesting.>"],\n'
    '  "extracted_facts": [\n'
    '    {"group": "<Commercial|Technical|Compliance|Eligibility|Submission>", "label": "<short net-new fact label>", "value": "<concise factual value>"}\n'
    '  ]\n'
    "}\n"
    "NON-NEGOTIABLE RULES:\n"
    "1. ZERO REPETITION: NEVER include Buyer, Location, Country, Estimated Budget, Published Date, Submission Deadline, or Notice Portal URL inside extracted_facts — those are ALREADY displayed at the top of the page. Every item in extracted_facts MUST be net-new intelligence (e.g. Contract Term & Extensions, SME Suitability, Portal Event ID, Lot Structure, Procurement Procedure, Hosting Model, Volume/Scale, Turnover/Insurance Floor, Security Clearance).\n"
    "2. ZERO INTERNAL/SCRAPER JARGON: NEVER mention 'harvested HTML', 'session page', 'scraper', 'API', 'JSON', or 'footer link' in any field. Write strictly as a human bid analyst briefing an agency director.\n"
    "3. NEVER invent URLs, emails, reference codes, dates, budgets, or weightings. Only include real tender documents in documents[] (never site footer/help/API links).\n"
    "4. Set is_true_it_deliverable=false if (a) the core deliverable is physical machinery, 3D printers, lab/medical equipment, construction, cleaning, or non-IT goods, OR (b) the official tender notice or specification is written in a non-English language (e.g. Dutch, German, French, Spanish, Italian, Swedish, Danish, Polish, Czech, Finnish — set veto_reason='Non-English tender notice').\n"
    "5. Keep all copy crisp, factual, and in plain English — zero marketing fluff, zero em dashes, zero exclamation marks."
)

BANNED_FACT_LABELS = frozenset({
    "buyer",
    "contracting authority",
    "location",
    "country",
    "estimated budget",
    "budget",
    "published date",
    "submission deadline",
    "deadline",
    "notice portal url",
    "portal url",
    "source url",
    "notice url",
})

JUNK_DOC_PATTERNS = (
    "/developer/",
    "/documentation",
    "/cookies",
    "/privacy",
    "/accessibility",
    "/terms",
    "/help",
    "/contact",
    "open-government-licence",
    "nationalarchives.gov.uk",
)

HTML_TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_STYLE_RE = re.compile(r"<(?:script|style|noscript|svg)[^>]*>.*?</(?:script|style|noscript|svg)>", re.IGNORECASE | re.DOTALL)
WHITESPACE_RE = re.compile(r"\s+")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
A_HREF_RE = re.compile(r'<a[^>]+href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)


def _strip_html(raw: str) -> str:
    cleaned = SCRIPT_STYLE_RE.sub(" ", raw or "")
    cleaned = HTML_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    return WHITESPACE_RE.sub(" ", cleaned).strip()


def _parse_uk_fts_ocds(ocds: dict[str, Any]) -> dict[str, Any]:
    """Deterministically extracts high-value structured bid facts from UK FTS OCDS JSON."""
    releases = ocds.get("releases") or []
    rel = releases[0] if releases and isinstance(releases[0], dict) else ocds
    tender = rel.get("tender") or {}
    buyer = rel.get("buyer") or {}
    parties = rel.get("parties") or []

    # Contact info from buyer party
    contact_name = ""
    contact_email = ""
    buyer_url = ""
    for p in parties:
        roles = p.get("roles") or []
        if "buyer" in roles or p.get("id") == buyer.get("id"):
            cp = p.get("contactPoint") or {}
            contact_name = str(cp.get("name") or "").strip()
            contact_email = str(cp.get("email") or "").strip()
            buyer_url = str(cp.get("url") or "").strip()
            if contact_email or contact_name:
                break

    # Direct documents (e.g. Sell2Wales Annex A/B/C download links!)
    documents: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for doc in tender.get("documents") or []:
        url = str(doc.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        title = str(doc.get("title") or doc.get("description") or doc.get("documentType") or "Tender Document").strip()
        documents.append({"title": title[:140], "url": url})

    # Award criteria weightings across lots or tender-level
    award_criteria: list[dict[str, Any]] = []
    criteria_sources = list(tender.get("awardCriteria", {}).get("criteria") or [])
    for lot in tender.get("lots") or []:
        lot_ac = (lot.get("awardCriteria") or {}).get("criteria") or []
        criteria_sources.extend(lot_ac)
    seen_crit: set[str] = set()
    for c in criteria_sources:
        name = str(c.get("name") or c.get("description") or "").strip()
        if not name or name.lower() in seen_crit:
            continue
        seen_crit.add(name.lower())
        weight = None
        for num in c.get("numbers") or []:
            if num.get("number") is not None:
                weight = num.get("number")
                break
        award_criteria.append({
            "name": name,
            "type": str(c.get("type") or "Quality").title(),
            "weight_pct": weight,
        })

    # Submission portal & buyer reference
    submission_url = str(tender.get("submissionMethodDetails") or "").strip()
    url_match = re.search(r"https?://[^\s<>\"']+", submission_url)
    extracted_sub_url = url_match.group(0).rstrip(".,);") if url_match else ""
    buyer_ref = str(tender.get("id") or "").strip()

    # Key dates
    enquiry_dl = str((tender.get("enquiryPeriod") or {}).get("endDate") or "").strip()
    sub_dl = str((tender.get("tenderPeriod") or {}).get("endDate") or "").strip()
    award_dt = str((tender.get("awardPeriod") or {}).get("startDate") or "").strip()
    contract_period = tender.get("contractPeriod") or {}
    c_start = str(contract_period.get("startDate") or "").strip()
    c_end = str(contract_period.get("endDate") or "").strip()
    c_dur_days = contract_period.get("durationInDays")

    # CPV codes & main category
    main_cat = str(tender.get("mainProcurementCategory") or "").strip()
    cpvs = []
    for item in tender.get("items") or []:
        cls = item.get("classification") or {}
        if cls.get("id"):
            cpvs.append(f"{cls.get('id')} - {cls.get('description') or ''}".strip(" -"))
        for ac in item.get("additionalClassifications") or []:
            if ac.get("id"):
                cpvs.append(f"{ac.get('id')} - {ac.get('description') or ''}".strip(" -"))

    # Suitability (SME / VCSE)
    suitability = tender.get("suitability") or {}
    sme = suitability.get("sme")
    vcse = suitability.get("vcse")

    return {
        "harvest_mode": "uk_fts_ocds",
        "title": str(tender.get("title") or "").strip(),
        "description": str(tender.get("description") or "").strip(),
        "buyer_name": str(buyer.get("name") or "").strip(),
        "buyer_reference": buyer_ref,
        "main_procurement_category": main_cat,
        "cpvs": list(dict.fromkeys(cpvs))[:12],
        "value": tender.get("value"),
        "min_value": tender.get("minValue"),
        "submission_details_raw": submission_url,
        "submission_portal_url": extracted_sub_url,
        "contact_name": contact_name,
        "contact_email": contact_email,
        "buyer_url": buyer_url,
        "documents": documents[:15],
        "award_criteria": award_criteria[:10],
        "key_dates": {
            "enquiry_deadline": enquiry_dl,
            "submission_deadline": sub_dl,
            "award_date": award_dt,
            "contract_start": c_start,
            "contract_end": c_end,
            "duration_days": c_dur_days,
        },
        "suitability": {"sme": sme, "vcse": vcse},
        "procedure": str(tender.get("procurementMethodDetails") or tender.get("procurementMethod") or "").strip(),
    }


def _is_valid_tender_doc_url(url: str) -> bool:
    low = (url or "").strip().lower()
    if not low.startswith(("http://", "https://")):
        return False
    return not any(p in low for p in JUNK_DOC_PATTERNS)


def fetch_full_notice_context(tender: dict[str, Any], timeout: int = 20) -> dict[str, Any]:
    """Fetches full official notice details via structured OCDS APIs (UK FTS, UK CF) or clean HTML."""
    portal_url = str(tender.get("portal_url") or "").strip()
    if not portal_url:
        return {"harvest_mode": "snippet_only", "raw_text": str(tender.get("summary") or "")}

    # 1. Structured OCDS JSON for UK Find a Tender Service
    fts_match = re.match(r"^https?://www\.find-tender\.service\.gov\.uk/Notice/([A-Za-z0-9-]+)", portal_url, re.I)
    if fts_match:
        ocds_url = f"https://www.find-tender.service.gov.uk/Notice/{fts_match.group(1)}/OCDS/ReleasePackage"
        try:
            parsed = get_json(ocds_url, timeout=timeout)
            if isinstance(parsed, dict):
                return _parse_uk_fts_ocds(parsed)
        except Exception:
            pass

    # 2. Structured OCDS JSON for UK Contracts Finder (avoids signed-out HTML session redirects!)
    cf_match = re.match(r"^https?://www\.contractsfinder\.service\.gov\.uk/Notice/([^/?#]+)", portal_url, re.I)
    if cf_match:
        notice_id = urllib.parse.unquote(cf_match.group(1)).strip()
        ext_id = str(tender.get("external_id") or "").strip()
        search_url = f"https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?keyword={urllib.parse.quote(notice_id)}&size=5"
        try:
            parsed = get_json(search_url, timeout=timeout)
            releases = parsed.get("releases") or [] if isinstance(parsed, dict) else []
            chosen = None
            target_buyer = str((tender.get("buyer") or {}).get("name") or "").strip().lower()
            for rel in releases:
                if not isinstance(rel, dict):
                    continue
                if ext_id and rel.get("ocid") == ext_id:
                    chosen = rel
                    break
                if (rel.get("tender") or {}).get("id") == notice_id:
                    chosen = rel
                    break
                rel_buyer = str((rel.get("buyer") or {}).get("name") or "").strip().lower()
                if target_buyer and rel_buyer and target_buyer == rel_buyer:
                    chosen = rel
                    break
            if chosen:
                out = _parse_uk_fts_ocds({"releases": [chosen]})
                out["harvest_mode"] = "uk_cf_ocds"
                if not out.get("buyer_reference"):
                    out["buyer_reference"] = notice_id
                return out
        except Exception:
            pass

    # 3. Generic full-page HTML harvester for eTenders, TED, CanadaBuys, AusTender
    try:
        html_body = get_text(portal_url, timeout=timeout)
        docs: list[dict[str, str]] = []
        seen: set[str] = set()
        for href, label_html in A_HREF_RE.findall(html_body):
            if not _is_valid_tender_doc_url(href):
                continue
            low = href.lower()
            label = _strip_html(label_html)[:120]
            if any(k in low for k in (".pdf", ".docx", ".doc", ".xlsx", ".zip", "download", "attachment", "filedownload")):
                if href not in seen:
                    seen.add(href)
                    docs.append({"title": label or "Tender Document", "url": href})
        emails = list(dict.fromkeys(EMAIL_RE.findall(html_body)))[:4]
        plain = _strip_html(html_body)
        return {
            "harvest_mode": "html_page",
            "portal_url": portal_url,
            "documents": docs[:15],
            "detected_emails": emails,
            "raw_text": plain[:35_000],
        }
    except Exception as exc:
        return {
            "harvest_mode": "snippet_fallback",
            "error": str(exc)[:180],
            "raw_text": str(tender.get("summary") or ""),
        }


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("LLM response did not contain a JSON object")
    return json.loads(text[start : end + 1])


def _call_gemini(prompt: str, api_key: str, model: str, timeout: int = 60) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model, safe='')}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
    payload = {
        "system_instruction": {"parts": [{"text": ANALYSIS_SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": prompt[:MAX_GEMINI_CHARS]}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    return _extract_json_object(text)


def _call_groq(prompt: str, api_key: str, model: str, timeout: int = 60) -> dict[str, Any]:
    url = "https://api.groq.com/openai/v1/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": ANALYSIS_SYSTEM_PROMPT},
            {"role": "user", "content": prompt[:MAX_GROQ_CHARS]},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "OpenITTenders-Enricher/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    return _extract_json_object(content)


def _normalize_analysis(raw: dict[str, Any], harvested: dict[str, Any], provider: str, model: str) -> dict[str, Any]:
    """Ensures every expected key exists and merges deterministically harvested docs/refs."""
    how = raw.get("how_to_bid") if isinstance(raw.get("how_to_bid"), dict) else {}
    dates = raw.get("key_dates") if isinstance(raw.get("key_dates"), dict) else {}

    # Preserve deterministically harvested documents if LLM omitted any (filtering out junk footer links)
    docs_out: list[dict[str, str]] = []
    seen_doc_urls: set[str] = set()
    for d in list(raw.get("documents") or []) + list(harvested.get("documents") or []):
        if not isinstance(d, dict):
            continue
        u = str(d.get("url") or "").strip()
        if not _is_valid_tender_doc_url(u) or u in seen_doc_urls:
            continue
        seen_doc_urls.add(u)
        docs_out.append({"title": str(d.get("title") or "Tender Document").strip()[:140], "url": u})

    # Merge deterministic OCDS fields as safety net when LLM leaves blank
    buyer_ref = str(how.get("buyer_reference") or harvested.get("buyer_reference") or "").strip()
    contact_name = str(how.get("contact_name") or harvested.get("contact_name") or "").strip()
    contact_email = str(how.get("contact_email") or harvested.get("contact_email") or "").strip()
    sub_url = str(how.get("submission_portal_url") or harvested.get("submission_portal_url") or "").strip()

    award_criteria = raw.get("award_criteria") if isinstance(raw.get("award_criteria"), list) else []
    if not award_criteria and isinstance(harvested.get("award_criteria"), list):
        award_criteria = harvested["award_criteria"]

    h_dates = harvested.get("key_dates") if isinstance(harvested.get("key_dates"), dict) else {}

    # Deterministically strip any repeated header facts even if the model included them
    facts_out: list[dict[str, str]] = []
    seen_fact_labels: set[str] = set()
    for f in raw.get("extracted_facts") or []:
        if not (isinstance(f, dict) and f.get("label") and f.get("value")):
            continue
        lbl = str(f.get("label")).strip()[:80]
        if lbl.lower() in BANNED_FACT_LABELS or lbl.lower() in seen_fact_labels:
            continue
        seen_fact_labels.add(lbl.lower())
        facts_out.append({
            "group": str(f.get("group") or "General").strip()[:40],
            "label": lbl,
            "value": str(f.get("value")).strip()[:260],
        })

    # Filter out any accidental scraper/internal jargon from red_flags
    clean_flags = [
        str(x).strip()
        for x in (raw.get("red_flags") or [])
        if str(x).strip()
        and not re.search(r"\b(?:harvested\s+html|signed-out\s+session|footer\s+link|scraper|scrape)\b", str(x), re.I)
    ][:8]

    strat = raw.get("bid_strategy") if isinstance(raw.get("bid_strategy"), dict) else {}

    return {
        "is_true_it_deliverable": bool(raw.get("is_true_it_deliverable", True)),
        "veto_reason": str(raw.get("veto_reason") or "").strip(),
        "executive_summary": str(raw.get("executive_summary") or "").strip(),
        "deliverables": [str(x).strip() for x in (raw.get("deliverables") or []) if str(x).strip()][:8],
        "tech_stack_signals": [str(x).strip() for x in (raw.get("tech_stack_signals") or []) if str(x).strip()][:12],
        "bid_strategy": {
            "ideal_agency_profile": str(strat.get("ideal_agency_profile") or "").strip(),
            "pricing_and_scoring_angle": str(strat.get("pricing_and_scoring_angle") or "").strip(),
            "clarification_questions": [
                str(q).strip() for q in (strat.get("clarification_questions") or []) if str(q).strip()
            ][:4],
        },
        "how_to_bid": {
            "portal_name": str(how.get("portal_name") or "").strip(),
            "submission_portal_url": sub_url,
            "buyer_reference": buyer_ref,
            "contact_name": contact_name,
            "contact_email": contact_email,
            "instructions": str(how.get("instructions") or "").strip(),
        },
        "documents": docs_out[:15],
        "award_criteria": award_criteria[:10],
        "key_dates": {
            "enquiry_deadline": str(dates.get("enquiry_deadline") or h_dates.get("enquiry_deadline") or "").strip(),
            "submission_deadline": str(dates.get("submission_deadline") or h_dates.get("submission_deadline") or "").strip(),
            "award_date": str(dates.get("award_date") or h_dates.get("award_date") or "").strip(),
            "contract_start": str(dates.get("contract_start") or h_dates.get("contract_start") or "").strip(),
            "contract_end": str(dates.get("contract_end") or h_dates.get("contract_end") or "").strip(),
            "contract_duration": str(dates.get("contract_duration") or "").strip(),
        },
        "mandatory_requirements": [str(x).strip() for x in (raw.get("mandatory_requirements") or []) if str(x).strip()][:10],
        "incumbent_signals": str(raw.get("incumbent_signals") or "").strip(),
        "red_flags": clean_flags,
        "extracted_facts": facts_out[:20],
        "_meta": {
            "provider": provider,
            "model": model,
            "harvest_mode": harvested.get("harvest_mode") or "unknown",
            "analyzed_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    }


class AllProvidersExhaustedError(RuntimeError):
    """Raised when every configured (provider, key, model) slot has hit a terminal quota/auth/404 error."""


def _split_csv(raw: str | None) -> list[str]:
    """Splits comma/newline-separated env values, preserving order and deduplicating."""
    out: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,\n]+", str(raw or "")):
        item = part.strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _is_slot_exhaustion_error(exc: Exception) -> bool:
    """Returns True for quota (429), missing model (404), or bad key/request (400/401/403) errors that should cool off the slot."""
    if isinstance(exc, urllib.error.HTTPError) and exc.code in (400, 401, 403, 404, 429):
        return True
    msg = str(exc)
    return bool(re.search(r"\b(?:429|404|401|403|400|RESOURCE_EXHAUSTED|Too Many Requests)\b", msg, re.IGNORECASE))


def build_provider_slots(cfg: dict[str, str] | os._Environ[str]) -> list[tuple[str, str, str]]:
    """Builds ordered (provider, api_key, model) slots from comma-separated env vars.

    Iterates models outer and keys inner per provider so the sharpest model runs
    across all configured keys before stepping down to the next model.
    """
    slots: list[tuple[str, str, str]] = []
    gemini_keys = _split_csv(cfg.get("GEMINI_API_KEY"))
    gemini_models = _split_csv(cfg.get("GEMINI_MODEL"))
    for model in gemini_models:
        for key in gemini_keys:
            slots.append(("gemini", key, model))

    groq_keys = _split_csv(cfg.get("GROQ_API_KEY"))
    groq_models = _split_csv(cfg.get("GROQ_MODEL"))
    for model in groq_models:
        for key in groq_keys:
            slots.append(("groq", key, model))

    return slots


def analyze_tender(
    tender: dict[str, Any],
    *,
    env: dict[str, str] | None = None,
    exhausted_slots: set[tuple[str, str, str]] | None = None,
    harvest_fn=fetch_full_notice_context,
    gemini_fn=_call_gemini,
    groq_fn=_call_groq,
) -> dict[str, Any]:
    """Harvests full notice context and analyzes with env-configured Gemini -> Groq rotation.

    ZERO model strings are hardcoded in code. Both provider API keys and model IDs
    must be provided via environment variables (single value or comma-separated list):
      - GEMINI_API_KEY + GEMINI_MODEL
      - GROQ_API_KEY   + GROQ_MODEL

    Pass a shared `exhausted_slots` set across a batch to skip any (provider, key, model)
    slot that already returned HTTP 429 / 404 / 401 / 403 and fail fast with
    `AllProvidersExhaustedError` once every slot is exhausted.
    """
    cfg = env if env is not None else os.environ
    slots = build_provider_slots(cfg)
    if not slots:
        raise RuntimeError(
            "No LLM provider configured. Set GEMINI_API_KEY + GEMINI_MODEL and/or GROQ_API_KEY + GROQ_MODEL in environment."
        )

    cooled = exhausted_slots if exhausted_slots is not None else set()
    active_slots = [s for s in slots if s not in cooled]
    if not active_slots:
        raise AllProvidersExhaustedError(
            f"All {len(slots)} configured LLM slot(s) are already exhausted/cooled off for this batch."
        )

    harvested = harvest_fn(tender)
    user_payload = {
        "tender_metadata": {
            "uid": tender.get("uid"),
            "title": tender.get("title"),
            "buyer": (tender.get("buyer") or {}).get("name"),
            "country": tender.get("country_name") or tender.get("country_code"),
            "region": tender.get("region"),
            "budget": tender.get("budget"),
            "deadline_at": tender.get("deadline_at"),
            "published_at": tender.get("published_at"),
            "portal_url": tender.get("portal_url"),
            "categories": (tender.get("taxonomy") or {}).get("categories") or [],
            "snippet": tender.get("summary"),
        },
        "harvested_notice": harvested,
    }
    prompt = json.dumps(user_payload, ensure_ascii=False)

    errors: list[str] = []
    for slot in active_slots:
        provider, api_key, model = slot
        try:
            if provider == "gemini":
                raw = gemini_fn(prompt, api_key, model)
            else:
                raw = groq_fn(prompt, api_key, model)
            return _normalize_analysis(raw, harvested, provider, model)
        except Exception as exc:
            if _is_slot_exhaustion_error(exc):
                cooled.add(slot)
            errors.append(f"{provider}({model}): {exc}")

    if all(s in cooled for s in slots):
        raise AllProvidersExhaustedError("All configured LLM slots exhausted: " + " | ".join(errors))

    raise RuntimeError("All configured LLM providers failed: " + " | ".join(errors))


def _init_cache_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE IF NOT EXISTS deep_enrichments (
             uid TEXT PRIMARY KEY,
             content_hash TEXT NOT NULL,
             analysis_json TEXT NOT NULL,
             analyzed_at TEXT NOT NULL
           )"""
    )
    conn.commit()
    return conn


def enrich_tenders_file(
    active_json_path: Path,
    *,
    cache_db_path: Path,
    limit: int = 10,
    pace_seconds: float = 1.5,
) -> dict[str, Any]:
    """Enriches up to `limit` uncached top tenders in active.json in place."""
    raw_doc = json.loads(active_json_path.read_text(encoding="utf-8"))
    tenders = raw_doc.get("tenders", raw_doc) if isinstance(raw_doc, dict) else raw_doc
    conn = _init_cache_db(cache_db_path)

    cached_hits = 0
    newly_analyzed = 0
    vetoed = 0
    failures: list[str] = []

    for t in tenders:
        uid = str(t.get("uid") or "")
        if not uid:
            continue
        chash = hashlib.sha256(
            f"v2|{t.get('title','')}|{t.get('summary','')}|{t.get('deadline_at','')}|{t.get('portal_url','')}".encode("utf-8")
        ).hexdigest()[:16]

        row = conn.execute(
            "SELECT content_hash, analysis_json, analyzed_at FROM deep_enrichments WHERE uid = ?",
            (uid,),
        ).fetchone()
        if row and row[0] == chash:
            t["analysis"] = json.loads(row[1])
            t["analyzed_at"] = row[2]
            cached_hits += 1
            continue

        if newly_analyzed >= limit:
            continue

        try:
            analysis = analyze_tender(t)
            analyzed_at = analysis["_meta"]["analyzed_at"]
            t["analysis"] = analysis
            t["analyzed_at"] = analyzed_at
            if not analysis.get("is_true_it_deliverable", True):
                vetoed += 1
            conn.execute(
                "INSERT OR REPLACE INTO deep_enrichments (uid, content_hash, analysis_json, analyzed_at) VALUES (?, ?, ?, ?)",
                (uid, chash, json.dumps(analysis, ensure_ascii=False), analyzed_at),
            )
            conn.commit()
            newly_analyzed += 1
            if pace_seconds > 0 and newly_analyzed < limit:
                time.sleep(pace_seconds)
        except Exception as exc:
            failures.append(f"{uid}: {exc}")

    if isinstance(raw_doc, dict):
        raw_doc["tenders"] = tenders
    else:
        raw_doc = tenders
    active_json_path.write_text(json.dumps(raw_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    conn.close()

    return {
        "total_tenders": len(tenders),
        "cached_hits": cached_hits,
        "newly_analyzed": newly_analyzed,
        "vetoed_non_it": vetoed,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deep-enrich top IT tenders with full notice harvesting and AI analysis.")
    parser.add_argument("--input", default="ventures/tender-sniper/output/data/v1/active.json")
    parser.add_argument("--cache-db", default="ventures/tender-sniper/output/deep_enrich_cache.sqlite3")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--pace", type=float, default=1.5)
    args = parser.parse_args(argv)

    stats = enrich_tenders_file(
        Path(args.input),
        cache_db_path=Path(args.cache_db),
        limit=args.limit,
        pace_seconds=args.pace,
    )
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
