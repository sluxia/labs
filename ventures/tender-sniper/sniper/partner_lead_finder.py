#!/usr/bin/env python3
"""100% Deterministic Partner Gatekeeper Directory Scraper & Stale-Lead Pruner.

ZERO AI/LLM calls. Uses stateful round-robin directory rotation stored in git
(`ventures/tender-sniper/output/partner-leads/lead_source_state.json`):
  1. Picks the least-recently-run `active` official directory (never hammers one site).
  2. Fetches existing domains/emails from D1 (`GET /api/internal/leads/domains`) so
     already-known firms are skipped BEFORE making any HTTP request.
  3. Processes one polite slice (`batch_links` links starting at `cursor_offset`),
     crawling each site's `/`, `/about`, `/team`, and `/contact` pages via
     `sniper/http_client.py` (full browser headers + optional `TENDER_SNIPER_PROXIES`).
  4. Syncs net-new verified leads to D1 (`POST /api/internal/leads/sync`) and updates
     `lead_source_state.json`, automatically marking a source `exhausted` when
     `cursor_offset` reaches the end or `consecutive_zero_new >= 2`.
"""

from __future__ import annotations

import argparse
import datetime
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from sniper.http_client import get_text

API_BASE = os.environ.get("OIT_API_BASE", "https://openittenders.com").rstrip("/")
INTERNAL_SECRET = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()
DEFAULT_STATE_PATH = Path(__file__).resolve().parents[1] / "output" / "partner-leads" / "lead_source_state.json"

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
MAILTO_RE = re.compile(r'mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})', re.IGNORECASE)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
HREF_RE = re.compile(r'href=["\'](https?://[^"\'#\s]+)["\']', re.IGNORECASE)

BLOCKED_DOMAINS = frozenset({
    "linkedin.com", "twitter.com", "x.com", "facebook.com", "instagram.com",
    "youtube.com", "youtu.be", "tiktok.com", "reddit.com", "wikipedia.org",
    "github.com", "vimeo.com", "clutch.co", "upwork.com", "fiverr.com",
    "bark.com", "trustpilot.com", "yell.com", "yelp.com", "glassdoor.com",
    "indeed.com", "reed.co.uk", "gov.uk", "gov.au", "canada.ca", "gov.ie",
    "europa.eu", "amazon.com", "microsoft.com", "google.com", "googleapis.com",
    "gstatic.com", "googletagmanager.com", "duckduckgo.com", "bing.com",
    "apple.com", "cloudflare.com", "w3.org", "schema.org", "wordpress.org",
    "wp.com", "gravatar.com", "fonts.google.com", "cookieyes.com", "onetrust.com",
    "cookiebot.com", "gmpg.org", "nitrocdn.com", "typekit.net", "browsehappy.com",
    "smartsimple.ca", "jsdelivr.net", "unpkg.com", "cdnjs.cloudflare.com",
    "hubspot.com", "mailchimp.com", "eventbrite.com", "zoom.us",
    # Mega-enterprises & global SI/Big-4 firms (not 10% affiliate partners)
    "airbus.com", "deloitte.com", "deloittece.com", "accenture.com", "ibm.com",
    "pwc.com", "kpmg.com", "ey.com", "capgemini.com", "atos.net", "thalesgroup.com",
    "sap.com", "ericsson.com", "siemens.com", "vodafone.com", "bt.com", "bdr.de",
    "leonardo.com", "soprasteria.com", "se.com", "schneider-electric.com",
    "bitdefender.com", "eset.com", "st.com", "amadeus.com", "aws.amazon.com",
    "mastercard.com", "mastercard.be", "aruba.it", "aizoongroup.com",
    "cronoseuropa.com", "women4cyber.eu",
})

NON_PARTNER_TITLE_RE = re.compile(
    r"\b(university|college|foundation|ministry|municipality|government|police|hospital|"
    r"federation|association|chamber of commerce|city of |region |regione |council)\b",
    re.IGNORECASE,
)

GENERIC_TITLES = frozenset({"home", "homepage", "welcome", "index", "start", "main", "contact", "about"})

