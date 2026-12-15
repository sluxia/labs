#!/usr/bin/env python3
"""Resend-Lean 2-Email Partner Outreach Dispatcher with Triple Zero-Send Safety Locks.

HARD SAFETY RULES:
  1. Defaults to `--dry-run` (0 emails sent, 0 calls to api.resend.com, 0 D1 mutations).
  2. Even if `--live` is passed on the CLI, sending is REFUSED unless the environment
     variable `OUTREACH_LIVE_ENABLED=true` is explicitly set.
  3. Keeps Resend Free Plan lean (default max 6 emails/weekday = <4.5% of 3,000/mo quota,
     zero Resend Audience contacts, zero-Resend-credit Worker List-Unsubscribe header,
     pre-send live DNS MX + website HTTP check, and automatic daily quota reserve brake).
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import hmac
import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from sniper.deep_enricher import _extract_json_object, build_provider_slots
from sniper.http_client import get_text
from sniper.partner_lead_finder import has_valid_mx_record

API_BASE = os.environ.get("OIT_API_BASE", "https://openittenders.com").rstrip("/")
FROM_ADDRESS = "Robert M. <robert.m@connect.openittenders.com>"
REPLY_TO_ADDRESS = "robert.m@connect.openittenders.com"

UTM_EMAIL_1_URL = (
    "https://openittenders.com/partners/"
    "?utm_source=partner_outreach&utm_medium=email&utm_campaign=email_1"
)
UTM_EMAIL_2_URL = (
    "https://openittenders.com/tools/readiness-check/"
    "?utm_source=partner_outreach&utm_medium=email&utm_campaign=email_2"
)

MIN_RESEND_DAILY_RESERVE = 50

CORE_BANNED_WORDS = frozenset({
    "actually", "additionally", "arguably", "best", "boasts", "boost", "broadly",
    "catch", "catches", "catching", "caught", "certainly", "commonly", "crucial",
    "delve", "delving", "elevate", "empower", "ensure", "ensuring", "expose",
    "exposed", "exposes", "exposing", "foster", "frequently", "game-changer",
    "generally", "groundbreaking", "harness", "innovative", "intricate", "key",
    "landscape", "leverage", "leveraging", "meticulous", "moreover", "most",
    "mostly", "navigate", "navigating", "navigation", "next-generation", "normally",
    "numerous", "often", "ongoing", "optimize", "orchestrate", "orchestration",
    "paramount", "perhaps", "pivotal", "playbook", "playbooks", "possibly",
    "potentially", "probably", "profound", "rarely", "real-time", "revolutionize",
    "rich", "robust", "seamless", "seamlessly", "simply", "somewhat", "stall",
    "stalled", "stalling", "stalls", "streamline", "supercharge", "tapestry",
    "telemetry", "testament", "transformative", "triage", "truly", "typically",
    "ultimate", "underscore", "unleash", "unlock", "unprecedented", "usually",
    "utilize", "valuable", "various", "vibrant", "virtually", "vital",
})

CORE_BANNED_PHRASES = (
    "a lot of", "all in one place", "as you can see", "at the end of the day",
    "can lead to", "comes down to", "comes in", "due to the fact that",
    "end-to-end", "going forward", "here's the thing", "high-quality",
    "i hope this helps", "in many cases", "in most cases", "in order to",
    "in terms of", "it's not just", "let me know", "more than just",
    "not only", "of course", "tend to", "tends to", "that is where",
    "that's where", "this is where", "when it comes to",
)

OPSEC_FORBIDDEN_RE = re.compile(
    r"\b(astro|cloudflare|d1|sqlite|github\s+actions|resend|wrangler|unifiedtenderv1|ocds|mcp|webhook|scraper|python)\b",
    re.IGNORECASE,
)
HEAVY_HTML_RE = re.compile(r"<\s*(table|style|img|svg|div\s+style|button)\b", re.IGNORECASE)
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
ANCHOR_RE = re.compile(r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
TAG_STRIP_RE = re.compile(r"<[^>]+>")


def _load_banned_tokens() -> tuple[set[str], list[str]]:
    words = set(CORE_BANNED_WORDS)
    phrases = list(CORE_BANNED_PHRASES)
    local_yaml = Path.home() / ".agents" / "skills" / "my-voice" / "banned.yaml"
    if local_yaml.is_file():
        mode = None
        for line in local_yaml.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s == "banned_words:":
                mode = "w"
            elif s == "banned_phrases:":
                mode = "p"
            elif s.startswith("- "):
                val = s[2:].strip().strip("'\"").lower()
                if not val:
                    continue
                if mode == "w":
                    words.add(val)
                elif mode == "p":
                    phrases.append(val)
    return words, phrases


def can_send_live(live_flag: bool, env: Mapping[str, str] | None = None) -> bool:
    """Triple safety gate: requires BOTH CLI --live AND env OUTREACH_LIVE_ENABLED=true."""
    if not live_flag:
        return False
    e = env if env is not None else os.environ
    return str(e.get("OUTREACH_LIVE_ENABLED", "")).strip().lower() == "true"


def sign_outreach_unsub_url(email: str, secret: str, app_origin: str = API_BASE) -> str:
    clean = str(email or "").strip().lower()
    sig = hmac.new(
        str(secret or "").encode("utf-8"),
        f"outreach-unsub:{clean}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    origin = app_origin.rstrip("/")
    return f"{origin}/api/outreach/unsubscribe?e={urllib.parse.quote(clean, safe='')}&sig={sig}"


def strip_html_to_words(raw_html: str) -> str:
    txt = TAG_STRIP_RE.sub(" ", str(raw_html or ""))
    return re.sub(r"\s+", " ", html.unescape(txt)).strip()


def sanitize_focus_phrase(raw: str) -> str:
    """Clean raw scraped focus strings of banned words or punctuation."""
    s = str(raw or "").strip()
    s = s.replace("—", ", ").replace("–", ", ").replace("!", "")
    replacements = {
        r"\bnavigation\b": "guidance",
        r"\bnavigating\b": "working through",
        r"\bnavigate\b": "work through",
        r"\bplaybooks?\b": "frameworks",
        r"\bstreamline\b": "simplify",
        r"\bleverage\b": "use",
        r"\brobust\b": "structured",
        r"\bseamless\b": "direct",
        r"\bunlock\b": "open",
        r"\boften\b": "",
        r"\btypically\b": "",
        r"\bmost\b": "many",
        r"\bkey\b": "core",
        r"\bstall(?:s|ed|ing)?\b": "slow",
        r"\bcatch(?:es|ing)?\b": "spot",
        r"\bexpose(?:s|d|ing)?\b": "surface",
    }
    for pat, rep in replacements.items():
        s = re.sub(pat, rep, s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip(" ,.;:")


def first_name_greeting(contact_name: str, business_name: str) -> str:
    cname = str(contact_name or "").strip()
    if cname and not any(tok in cname.lower() for tok in ("team", "info", "office", "admin", "hello", "contact")):
        first = cname.split()[0].strip(",.")
        if len(first) >= 2 and first.isalpha():
            return f"Hi {first},"
    bname = str(business_name or "").strip()
    if bname:
        return f"Hi {bname} desk,"
    return "Hello,"


def market_descriptor(country: str) -> str:
    c = str(country or "").strip()
    mapping = {
        "UK": "UK",
        "United Kingdom": "UK",
        "Ireland": "Irish",
        "Australia": "Australian",
        "Canada": "Canadian",
        "EU": "European",
    }
    return mapping.get(c, "public-sector")


def build_deterministic_draft(lead: dict[str, Any], step: int) -> dict[str, str]:
    """100% deterministic my-voice-clean 2-paragraph Email 1 or Email 2 draft."""
    greeting = first_name_greeting(lead.get("contact_name", ""), lead.get("business_name", ""))
    biz = sanitize_focus_phrase(lead.get("business_name") or "your practice") or "your practice"
    focus = sanitize_focus_phrase(lead.get("services_focus") or lead.get("category") or "public-sector advisory")
    mkt = market_descriptor(lead.get("country", ""))

    base_subject = str(lead.get("first_subject") or "").strip()
    if not base_subject:
        short_biz = biz[:42].strip()
        base_subject = f"{short_biz} and {mkt} public IT tenders"

    if step == 2:
        subject = base_subject if base_subject.lower().startswith("re:") else f"Re: {base_subject}"
        p1_html = (
            f"Following up one final time on my note below. Even outside a formal referral setup, "
            f"any {mkt} software or technology supplier you advise at {html.escape(biz)} can run our free "
            f'<a href="{UTM_EMAIL_2_URL}">Readiness and Turnover Checker</a> to check live public IT contracts '
            f"against their revenue band and certifications."
        )
        p2_html = (
            f"If you decide later that a custom {html.escape(biz)} referral code (10% recurring share) and "
            f"complimentary workspace access are useful for your clients, reply anytime and I will set both up for you."
        )
        p1_txt = (
            f"Following up one final time on my note below. Even outside a formal referral setup, "
            f"any {mkt} software or technology supplier you advise at {biz} can run our free "
            f"Readiness and Turnover Checker ({UTM_EMAIL_2_URL}) to check live public IT contracts "
            f"against their revenue band and certifications."
        )
        p2_txt = (
            f"If you decide later that a custom {biz} referral code (10% recurring share) and "
            f"complimentary workspace access are useful for your clients, reply anytime and I will set both up for you."
        )
    else:
        subject = base_subject
        p1_html = (
            f"I read through your {html.escape(focus.lower())} work at {html.escape(biz)} supporting technology "
            f"and digital suppliers. We built Open IT Tenders to filter open {mkt} and English-market public-sector "
            f"software, cloud, cybersecurity, data, and AI contracts into plain-English qualification briefs, "
            f"turnover checks, and submission deadlines before bid writing begins."
        )
        p2_html = (
            f'Our <a href="{UTM_EMAIL_1_URL}">partner program</a> pays advisers a 10% recurring revenue share '
            f"($7.90 per month on each $79 per month subscriber) while referred clients stay active, alongside a "
            f"free Readiness Checker you can share under your referral code. Reply here if you would like a custom "
            f"{html.escape(biz)} referral link and complimentary workspace access to inspect the briefs directly."
        )
        p1_txt = (
            f"I read through your {focus.lower()} work at {biz} supporting technology and digital suppliers. "
            f"We built Open IT Tenders to filter open {mkt} and English-market public-sector software, cloud, "
            f"cybersecurity, data, and AI contracts into plain-English qualification briefs, turnover checks, "
            f"and submission deadlines before bid writing begins."
        )
        p2_txt = (
            f"Our partner program ({UTM_EMAIL_1_URL}) pays advisers a 10% recurring revenue share "
            f"($7.90 per month on each $79 per month subscriber) while referred clients stay active, alongside a "
            f"free Readiness Checker you can share under your referral code. Reply here if you would like a custom "
            f"{biz} referral link and complimentary workspace access to inspect the briefs directly."
        )

    html_body = (
        f"<p>{html.escape(greeting)}</p>"
        f"<p>{p1_html}</p>"
        f"<p>{p2_html}</p>"
        f"<p>Robert M.<br>Partnerships, Open IT Tenders</p>"
    )
    text_body = (
        f"{greeting}\n\n"
        f"{p1_txt}\n\n"
        f"{p2_txt}\n\n"
        f"Robert M.\nPartnerships, Open IT Tenders"
    )
    return {"subject": subject, "html": html_body, "text": text_body}


def audit_outreach_draft(draft: dict[str, str], step: int) -> list[str]:
    """Deterministic pre-send audit enforcing my-voice, banned.yaml, OpSec, plain HTML, and exact UTM link."""
    errors: list[str] = []
    subject = str(draft.get("subject") or "").strip()
    html_body = str(draft.get("html") or "").strip()
    text_body = str(draft.get("text") or "").strip()

    if not subject or len(subject) > 120:
        errors.append("invalid_subject_length")
    if step == 2 and not subject.lower().startswith("re:"):
        errors.append("step2_subject_must_start_with_re")

    expected_url = UTM_EMAIL_1_URL if step == 1 else UTM_EMAIL_2_URL
    anchors = ANCHOR_RE.findall(html_body)
    if len(anchors) != 1:
        errors.append(f"expected_exactly_1_anchor_got_{len(anchors)}")
    elif anchors[0][0] != expected_url:
        errors.append("anchor_url_mismatch")

    if HEAVY_HTML_RE.search(html_body):
        errors.append("heavy_html_forbidden")

    plain_combined = f"{subject}\n{strip_html_to_words(html_body)}\n{text_body}"
    if "—" in plain_combined or "!" in plain_combined:
        errors.append("em_dash_or_exclamation_forbidden")
    if EMOJI_RE.search(plain_combined):
        errors.append("emoji_forbidden")
    if OPSEC_FORBIDDEN_RE.search(plain_combined):
        errors.append("opsec_leak")

    word_count = len(strip_html_to_words(html_body).split())
    min_w, max_w = (70, 160) if step == 1 else (48, 125)
    if word_count < min_w or word_count > max_w:
        errors.append(f"word_count_out_of_bounds_{word_count}")

    banned_words, banned_phrases = _load_banned_tokens()
    prose_without_urls = re.sub(r"https?://\S+", " ", f"{subject}\n{strip_html_to_words(html_body)}")
    for w in banned_words:
        if re.search(rf"\b{re.escape(w)}\b", prose_without_urls, re.IGNORECASE):
            errors.append(f"banned_word:{w}")
            break
    for p in banned_phrases:
        if re.search(rf"\b{re.escape(p)}\b", prose_without_urls, re.IGNORECASE):
            errors.append(f"banned_phrase:{p}")
            break

    return errors


def draft_outreach_email(
    lead: dict[str, Any],
    step: int,
    *,
    site_excerpt: str = "",
    env: Mapping[str, str] | None = None,
    cooled_slots: set[tuple[str, str, str]] | None = None,
) -> dict[str, Any]:
    """Drafts 2-paragraph Email 1 or Email 2 using CSV LLM slots, falling back to deterministic draft if audited out."""
    fallback = build_deterministic_draft(lead, step)
    e = env if env is not None else os.environ
    slots = build_provider_slots(dict(e))
    if not slots or not site_excerpt.strip():
        return {**fallback, "source": "deterministic"}

    cooled = cooled_slots if cooled_slots is not None else set()
    greeting = first_name_greeting(lead.get("contact_name", ""), lead.get("business_name", ""))
    biz = str(lead.get("business_name") or "your practice").strip()
    mkt = market_descriptor(lead.get("country", ""))
    base_subject = str(lead.get("first_subject") or f"{biz[:42].strip()} and {mkt} public IT tenders").strip()

    if step == 1:
        prompt = (
            "Write ONE concise Sentence 1 (18-28 words) opening an email to a B2B procurement/cyber/agency adviser, "
            "referencing ONLY a concrete service verified in their website excerpt below.\n"
            "Rules: Start directly with 'I read through your ...'. Zero em dashes, zero exclamation marks, zero hype adjectives, "
            "and NEVER use words like navigate, navigating, navigation, playbook, leverage, robust, seamless, unlock, often, typically, most, key, catch, expose, or stall.\n"
            'Return ONLY valid JSON: {"opening_sentence": "..."}\n\n'
            f"Business: {biz} ({mkt})\nWebsite excerpt:\n{site_excerpt[:600]}"
        )
    else:
        return {**fallback, "source": "deterministic"}

    for slot in slots:
        if slot in cooled:
            continue
        provider, api_key, model = slot
        try:
            if provider == "gemini":
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{urllib.parse.quote(model, safe='')}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
                )
                payload = {
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.15, "responseMimeType": "application/json"},
                }
                headers = {"Content-Type": "application/json"}
            else:
                url = "https://api.groq.com/openai/v1/chat/completions"
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.15,
                    "response_format": {"type": "json_object"},
                }
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "OpenITTenders-OutreachDrafter/1.0",
                }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            if provider == "gemini":
                parts = (((raw.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
                txt = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
            else:
                txt = (((raw.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            parsed = _extract_json_object(txt)
            opening = str((parsed or {}).get("opening_sentence") or "").strip()
            if opening:
                opening = sanitize_focus_phrase(opening)
                if not opening.endswith("."):
                    opening += "."
                p1_tail = (
                    f"We built Open IT Tenders to filter open {mkt} and English-market public-sector "
                    f"software, cloud, cybersecurity, data, and AI contracts into plain-English qualification briefs, "
                    f"turnover checks, and submission deadlines before bid writing begins."
                )
                p2_html = (
                    f'Our <a href="{UTM_EMAIL_1_URL}">partner program</a> pays advisers a 10% recurring revenue share '
                    f"($7.90 per month on each $79 per month subscriber) while referred clients stay active, alongside a "
                    f"free Readiness Checker you can share under your referral code. Reply here if you would like a custom "
                    f"{html.escape(biz)} referral link and complimentary workspace access to inspect the briefs directly."
                )
                p2_txt = (
                    f"Our partner program ({UTM_EMAIL_1_URL}) pays advisers a 10% recurring revenue share "
                    f"($7.90 per month on each $79 per month subscriber) while referred clients stay active, alongside a "
                    f"free Readiness Checker you can share under your referral code. Reply here if you would like a custom "
                    f"{biz} referral link and complimentary workspace access to inspect the briefs directly."
                )
                candidate = {
                    "subject": base_subject,
                    "html": (
                        f"<p>{html.escape(greeting)}</p>"
                        f"<p>{html.escape(opening)} {p1_tail}</p>"
                        f"<p>{p2_html}</p>"
                        f"<p>Robert M.<br>Partnerships, Open IT Tenders</p>"
                    ),
                    "text": (
                        f"{greeting}\n\n"
                        f"{opening} {p1_tail}\n\n"
                        f"{p2_txt}\n\n"
                        f"Robert M.\nPartnerships, Open IT Tenders"
                    ),
                }
                if not audit_outreach_draft(candidate, step=1):
                    return {**candidate, "source": f"{provider}:{model}"}
        except urllib.error.HTTPError as err:
            if err.code in (400, 401, 403, 404, 429):
                cooled.add(slot)
            continue
        except Exception:
            continue

    return {**fallback, "source": "deterministic"}


def verify_lead_deliverable_and_excerpt(lead: dict[str, Any]) -> tuple[bool, str, str]:
    """Pre-send live DNS MX + website reachability gate so dead domains never burn Resend quota."""
    email = str(lead.get("email") or "").strip().lower()
    if not email or not has_valid_mx_record(email):
        return False, "no_mx", ""

    website = str(lead.get("website") or "").strip()
    if not website:
        return True, "ok_no_site", ""

    try:
        raw_html = get_text(website, timeout=10, max_retries=1)
        cleaned = TAG_STRIP_RE.sub(" ", raw_html or "")
        excerpt = re.sub(r"\s+", " ", html.unescape(cleaned)).strip()[:700]
        return True, "ok", excerpt
    except RuntimeError as err:
        msg = str(err)
        if any(code in msg for code in ("HTTP 404", "HTTP 410", "Name or service not known", "nodename nor servname")):
            return False, "dead_website", ""
        # Transient 403/timeout on WAF-protected consultancy site -> still MX-valid, use deterministic services_focus
        return True, "ok_waf_fallback", ""
    except Exception:
        return True, "ok_fallback", ""


def _worker_api(method: str, path: str, secret: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{API_BASE}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {secret}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "OpenITTenders-PartnerOutreach/1.0",
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_via_resend(
    *,
    resend_api_key: str,
    to_email: str,
    draft: dict[str, str],
    unsub_url: str,
) -> tuple[str | None, int | None]:
    """Send 1 plain 1-to-1 email via Resend and return (resend_message_id, daily_remaining_quota)."""
    payload = {
        "from": FROM_ADDRESS,
        "reply_to": REPLY_TO_ADDRESS,
        "to": [to_email],
        "subject": draft["subject"],
        "html": draft["html"],
        "text": draft["text"],
        "headers": {
            "List-Unsubscribe": f"<{unsub_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {resend_api_key}",
            "Content-Type": "application/json",
            "User-Agent": "OpenITTenders-PartnerOutreach/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        daily_rem = None
        for hdr in ("x-resend-daily-quota-remaining", "ratelimit-remaining"):
            val = resp.headers.get(hdr)
            if val is not None and str(val).isdigit():
                daily_rem = int(val)
                break
        body = json.loads(resp.read().decode("utf-8"))
        return str(body.get("id") or ""), daily_rem


def run_outreach(
    *,
    live_flag: bool = False,
    max_sends: int = 6,
    followup_days: int = 6,
    market: str = "all",
    allow_weekend: bool = False,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    e = env if env is not None else os.environ
    is_live = can_send_live(live_flag, e)
    mode_label = "LIVE" if is_live else "DRY-RUN (0 emails sent)"
    print(f"[outreach] Starting Partner Outreach Dispatcher — mode={mode_label}")

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if is_live and not allow_weekend and now_utc.weekday() >= 5:
        print("[outreach] Weekend guard active — skipping live partner outreach until Monday.")
        return {"mode": mode_label, "sent": 0, "skipped_weekend": True}

    internal_secret = str(e.get("INTERNAL_DIGEST_SECRET") or "").strip()
    if not internal_secret:
        raise RuntimeError("INTERNAL_DIGEST_SECRET is required to read the D1 outreach queue.")

    resend_key = str(e.get("RESEND_OUTREACH_API_KEY") or e.get("RESEND_API_KEY") or "").strip()
    if is_live and not resend_key:
        raise RuntimeError("RESEND_OUTREACH_API_KEY (or RESEND_API_KEY) is required for live sending.")

    max_total = max(1, min(15, int(max_sends)))
    max_e2 = min(2, max_total // 2)
    max_e1 = max_total - max_e2

    q_path = (
        f"/api/internal/leads/outreach-queue"
        f"?max_email1={max_e1}&max_email2={max_e2}&followup_days={int(followup_days)}"
        f"&market={urllib.parse.quote(market, safe='')}"
    )
    queue = _worker_api("GET", q_path, internal_secret)
    due_e2 = queue.get("email_2_due") or []
    new_e1 = queue.get("email_1_new") or []

    plan: list[tuple[int, dict[str, Any]]] = [(2, row) for row in due_e2] + [(1, row) for row in new_e1]
    plan = plan[:max_total]
    print(f"[outreach] Loaded {len(plan)} candidate(s) (Email 2 due={len(due_e2)}, Email 1 new={len(new_e1)})")

    cooled_slots: set[tuple[str, str, str]] = set()
    previews: list[dict[str, Any]] = []
    sent_count = 0
    suppressed_count = 0

    for idx, (step, lead) in enumerate(plan):
        email = str(lead.get("email") or "").strip().lower()
        ok_deliv, reason, excerpt = verify_lead_deliverable_and_excerpt(lead)
        if not ok_deliv:
            print(f"[outreach] Lead {email} failed pre-send gate ({reason}) — suppressing so 0 Resend credits burn.")
            if is_live:
                _worker_api("POST", "/api/internal/leads/suppress", internal_secret, {"email": email, "reason": "bounced"})
            suppressed_count += 1
            continue

        draft = draft_outreach_email(lead, step, site_excerpt=excerpt, env=e, cooled_slots=cooled_slots)
        audit_errs = audit_outreach_draft(draft, step)
        if audit_errs:
            print(f"[outreach] Skipping {email} — draft failed pre-send audit: {audit_errs}")
            continue

        unsub_url = sign_outreach_unsub_url(email, internal_secret)
        if not is_live:
            previews.append({
                "step": step,
                "to": email,
                "business_name": lead.get("business_name", ""),
                "subject": draft["subject"],
                "source": draft.get("source", "deterministic"),
                "word_count": len(strip_html_to_words(draft["html"]).split()),
                "text_preview": draft["text"],
            })
            print(f"[DRY-RUN] Prepared Email {step} -> {email} | Subject: {draft['subject']} ({draft.get('source')})")
            continue

        try:
            msg_id, daily_rem = send_via_resend(
                resend_api_key=resend_key,
                to_email=email,
                draft=draft,
                unsub_url=unsub_url,
            )
            _worker_api(
                "POST",
                "/api/internal/leads/mark-sent",
                internal_secret,
                {"id": lead["id"], "step": step, "subject": draft["subject"], "resend_id": msg_id or ""},
            )
            sent_count += 1
            print(f"[LIVE] Sent Email {step} -> {email} (resend_id={msg_id}, quota_rem={daily_rem})")
            if daily_rem is not None and daily_rem < MIN_RESEND_DAILY_RESERVE:
                print(
                    f"[outreach] Resend daily quota brake triggered ({daily_rem} < {MIN_RESEND_DAILY_RESERVE} reserve) — stopping early."
                )
                break
            if idx < len(plan) - 1:
                time.sleep(2.0)
        except urllib.error.HTTPError as err:
            if err.code == 429:
                print("[outreach] Resend HTTP 429 rate/quota limit reached — stopping immediately.")
                break
            print(f"[outreach] Resend HTTP {err.code} on {email} — skipping.")

    return {
        "mode": mode_label,
        "candidates": len(plan),
        "sent": sent_count,
        "suppressed_pre_send": suppressed_count,
        "dry_run_previews": previews,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Resend-lean 2-email partner outreach dispatcher (dry-run by default).")
    parser.add_argument("--live", action="store_true", help="Attempt live sending (STILL blocked unless OUTREACH_LIVE_ENABLED=true).")
    parser.add_argument("--max-sends", type=int, default=6, help="Max emails per weekday run (default 6 to keep Resend Free Plan lean).")
    parser.add_argument("--followup-days", type=int, default=6, help="Minimum days after Email 1 before sending final Email 2 (default 6).")
    parser.add_argument("--market", default="all", help="Filter by country/market (all, UK, EU, Ireland, Australia, Canada).")
    parser.add_argument("--allow-weekend", action="store_true", help="Allow weekend sends when live.")
    parser.add_argument("--preview-out", default="", help="Optional JSON path to write dry-run previews.")
    args = parser.parse_args()

    result = run_outreach(
        live_flag=args.live,
        max_sends=args.max_sends,
        followup_days=args.followup_days,
        market=args.market,
        allow_weekend=args.allow_weekend,
    )
    if args.preview_out:
        out_path = Path(args.preview_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[outreach] Wrote summary to {out_path}")


if __name__ == "__main__":
    main()
