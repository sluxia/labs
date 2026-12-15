#!/usr/bin/env python3
"""Automated Partner Gatekeeper Lead Finder & Stale-Lead Pruner.

Discovers live, verified UK, Australia, Canada, and Ireland adjacent gatekeepers
(freelance public-sector IT bid writers, Cyber Essentials / ISO 27001 / IRAP
consultants, framework advisors, and fractional CTOs), verifies live websites
and contact emails, syncs deduplicated rows into D1 `partner_leads`, and prunes
stale leads that received 2 outreach emails with no reply after 14 days.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from typing import Any

from sniper.http_client import get_text

API_BASE = os.environ.get("OIT_API_BASE", "https://openittenders.com").rstrip("/")
INTERNAL_SECRET = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
HREF_RE = re.compile(r'href=["\'](https?://[^"\']+)["\']', re.IGNORECASE)
DDG_UDDG_RE = re.compile(r'uddg=([^&"\']+)', re.IGNORECASE)

BLOCKED_DOMAINS = frozenset({
    "linkedin.com", "twitter.com", "x.com", "facebook.com", "instagram.com",
    "youtube.com", "tiktok.com", "reddit.com", "wikipedia.org", "github.com",
    "clutch.co", "upwork.com", "fiverr.com", "bark.com", "trustpilot.com",
    "yell.com", "yelp.com", "glassdoor.com", "indeed.com", "reed.co.uk",
    "gov.uk", "gov.au", "canada.ca", "gov.ie", "europa.eu", "amazon.com",
    "microsoft.com", "google.com", "duckduckgo.com", "bing.com", "apple.com",
    "medium.com", "substack.com", "crunchbase.com", "zoominfo.com", "apollo.io",
})

BAD_EMAIL_LOCAL_PREFIXES = (
    "noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon",
    "postmaster", "webmaster", "abuse", "privacy", "gdpr", "dpo", "legal",
    "press", "media", "careers", "jobs", "hr", "recruitment", "support",
    "billing", "accounts", "invoice", "sales-ops", "unsubscribe",
)

BAD_EMAIL_DOMAINS = (
    "example.com", "example.org", "sentry.io", "wixpress.com", "squarespace.com",
    "wordpress.org", "w3.org", "schema.org", "cloudflare.com", "googleapis.com",
    "gstatic.com", "gravatar.com", "hubspot.com", "mailchimp.com", "intercom.io",
)

BAD_EMAIL_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff", ".pdf")

DISCOVERY_QUERIES: list[tuple[str, str, str]] = [
    ("UK", "Bid Writing & Tender Management", 'freelance "bid writer" public sector IT UK contact'),
    ("UK", "Cyber & ISO Certification", 'independent "Cyber Essentials" "ISO 27001" consultant UK contact'),
    ("UK", "Framework & Marketplace Advisory", '"G-Cloud" OR "DOS" public sector procurement consultant UK contact'),
    ("UK", "Agency Growth & Fractional CTO", '"fractional CTO" software agency UK contact'),
    ("Australia", "Cyber & ISO Certification", 'independent "IRAP assessor" OR "ISO 27001" consultant Australia contact'),
    ("Australia", "Bid Writing & Tender Management", 'freelance "tender writer" government IT Australia contact'),
    ("Australia", "Agency Growth & Fractional CTO", '"fractional CTO" digital agency Australia contact'),
    ("Canada", "Bid Writing & Tender Management", 'freelance "RFP" OR "proposal writer" government IT Canada contact'),
    ("Canada", "Cyber & ISO Certification", 'independent "SOC 2" OR "ISO 27001" consultant Canada contact'),
    ("Canada", "Agency Growth & Fractional CTO", '"fractional CTO" software agency Canada contact'),
    ("Ireland", "Bid Writing & Tender Management", 'freelance "tender consultant" OR "bid writer" Ireland contact'),
    ("Ireland", "Cyber & ISO Certification", 'independent "ISO 27001" cybersecurity consultant Ireland contact'),
]


def _extract_domain(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def is_candidate_domain_allowed(url: str) -> bool:
    dom = _extract_domain(url)
    if not dom or "." not in dom:
        return False
    for blocked in BLOCKED_DOMAINS:
        if dom == blocked or dom.endswith("." + blocked):
            return False
    return True


def is_valid_outreach_email(email: str) -> bool:
    e = str(email or "").strip().lower()
    if not e or "@" not in e or len(e) > 120:
        return False
    if any(e.endswith(ext) for ext in BAD_EMAIL_EXTS):
        return False
    local, dom = e.split("@", 1)
    if not local or not dom or "." not in dom:
        return False
    if any(local == p or local.startswith(p + ".") or local.startswith(p + "-") for p in BAD_EMAIL_LOCAL_PREFIXES):
        return False
    if any(dom == bd or dom.endswith("." + bd) for bd in BAD_EMAIL_DOMAINS):
        return False
    return True


def extract_best_email(html_text: str, site_domain: str = "") -> str:
    found = EMAIL_RE.findall(html_text or "")
    valid: list[str] = []
    seen: set[str] = set()
    for raw in found:
        e = raw.strip().lower().rstrip(".")
        if e not in seen and is_valid_outreach_email(e):
            seen.add(e)
            valid.append(e)
    if not valid:
        return ""
    # Prefer emails matching the website's own domain and personal-looking prefixes over info@/hello@
    site_dom = (site_domain or "").lower()
    generic = {"info", "hello", "contact", "enquiries", "enquiry", "admin", "office", "team"}

    def _score(e: str) -> tuple[int, int]:
        local, dom = e.split("@", 1)
        dom_match = 1 if (site_dom and (dom == site_dom or dom.endswith("." + site_dom))) else 0
        personal = 1 if local not in generic else 0
        return (dom_match, personal)

    valid.sort(key=_score, reverse=True)
    return valid[0]


def extract_page_title(html_text: str) -> str:
    m = TITLE_RE.search(html_text or "")
    if not m:
        return ""
    raw = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
    # Keep concise firm/person title before separator pipes/dashes
    parts = re.split(r"\s+[|\-–—]\s+", raw)
    return (parts[0] if parts else raw)[:100].strip()


def search_gemini_grounded_urls(query: str, max_results: int = 10, diag: list[str] | None = None) -> list[str]:
    """Discover real consultancy URLs via Gemini Google Search Grounding -> Groq fallback.

    NOTE: We NEVER trust LLM-generated emails; we ONLY collect candidate domains/URLs,
    then deterministically visit each website live to verify HTTP 200 and extract real emails.
    """
    from sniper.deep_enricher import build_provider_slots

    slots = build_provider_slots(os.environ)
    if not slots:
        if diag is not None:
            diag.append("no_llm_slots_configured")
        return []

    prompt = (
        f"List {max_results} real, independent consultancy or freelance practitioner websites matching: {query}.\n"
        "Focus on boutique firms and independent consultants (NOT LinkedIn, NOT Upwork, NOT Clutch, NOT gov sites).\n"
        "Output one full https:// homepage URL per line."
    )

    for provider, api_key, model in slots:
        try:
            if provider == "gemini":
                api_url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{urllib.parse.quote(model, safe='')}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
                )
                payload = {
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                    "generationConfig": {"temperature": 0.2},
                }
                headers = {"Content-Type": "application/json"}
            else:
                api_url = "https://api.groq.com/openai/v1/chat/completions"
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.3,
                }
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "OpenITTenders-LeadFinder/1.0",
                }
            req = urllib.request.Request(
                api_url,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            raw_urls: list[str] = []
            if provider == "gemini":
                cand = (data.get("candidates") or [{}])[0]
                gm = cand.get("groundingMetadata") or {}
                for chunk in gm.get("groundingChunks") or []:
                    web = chunk.get("web") or {}
                    uri = str(web.get("uri") or "").strip()
                    title = str(web.get("title") or "").strip()
                    if uri.startswith(("http://", "https://")) and "vertexaisearch.cloud.google.com" not in uri:
                        raw_urls.append(uri)
                    elif title and "." in title and " " not in title:
                        raw_urls.append(f"https://{title.lower()}")
                parts = ((cand.get("content") or {}).get("parts") or [])
                text = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
            else:
                text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")

            raw_urls.extend(re.findall(r"https?://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/[^\s\)\]>\"']*)?", text))

            urls: list[str] = []
            seen_domains: set[str] = set()
            for u in raw_urls:
                clean = u.rstrip(".,;:*`'\"")
                if not is_candidate_domain_allowed(clean):
                    continue
                dom = _extract_domain(clean)
                if dom in seen_domains:
                    continue
                seen_domains.add(dom)
                urls.append(clean)
                if len(urls) >= max_results:
                    break
            if urls:
                if diag is not None:
                    diag.append(f"ok:{provider}({model}):{len(urls)}_urls")
                return urls
        except Exception as exc:
            if diag is not None:
                diag.append(f"err:{provider}({model}):{str(exc)[:80]}")
            continue
    return []


def search_duckduckgo_urls(query: str, max_results: int = 10) -> list[str]:
    """Fetch candidate URLs from DuckDuckGo HTML endpoint using browser headers."""
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query)
    try:
        body = get_text(url, timeout=15)
    except Exception:
        return []
    urls: list[str] = []
    seen_domains: set[str] = set()
    for encoded in DDG_UDDG_RE.findall(body):
        target = urllib.parse.unquote(encoded).strip()
        if not target.startswith(("http://", "https://")):
            continue
        if not is_candidate_domain_allowed(target):
            continue
        dom = _extract_domain(target)
        if dom in seen_domains:
            continue
        seen_domains.add(dom)
        urls.append(target)
        if len(urls) >= max_results:
            break
    return urls


def probe_candidate_site(url: str, country: str, category: str) -> dict[str, Any] | None:
    """Verify live HTTP 200 website and extract a real contact email + firm title."""
    dom = _extract_domain(url)
    base = f"https://{dom}"
    try:
        home_html = get_text(url, timeout=12)
    except Exception:
        return None

    email = extract_best_email(home_html, dom)
    if not email:
        for suffix in ("/contact", "/contact-us", "/about"):
            try:
                sub_html = get_text(base + suffix, timeout=10)
                email = extract_best_email(sub_html, dom)
                if email:
                    break
            except Exception:
                continue

    if not email:
        return None

    firm_title = extract_page_title(home_html) or dom
    local = email.split("@", 1)[0]
    contact_name = ""
    if "." in local and len(local.split(".")) == 2 and all(p.isalpha() and len(p) >= 2 for p in local.split(".")):
        contact_name = " ".join(p.capitalize() for p in local.split("."))

    return {
        "contact_name": contact_name or firm_title,
        "role": category,
        "email": email,
        "business_name": firm_title,
        "website": base,
        "country": country,
        "category": category,
        "services_focus": category,
        "personalization_note": f"Discovered live {country} {category.lower()} practice ({dom}).",
        "source_url": url,
    }


def _api_request(method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not INTERNAL_SECRET:
        raise RuntimeError("INTERNAL_DIGEST_SECRET is not set.")
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {INTERNAL_SECRET}",
            "Content-Type": "application/json",
            "User-Agent": "OpenITTenders-LeadFinder/1.0",
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_lead_pipeline(
    *,
    market: str = "all",
    max_new: int = 20,
    hold_days: int = 14,
    prune_only: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "ok": True,
        "market": market,
        "prune_only": prune_only,
        "dry_run": dry_run,
        "pruned_count": 0,
        "discovered": 0,
        "synced_inserted": 0,
    }

    if not dry_run:
        prune_res = _api_request("POST", "/api/internal/leads/prune", {"hold_days": hold_days})
        summary["pruned_count"] = int(prune_res.get("pruned_count") or 0)

    if prune_only:
        return summary

    queries = [q for q in DISCOVERY_QUERIES if market == "all" or q[0].lower() == market.lower()]
    leads: list[dict[str, Any]] = []
    seen_emails: set[str] = set()
    diag: list[str] = []

    for country, category, query in queries:
        if len(leads) >= max_new:
            break
        candidates = search_gemini_grounded_urls(query, max_results=10, diag=diag) or search_duckduckgo_urls(query, max_results=6)
        for cand_url in candidates:
            if len(leads) >= max_new:
                break
            lead = probe_candidate_site(cand_url, country, category)
            if lead and lead["email"] not in seen_emails:
                seen_emails.add(lead["email"])
                leads.append(lead)
            time.sleep(0.5)

    summary["discovered"] = len(leads)
    summary["diagnostics"] = diag[:12]
    if leads and not dry_run:
        sync_res = _api_request("POST", "/api/internal/leads/sync", {"leads": leads})
        summary["synced_inserted"] = int(sync_res.get("inserted") or 0)
    elif dry_run:
        summary["sample_leads"] = leads[:5]

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Partner lead discovery & 14-day stale-lead auto-pruner.")
    parser.add_argument("--market", default="all", help="all, UK, Australia, Canada, or Ireland")
    parser.add_argument("--max-new", type=int, default=20)
    parser.add_argument("--hold-days", type=int, default=14)
    parser.add_argument("--prune-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    res = run_lead_pipeline(
        market=args.market,
        max_new=args.max_new,
        hold_days=args.hold_days,
        prune_only=args.prune_only,
        dry_run=args.dry_run,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