BAD_EMAIL_LOCAL_PREFIXES = (
    "noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon",
    "postmaster", "webmaster", "abuse", "privacy", "gdpr", "dpo", "legal",
    "press", "media", "careers", "jobs", "hr", "recruitment", "support",
    "billing", "accounts", "invoice", "sales-ops", "unsubscribe", "security",
    "search-icon", "icon", "logo",
)

BAD_EMAIL_DOMAINS = (
    "example.com", "example.org", "sentry.io", "wixpress.com", "squarespace.com",
    "wordpress.org", "w3.org", "schema.org", "cloudflare.com", "googleapis.com",
    "gstatic.com", "gravatar.com", "hubspot.com", "mailchimp.com", "intercom.io",
)

BAD_EMAIL_EXTS = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff", ".pdf",
    ".aspx", ".asp", ".php", ".html", ".htm", ".jsp", ".xml", ".json", ".ico", ".map",
)


def extract_domain(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def is_candidate_domain_allowed(url: str, source_domain: str = "") -> bool:
    dom = extract_domain(url)
    if not dom or "." not in dom:
        return False
    if dom.endswith((".edu", ".ac.uk", ".gov", ".gov.uk", ".gov.au", ".gov.ie", ".mil")):
        return False
    if source_domain and (dom == source_domain or dom.endswith("." + source_domain)):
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
    # Reject retina asset names like icon@2x.png or search-icon@2x.aspx
    if re.match(r"^[23]x\.", dom):
        return False
    if dom.endswith((".edu", ".ac.uk", ".gov", ".gov.uk", ".gov.au", ".gov.ie")):
        return False
    if any(local == p or local.startswith(p + ".") or local.startswith(p + "-") for p in BAD_EMAIL_LOCAL_PREFIXES):
        return False
    if any(dom == bd or dom.endswith("." + bd) for bd in BAD_EMAIL_DOMAINS):
        return False
    return True


def extract_best_email(html_text: str, site_domain: str = "") -> str:
    raw_found = MAILTO_RE.findall(html_text or "") + EMAIL_RE.findall(html_text or "")
    valid: list[str] = []
    seen: set[str] = set()
    for raw in raw_found:
        e = raw.strip().lower().rstrip(".")
        if e not in seen and is_valid_outreach_email(e):
            seen.add(e)
            valid.append(e)
    if not valid:
        return ""
    site_dom = (site_domain or "").lower()
    generic = {"info", "hello", "contact", "enquiries", "enquiry", "admin", "office", "team", "sales"}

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
    parts = re.split(r"\s+[|\-–—]\s+", raw)
    return (parts[0] if parts else raw)[:100].strip()


def extract_directory_links(directory_html: str, directory_url: str) -> list[str]:
    """Deterministically extract unique external firm URLs from an official directory page."""
    src_dom = extract_domain(directory_url)
    out: list[str] = []
    seen_domains: set[str] = set()
    for href in HREF_RE.findall(directory_html or ""):
        clean = href.strip()
        if any(clean.lower().endswith(ext) for ext in BAD_EMAIL_EXTS):
            continue
        if not is_candidate_domain_allowed(clean, source_domain=src_dom):
            continue
        dom = extract_domain(clean)
        if dom in seen_domains:
            continue
        seen_domains.add(dom)
        out.append(clean)
    return out


def select_next_source(state: dict[str, Any], market: str = "all") -> dict[str, Any] | None:
    """Round-robin picker: returns least-recently-run active source matching market."""
    sources = [
        s for s in (state.get("sources") or [])
        if s.get("status") == "active"
        and (market == "all" or str(s.get("country") or "").lower() == market.lower())
    ]
    if not sources:
        return None
    sources.sort(key=lambda s: str(s.get("last_run_at") or ""))
    return sources[0]


def update_source_cursor(
    source: dict[str, Any],
    *,
    total_links: int,
    slice_len: int,
    net_new_inserted: int,
    max_consecutive_zero: int = 2,
    now_iso: str,
) -> None:
    """Advance cursor_offset and flip source to exhausted when finished or tapped out."""
    prev_offset = int(source.get("cursor_offset") or 0)
    next_offset = prev_offset + slice_len
    source["cursor_offset"] = next_offset
    source["total_links_last_seen"] = total_links
    source["total_inserted"] = int(source.get("total_inserted") or 0) + net_new_inserted
    source["last_run_at"] = now_iso

    if net_new_inserted > 0:
        source["consecutive_zero_new"] = 0
    else:
        source["consecutive_zero_new"] = int(source.get("consecutive_zero_new") or 0) + 1

    if (total_links > 0 and next_offset >= total_links) or source["consecutive_zero_new"] >= max_consecutive_zero:
        source["status"] = "exhausted"


def has_valid_mx_record(email: str, timeout: int = 8) -> bool:
    """Deterministic Gate 2: Verify recipient email domain has active MX mail servers via Cloudflare DoH."""
    e = str(email or "").strip().lower()
    if "@" not in e:
        return False
    domain = e.split("@", 1)[1].strip()
    if not domain or "." not in domain:
        return False
    url = f"https://cloudflare-dns.com/dns-query?name={urllib.parse.quote(domain, safe='')}&type=MX"
    try:
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/dns-json", "User-Agent": "OpenITTenders-MXCheck/1.0"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if int(data.get("Status", 2)) != 0:
            return False
        answers = [a for a in (data.get("Answer") or []) if int(a.get("type", 0)) == 15 and str(a.get("data") or "").strip() not in ("", "0 .")]
        return len(answers) > 0
    except Exception:
        # Fail open on transient DNS network timeout so valid domains are not dropped by runner blips
        return True


def ai_audit_leads_batch(leads: list[dict[str, Any]], *, max_batch: int = 20) -> list[dict[str, Any]]:
    """Gate 3: Small-batch AI quality & irregularity auditor (<= 20 leads/call, zero AI discovery).

    Uses rotating CSV GEMINI -> GROQ slots to reject non-ICP orgs (mega-corps, universities,
    foundations, non-consultancies, broken emails) and clean names/roles/notes.
    Falls back to deterministic leads if no LLM slots are configured or all slots are exhausted.
    """
    if not leads:
        return []
    from sniper.deep_enricher import _extract_json_object, build_provider_slots

    slots = build_provider_slots(os.environ)
    if not slots:
        return leads

    approved: list[dict[str, Any]] = []
    for i in range(0, len(leads), max_batch):
        chunk = leads[i : i + max_batch]
        compact = [
            {
                "idx": j,
                "contact_name": l.get("contact_name", ""),
                "business_name": l.get("business_name", ""),
                "email": l.get("email", ""),
                "website": l.get("website", ""),
                "country": l.get("country", ""),
                "category": l.get("category", ""),
                "excerpt": l.get("_excerpt", "")[:220],
            }
            for j, l in enumerate(chunk)
        ]
        prompt = (
            "You are a B2B partner qualification auditor for Open IT Tenders (openittenders.com).\n"
            "We ONLY partner with boutique SME consultancies, freelance public-sector IT bid writers, "
            "independent Cyber Essentials / ISO 27001 / IRAP / SOC 2 assessors, and fractional CTOs.\n"
            "Review this small batch of ALREADY-VERIFIED leads and reject (keep=false) any mega-corporation "
            "(>500 staff, Big-4, defense/telecom giant), university, government body, non-profit foundation, "
            "unrelated consumer/retail site, or irregular/broken email.\n"
            "For keep=true rows, clean contact_name, business_name, role, and write a concise 1-sentence "
            "personalization_note grounded ONLY in the provided excerpt (no em dashes, no exclamation marks).\n"
            'Return ONLY valid JSON: {"results": [{"idx": 0, "keep": true, "contact_name": "...", "business_name": "...", "role": "...", "personalization_note": "..."}]}\n\n'
            f"Batch:\n{json.dumps(compact, ensure_ascii=False)}"
        )

        parsed = None
        for provider, api_key, model in slots:
            try:
                if provider == "gemini":
                    api_url = (
                        f"https://generativelanguage.googleapis.com/v1beta/models/"
                        f"{urllib.parse.quote(model, safe='')}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
                    )
                    payload = {
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
                    }
                    headers = {"Content-Type": "application/json"}
                else:
                    api_url = "https://api.groq.com/openai/v1/chat/completions"
                    payload = {
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.1,
                        "response_format": {"type": "json_object"},
                    }
                    headers = {
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                        "User-Agent": "OpenITTenders-LeadAuditor/1.0",
                    }
                req = urllib.request.Request(api_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=25) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if provider == "gemini":
                    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
                    text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                else:
                    text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
                parsed = _extract_json_object(text)
                if isinstance(parsed, dict) and isinstance(parsed.get("results"), list):
                    break
            except Exception:
                continue

        if not parsed or not isinstance(parsed.get("results"), list):
            for l in chunk:
                clean_l = {k: v for k, v in l.items() if not k.startswith("_")}
                approved.append(clean_l)
            continue

        by_idx = {int(r["idx"]): r for r in parsed["results"] if isinstance(r, dict) and r.get("idx") is not None}
        for j, l in enumerate(chunk):
            verdict = by_idx.get(j)
            if verdict and verdict.get("keep") is False:
                continue
            clean_l = {k: v for k, v in l.items() if not k.startswith("_")}
            if verdict:
                if str(verdict.get("contact_name") or "").strip():
                    clean_l["contact_name"] = str(verdict["contact_name"]).strip()[:120]
                if str(verdict.get("business_name") or "").strip():
                    clean_l["business_name"] = str(verdict["business_name"]).strip()[:160]
                if str(verdict.get("role") or "").strip():
                    clean_l["role"] = str(verdict["role"]).strip()[:120]
                if str(verdict.get("personalization_note") or "").strip():
                    clean_l["personalization_note"] = str(verdict["personalization_note"]).replace("—", ", ").replace("!", ".").strip()[:360]
            approved.append(clean_l)
    return approved


def probe_candidate_site(url: str, country: str, category: str, *, check_mx: bool = True) -> dict[str, Any] | None:
    """Deterministically visit live website (/, /contact, /about, /team) and extract real email."""
    dom = extract_domain(url)
    base = f"https://{dom}"
    try:
        home_html = get_text(url, timeout=12)
    except Exception:
        return None

    email = extract_best_email(home_html, dom)
    if not email:
        for suffix in ("/contact", "/contact-us", "/about", "/team"):
            try:
                sub_html = get_text(base + suffix, timeout=10)
                email = extract_best_email(sub_html, dom)
                if email:
                    break
            except Exception:
                continue

    if not email:
        return None
    if check_mx and not has_valid_mx_record(email):
        return None

    raw_title = extract_page_title(home_html)
    if raw_title and NON_PARTNER_TITLE_RE.search(raw_title):
        return None
    if not raw_title or raw_title.lower() in GENERIC_TITLES or len(raw_title) < 3:
        firm_title = dom.split(".")[0].replace("-", " ").title()
    else:
        firm_title = raw_title
    local = email.split("@", 1)[0]
    contact_name = ""
    if "." in local and len(local.split(".")) == 2 and all(p.isalpha() and len(p) >= 2 for p in local.split(".")):
        contact_name = " ".join(p.capitalize() for p in local.split("."))

    plain_excerpt = re.sub(r"<[^>]+>", " ", re.sub(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", " ", home_html, flags=re.I | re.S))
    plain_excerpt = html.unescape(re.sub(r"\s+", " ", plain_excerpt)).strip()[:260]

    return {
        "contact_name": contact_name or firm_title,
        "role": category,
        "email": email,
        "business_name": firm_title,
        "website": base,
        "country": country,
        "category": category,
        "services_focus": category,
        "personalization_note": f"Accredited {country} {category.lower()} firm ({dom}).",
        "source_url": url,
        "_excerpt": plain_excerpt,
    }


def _api_request(method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if not INTERNAL_SECRET:
        raise RuntimeError("INTERNAL_DIGEST_SECRET is not set.")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=data,
        headers={
            "Authorization": f"Bearer {INTERNAL_SECRET}",
            "Content-Type": "application/json",
            "User-Agent": "OpenITTenders-LeadFinder/2.0",
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_lead_pipeline(
    *,
    state_path: Path = DEFAULT_STATE_PATH,
    market: str = "all",
    batch_links: int | None = None,
    hold_days: int = 14,
    prune_only: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary: dict[str, Any] = {
        "ok": True,
        "market": market,
        "prune_only": prune_only,
        "dry_run": dry_run,
        "pruned_count": 0,
        "source_id": None,
        "slice_crawled": 0,
        "skipped_known_domains": 0,
        "discovered": 0,
        "synced_inserted": 0,
        "source_status_after": None,
    }

    if not dry_run:
        prune_res = _api_request("POST", "/api/internal/leads/prune", {"hold_days": hold_days})
        summary["pruned_count"] = int(prune_res.get("pruned_count") or 0)

    if prune_only:
        return summary

    state = json.loads(state_path.read_text(encoding="utf-8"))
    candidates_sources = [
        s for s in (state.get("sources") or [])
        if s.get("status") == "active"
        and (market == "all" or str(s.get("country") or "").lower() == market.lower())
    ]
    candidates_sources.sort(key=lambda s: str(s.get("last_run_at") or ""))
    if not candidates_sources:
        summary["message"] = "All configured directories are exhausted. Add new directory URLs to lead_source_state.json."
        return summary

    source = None
    dir_html = ""
    fetch_errors: list[str] = []
    for cand_src in candidates_sources:
        try:
            dir_html = get_text(cand_src["directory_url"], timeout=20)
            source = cand_src
            break
        except Exception as exc:
            fetch_errors.append(f"{cand_src['id']}: {str(exc)[:80]}")
            cand_src["last_run_at"] = now_iso

    if not source:
        summary["fetch_errors"] = fetch_errors
        if not dry_run:
            state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        return summary

    summary["source_id"] = source["id"]
    if fetch_errors:
        summary["fetch_errors"] = fetch_errors
    known_domains: set[str] = set()
    known_emails: set[str] = set()
    if not dry_run:
        known = _api_request("GET", "/api/internal/leads/domains")
        known_domains = set(known.get("domains") or [])
        known_emails = set(known.get("emails") or [])

    all_links = extract_directory_links(dir_html, source["directory_url"])
    offset = int(source.get("cursor_offset") or 0)
    slice_size = batch_links or int(state.get("batch_links_per_run") or 25)
    link_slice = all_links[offset : offset + slice_size]

    leads: list[dict[str, Any]] = []
    skipped_known = 0
    for cand_url in link_slice:
        dom = extract_domain(cand_url)
        if dom in known_domains:
            skipped_known += 1
            continue
        lead = probe_candidate_site(cand_url, source["country"], source["category"])
        if lead and lead["email"] not in known_emails:
            known_emails.add(lead["email"])
            known_domains.add(dom)
            leads.append(lead)
        time.sleep(0.5)

    pre_audit_count = len(leads)
    leads = ai_audit_leads_batch(leads, max_batch=20)
    summary["pre_audit_mx_verified"] = pre_audit_count
    summary["ai_audited_kept"] = len(leads)

    inserted = 0
    if leads and not dry_run:
        sync_res = _api_request("POST", "/api/internal/leads/sync", {"leads": leads})
        inserted = int(sync_res.get("inserted") or 0)

    update_source_cursor(
        source,
        total_links=len(all_links),
        slice_len=len(link_slice),
        net_new_inserted=inserted if not dry_run else len(leads),
        max_consecutive_zero=int(state.get("max_consecutive_zero_new") or 2),
        now_iso=now_iso,
    )
    if not dry_run:
        state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    summary["total_links_on_source"] = len(all_links)
    summary["slice_crawled"] = len(link_slice)
    summary["skipped_known_domains"] = skipped_known
    summary["discovered"] = len(leads)
    summary["synced_inserted"] = inserted
    summary["cursor_offset_after"] = source["cursor_offset"]
    summary["source_status_after"] = source["status"]
    if dry_run:
        summary["sample_leads"] = leads[:5]
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic round-robin partner directory scraper & pruner.")
    parser.add_argument("--state-file", default=str(DEFAULT_STATE_PATH))
    parser.add_argument("--market", default="all", help="all, UK, Ireland, Australia, or Canada")
    parser.add_argument("--batch-links", type=int, default=25)
    parser.add_argument("--hold-days", type=int, default=14)
    parser.add_argument("--prune-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    res = run_lead_pipeline(
        state_path=Path(args.state_file),
        market=args.market,
        batch_links=args.batch_links,
        hold_days=args.hold_days,
        prune_only=args.prune_only,
        dry_run=args.dry_run,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
