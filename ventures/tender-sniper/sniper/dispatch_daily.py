#!/usr/bin/env python3
"""Watermark-driven daily batch dispatcher for Open IT Tenders.

Runs once per day at 06:00 UTC in GitHub Actions so Cloudflare Worker stays at
2 requests/day total:
  1. GET  https://openittenders.com/api/internal/subscribers
  2. Sends Maria's Resend digests (for tenders with first_seen_at > last_email_sent_at)
     and signed customer HTTPS webhooks (for tenders with first_seen_at > last_webhook_sent_at)
  3. POST https://openittenders.com/api/internal/mark-dispatched
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

_VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(_VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(_VENTURE_ROOT))

from sniper.llm_refiner import is_non_english_notice

API_BASE = os.environ.get("OIT_API_BASE", "https://openittenders.com").rstrip("/")
INTERNAL_SECRET = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()
RESEND_KEY = os.environ.get("RESEND_API_KEY", "").strip()
FROM_EMAIL = "Maria at Open IT Tenders <maria@mail.openittenders.com>"
REPLY_TO = "maria@openittenders.com"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _worker_headers(secret: str | None = None, *, json_body: bool = False) -> dict[str, str]:
    tok = (secret if secret is not None else INTERNAL_SECRET).strip()
    headers = {
        "User-Agent": BROWSER_USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
    }
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers

CATEGORY_HUMAN_LABELS = {
    "software-dev": "Software Development",
    "cloud-infra": "Cloud & Infrastructure",
    "cybersecurity": "Cybersecurity",
    "data-analytics": "Data & Analytics",
    "ai-ml": "AI & Machine Learning",
    "it-consulting": "IT Consulting & Advisory",
    "managed-it": "Managed IT & Support",
    "crm-erp": "CRM & ERP",
    "web-mobile-ux": "Web, Mobile & UX",
    "networking-telecom": "Networking & Telecoms",
    "hardware-infra": "Hardware & End-User Devices",
    "gis-iot": "GIS, Spatial & IoT",
}


def is_safe_webhook_url(raw_url: str | None) -> bool:
    s = (raw_url or "").strip()
    if not s or len(s) > 512:
        return False
    try:
        parsed = urllib.parse.urlparse(s)
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower().strip("[]")
    if host in ("localhost", "0.0.0.0") or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
    except ValueError:
        if "." not in host:
            return False
    return True


def format_webhook_tender_item(t: dict, api_base: str = API_BASE, utm_campaign: str = "daily_push") -> dict:
    origin = (api_base or "https://openittenders.com").rstrip("/")
    b = t.get("budget") or {}
    amt = b.get("amount")
    eur_raw = b.get("amount_eur")
    eur_num = round(float(eur_raw)) if eur_raw is not None else (round(float(amt)) if b.get("currency") == "EUR" and amt is not None else 0)
    if amt is not None:
        cur = b.get("currency") or "EUR"
        budget_text = f"{cur} {round(float(amt)):,}"
        if cur != "EUR" and eur_raw is not None:
            budget_text += f" (~EUR {round(float(eur_raw)):,})"
    else:
        budget_text = "Not disclosed"

    raw_cats = ((t.get("taxonomy") or {}).get("categories") or t.get("categories") or [])
    categories = [CATEGORY_HUMAN_LABELS.get(str(c).strip().lower(), str(c).strip()) for c in raw_cats if str(c).strip()]
    slug = str(t.get("slug") or "").strip()
    dl_raw = str(t.get("deadline_at") or "").strip()
    deadline_at = dl_raw[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", dl_raw) else ""
    camp = re.sub(r"[^a-z0-9._-]+", "_", (utm_campaign or "daily_push").strip().lower()).strip("_") or "daily_push"
    utm_qs = f"?utm_source=subscriber_webhook&utm_medium=webhook&utm_campaign={urllib.parse.quote(camp)}"

    return {
        "slug": slug,
        "title": str(t.get("title") or ""),
        "buyer": str((t.get("buyer") or {}).get("name") or t.get("buyer_name") or "Public Authority"),
        "region": str(t.get("region") or ""),
        "country": str(t.get("country_name") or t.get("country") or ""),
        "budget_text": budget_text,
        "budget_eur": eur_num,
        "deadline_at": deadline_at,
        "categories": categories,
        "categories_text": ", ".join(categories),
        "url": f"{origin}/tender/{urllib.parse.quote(slug)}/{utm_qs}" if slug else f"{origin}/{utm_qs}",
    }


def build_webhook_payload(
    event: str,
    sent_at: str,
    company: str,
    tenders: list[dict],
    api_base: str = API_BASE,
    utm_campaign: str = "",
) -> dict:
    eff_camp = utm_campaign or ("webhook_test" if event == "tender.test" else "daily_push")
    items = [format_webhook_tender_item(t, api_base, eff_camp) for t in (tenders or [])[:25]]
    return {
        "event": event,
        "sent_at": sent_at,
        "company": str(company or ""),
        "count": len(items),
        "latest_tender": items[0] if items else None,
        "tenders": items,
    }


def _norm_market(val: str) -> str:
    s = (val or "").strip().upper()
    if s in ("UK", "GB", "UNITED KINGDOM"):
        return "UK"
    if s in ("IE", "IRELAND"):
        return "IE"
    if s in ("AU", "AUSTRALIA"):
        return "AU"
    if s in ("CA", "CANADA"):
        return "CA"
    if s.startswith("EU"):
        return "EU"
    return s


def _parse_iso(ts: str | None) -> float:
    if not ts:
        return 0.0
    try:
        return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def is_tender_enriched(t: dict) -> bool:
    if not isinstance(t, dict):
        return False
    if t.get("analyzed_at") or t.get("executive_summary"):
        return True
    analysis = t.get("analysis")
    if isinstance(analysis, dict) and analysis.get("is_true_it_deliverable") is not False and (
        analysis.get("executive_summary") or analysis.get("deliverables") or analysis.get("_meta")
    ):
        return True
    return False


def match_since(
    tenders: list[dict],
    sub: dict,
    since_iso: str | None,
    *,
    require_enriched: bool = True,
) -> list[dict]:
    markets = {_norm_market(m) for m in json.loads(sub.get("target_markets_json") or "[]") if m}
    cats = {str(c).strip().lower() for c in json.loads(sub.get("categories_json") or "[]") if c}
    min_val = int(sub.get("min_value_eur") or 0)
    min_lead = int(sub.get("min_lead_days") or 0)
    must_kw = [w.strip().lower() for w in (sub.get("must_have_keywords") or "").split(",") if w.strip()]
    excl_kw = [w.strip().lower() for w in (sub.get("exclude_keywords") or "").split(",") if w.strip()]
    since_ts = _parse_iso(since_iso)
    now_dt = datetime.datetime.now(datetime.timezone.utc)
    now_ts = now_dt.timestamp()
    today_start_ts = datetime.datetime(now_dt.year, now_dt.month, now_dt.day, tzinfo=datetime.timezone.utc).timestamp()

    out = []
    for t in tenders:
        if require_enriched and not is_tender_enriched(t):
            continue
        if is_non_english_notice(str(t.get("title") or ""), str(t.get("summary") or ""))[0]:
            continue
        ready_ts = _parse_iso(t.get("analyzed_at") or t.get("first_seen_at") or t.get("published_at"))
        if since_ts > 0 and ready_ts > 0 and ready_ts <= since_ts:
            continue
        if t.get("deadline_at"):
            dl_ts = _parse_iso(t["deadline_at"])
            if dl_ts > 0 and dl_ts < today_start_ts:
                continue
            if min_lead > 0 and dl_ts > 0 and (dl_ts - now_ts) / 86400.0 < min_lead:
                continue
        if markets:
            if _norm_market(t.get("region", "")) not in markets and _norm_market(t.get("country_code", "")) not in markets:
                continue
        if cats:
            t_cats = {str(c).lower() for c in ((t.get("taxonomy") or {}).get("categories") or [])}
            if not (t_cats & cats):
                continue
        if min_val > 0:
            amt = (t.get("budget") or {}).get("amount_eur")
            if amt is None or float(amt) < min_val:
                continue
        summary_text = t.get("executive_summary") or (t.get("analysis") or {}).get("executive_summary") or t.get("summary") or ""
        hay = f"{t.get('title', '')} {summary_text} {(t.get('buyer') or {}).get('name', '')}".lower()
        if excl_kw and any(w in hay for w in excl_kw):
            continue
        if must_kw and not any(w in hay for w in must_kw):
            continue
        out.append(t)
    return sorted(out, key=lambda x: x.get("fit_score", 0), reverse=True)


def _clean_email_excerpt(text: str | None, limit: int = 185) -> str:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    if not s:
        return ""
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(".,;:-")
    return f"{cut}..."


def render_email_html(sub: dict, matched: list[dict]) -> str:
    unsub = f"{API_BASE}/api/unsubscribe?token={urllib.parse.quote(str(sub.get('unsubscribe_token') or ''))}"
    is_weekly = sub.get("digest_frequency") == "weekly"
    camp = "weekly_digest" if is_weekly else "daily_digest"
    brief_utm = f"?utm_source=briefing_email&utm_medium=email&utm_campaign={camp}&utm_content=tender_brief"
    ws_url = f"{API_BASE}/workspace/?utm_source=briefing_email&utm_medium=email&utm_campaign={camp}&utm_content=workspace_cta"
    prefs_url = f"{API_BASE}/workspace/?utm_source=briefing_email&utm_medium=email&utm_campaign={camp}&utm_content=edit_preferences"
    home_url = f"{API_BASE}/?utm_source=briefing_email&utm_medium=email&utm_campaign={camp}&utm_content=header_logo"
    cadence_label = "Weekly Matched Briefing" if is_weekly else "Daily Matched Briefing"

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    today_date = now_utc.date()

    rows = []
    for t in matched[:12]:
        b = t.get("budget") or {}
        amt = b.get("amount")
        cur = b.get("currency") or "EUR"
        eur_raw = b.get("amount_eur")
        budget_main = f"{cur} {round(float(amt)):,}" if amt is not None else "Budget not disclosed"
        budget_sub = f"~EUR {round(float(eur_raw)):,}" if (amt is not None and cur != "EUR" and eur_raw is not None) else ""

        dl_raw = str(t.get("deadline_at") or "").strip()
        if re.match(r"^\d{4}-\d{2}-\d{2}", dl_raw):
            dl_day = dl_raw[:10]
            try:
                days_left = (datetime.date.fromisoformat(dl_day) - today_date).days
                dl_text = f"Due {dl_day} ({days_left}d left)" if days_left >= 0 else f"Due {dl_day}"
            except ValueError:
                dl_text = f"Due {dl_day}"
        else:
            dl_text = "See notice"

        raw_cats = ((t.get("taxonomy") or {}).get("categories") or t.get("categories") or [])[:2]
        cats = [CATEGORY_HUMAN_LABELS.get(str(c).strip().lower(), str(c).strip()) for c in raw_cats if str(c).strip()]
        cat_str = ", ".join(cats) if cats else "IT & Software"
        country = t.get("country_name") or t.get("region") or "Public Sector"
        verdict = "GO" if (t.get("fit_score") or 0) >= 75 else "REVIEW"
        verdict_color = "#15803D" if verdict == "GO" else "#B45309"

        href = f"{API_BASE}/tender/{urllib.parse.quote(str(t.get('slug') or ''))}/{brief_utm}"
        raw_excerpt = (
            t.get("executive_summary")
            or (t.get("analysis") or {}).get("executive_summary")
            or t.get("summary")
            or ""
        )
        excerpt = _clean_email_excerpt(raw_excerpt)
        buyer = (t.get("buyer") or {}).get("name") or "Public Authority"

        rows.append(
            f"<tr>"
            f"<td class='ledger-cell-left' valign='top' style='padding:20px 20px 20px 0;border-bottom:1px solid #D6D3C9;'>"
            f"<div style='font-size:12px;line-height:1.4;font-weight:600;color:#4B5563;margin:0 0 6px;'>"
            f"<span style='color:{verdict_color};font-weight:700;'>{verdict}</span>"
            f"<span style='color:#9CA3AF;'>&nbsp;&middot;&nbsp;</span>"
            f"<span style='color:#0B4F6C;'>{html.escape(str(country))}</span>"
            f"<span style='color:#9CA3AF;'>&nbsp;&middot;&nbsp;</span>"
            f"<span>{html.escape(cat_str)}</span></div>"
            f"<a href='{href}' style=\"font-family:Georgia,'Times New Roman',serif;font-size:19px;line-height:1.32;font-weight:600;color:#111827;text-decoration:none;display:block;margin:0 0 5px;\">{html.escape(str(t.get('title') or ''))}</a>"
            f"<div style='font-size:13px;line-height:1.45;font-weight:600;color:#111827;margin:0 0 6px;'>{html.escape(str(buyer))}</div>"
            + (f"<p style='margin:0;font-size:13.5px;line-height:1.55;color:#4B5563;'>{html.escape(excerpt)}</p>" if excerpt else "")
            + f"</td>"
            f"<td class='ledger-cell-right' valign='top' align='right' width='210' style='width:210px;padding:20px 0;border-bottom:1px solid #D6D3C9;text-align:right;font-variant-numeric:tabular-nums;'>"
            f"<div style='font-size:14px;line-height:1.35;font-weight:700;color:#111827;margin:0 0 2px;'>{html.escape(budget_main)}</div>"
            + (f"<div style='font-size:12px;line-height:1.35;color:#6B7280;margin:0 0 6px;'>{html.escape(budget_sub)}</div>" if budget_sub else "")
            + f"<div style='font-size:12.5px;line-height:1.4;color:#4B5563;margin:0 0 10px;'>{html.escape(dl_text)}</div>"
            f"<a href='{href}' style='font-size:13px;line-height:1.4;font-weight:600;color:#0B4F6C;text-decoration:none;white-space:nowrap;'>View tender brief &rarr;</a>"
            f"</td></tr>"
        )

    company = html.escape((sub.get("company_name") or "").strip() or "there")
    total_cnt = len(matched)
    noun = "contract" if total_cnt == 1 else "contracts"
    overflow_note = (
        f"<p style='margin:14px 0 0;font-size:13px;color:#4B5563;'>+ <strong style='color:#111827;'>{total_cnt - 12}</strong> additional matched {'contract' if total_cnt - 12 == 1 else 'contracts'} waiting in your <a href='{ws_url}' style='color:#0B4F6C;font-weight:600;text-decoration:none;'>Workspace</a>.</p>"
        if total_cnt > 12
        else ""
    )

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8' />"
        "<meta name='viewport' content='width=device-width, initial-scale=1.0' />"
        "<style>"
        "@media only screen and (max-width: 640px) {"
        ".email-shell { padding: 20px 16px !important; }"
        ".header-left, .header-right { display: block !important; width: 100% !important; text-align: left !important; }"
        ".header-right { padding-top: 8px !important; }"
        ".ledger-cell-left, .ledger-cell-right { display: block !important; width: 100% !important; text-align: left !important; }"
        ".ledger-cell-left { border-bottom: 0 !important; padding: 18px 0 8px 0 !important; }"
        ".ledger-cell-right { padding: 0 0 18px 0 !important; }"
        "}"
        "</style></head>"
        "<body style=\"margin:0;padding:0;background-color:#FFFFFF;color:#111827;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;-webkit-font-smoothing:antialiased;\">"
        "<div class='email-shell' style='max-width:820px;margin:0 auto;padding:28px 24px 40px;'>"
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation' style='border-bottom:1px solid #D6D3C9;padding-bottom:18px;margin-bottom:22px;'>"
        "<tr><td class='header-left' valign='middle'>"
        f"<a href='{home_url}' style='text-decoration:none;display:inline-block;'>"
        f"<img src='{API_BASE}/logo-email.png' alt='Open IT Tenders' width='208' style='display:block;width:208px;max-width:100%;height:auto;border:0;' /></a>"
        "</td><td class='header-right' valign='middle' align='right' style='text-align:right;font-size:12.5px;color:#4B5563;'>"
        f"<span>{cadence_label}</span><span style='color:#9CA3AF;'>&nbsp;&middot;&nbsp;</span>"
        f"<a href='{ws_url}' style='color:#0B4F6C;font-weight:600;text-decoration:none;'>Workspace &rarr;</a>"
        "</td></tr></table>"
        f"<p style='margin:0 0 8px;font-size:15px;line-height:1.55;color:#111827;'>Hi {company},</p>"
        f"<p style='margin:0 0 22px;font-size:14.5px;line-height:1.6;color:#4B5563;'><strong style='color:#111827;'>{total_cnt}</strong> newly published public IT {noun} matched your saved markets and criteria since your last briefing. Select any contract below to inspect mandatory certifications, award weightings, deliverables, and official submission portal details.</p>"
        f"<table width='100%' cellpadding='0' cellspacing='0' role='presentation' style='border-top:2px solid #111827;border-collapse:collapse;'>{''.join(rows)}</table>"
        f"{overflow_note}"
        "<div style='margin-top:26px;padding-bottom:24px;border-bottom:1px solid #D6D3C9;'>"
        f"<a href='{ws_url}' style='display:inline-block;background-color:#B45309;color:#FFFFFF;font-size:14px;font-weight:600;padding:11px 20px;border-radius:6px;text-decoration:none;margin-right:16px;'>Open Workspace</a>"
        f"<a href='{prefs_url}' style='display:inline-block;font-size:13.5px;font-weight:600;color:#0B4F6C;text-decoration:none;padding:11px 0;'>Adjust match preferences &rarr;</a>"
        "</div>"
        "<table width='100%' cellpadding='0' cellspacing='0' role='presentation' style='margin-top:20px;'><tr>"
        "<td valign='top' style='font-size:13.5px;line-height:1.55;color:#4B5563;'>Best,<br /><strong style='color:#111827;'>Maria</strong><br />"
        "Open IT Tenders &middot; <a href='mailto:maria@openittenders.com' style='color:#0B4F6C;text-decoration:none;'>maria@openittenders.com</a></td>"
        "<td valign='bottom' align='right' style='text-align:right;font-size:12px;line-height:1.5;color:#6B7280;'>Matched alert for your Open IT Tenders subscription.<br />"
        f"<a href='{unsub}' style='color:#0B4F6C;text-decoration:underline;'>Unsubscribe in one click</a></td>"
        "</tr></table></div></body></html>"
    )


def sync_tenders_to_d1(
    tenders: list[dict],
    *,
    prune: bool = True,
    chunk_size: int = 100,
    api_base: str | None = None,
    internal_secret: str | None = None,
) -> dict:
    base = (api_base or API_BASE).rstrip("/")
    secret = internal_secret if internal_secret is not None else INTERNAL_SECRET
    items = list(tenders or [])
    if not items:
        return {"ok": True, "chunks": 0, "upserted": 0, "vetoed_removed": 0, "pruned_stale": 0}

    step = max(1, int(chunk_size))
    chunks = [items[i : i + step] for i in range(0, len(items), step)]
    total_upserted = 0
    total_vetoed = 0
    total_pruned = 0
    first_synced_at: str | None = None

    for idx, chunk in enumerate(chunks):
        is_last = idx == len(chunks) - 1
        req_payload: dict = {"tenders": chunk, "prune": bool(prune and is_last)}
        if prune and is_last:
            req_payload["allow_prune"] = True
            if first_synced_at:
                req_payload["prune_before"] = first_synced_at

        sreq = urllib.request.Request(
            f"{base}/api/internal/sync-tenders",
            data=json.dumps(req_payload).encode("utf-8"),
            headers=_worker_headers(secret, json_body=True),
            method="POST",
        )
        with urllib.request.urlopen(sreq, timeout=45) as sresp:
            body = sresp.read().decode("utf-8")
            parsed = json.loads(body)
        if not parsed.get("ok"):
            raise RuntimeError(f"sync-tenders chunk {idx + 1}/{len(chunks)} failed: {body}")
        if idx == 0 and isinstance(parsed.get("synced_at"), str) and parsed["synced_at"]:
            first_synced_at = parsed["synced_at"]
        total_upserted += int(parsed.get("upserted") or 0)
        total_vetoed += int(parsed.get("vetoed_removed") or 0)
        total_pruned += int(parsed.get("pruned_stale") or 0)

    summary = {
        "ok": True,
        "chunks": len(chunks),
        "upserted": total_upserted,
        "vetoed_removed": total_vetoed,
        "pruned_stale": total_pruned,
        "first_synced_at": first_synced_at,
    }
    print(f"Synced live tenders to D1: {json.dumps(summary)}")
    if total_upserted + total_vetoed == 0:
        raise RuntimeError(
            f"Refusing silent 0-upsert D1 sync for {len(items)} input tenders across {len(chunks)} chunk(s)."
        )
    return summary


def fetch_enriched_tenders_from_d1() -> list[dict]:
    req = urllib.request.Request(
        f"{API_BASE}/api/internal/enriched-tenders",
        headers=_worker_headers(),
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8")).get("tenders", [])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sync active tenders and dispatch enriched-only subscriber digests & webhooks.")
    parser.add_argument("tenders_path", nargs="?", default="ventures/tender-sniper/output/data/v1/active.json")
    parser.add_argument("--sync-only", action="store_true", help="Only sync active.json to D1 live_tenders without dispatching emails/webhooks.")
    parser.add_argument("--from-d1", action="store_true", help="Skip active.json upload and dispatch strictly enriched tenders already in D1.")
    args = parser.parse_args(argv)

    if not INTERNAL_SECRET:
        print("INTERNAL_DIGEST_SECRET not set; skipping dispatch.")
        return 0

    if not args.from_d1:
        tenders_path = Path(args.tenders_path)
        raw_tenders = json.loads(tenders_path.read_text(encoding="utf-8"))
        try:
            sync_tenders_to_d1(raw_tenders, prune=True)
        except Exception as exc:
            print(f"Warning: failed to sync live_tenders: {exc}", file=sys.stderr)
            if args.sync_only:
                return 1
        if args.sync_only:
            return 0

    # Pull strictly enriched, English-only tenders from D1 (so unenriched overflow rows stay held back until backfilled)
    enriched_tenders = fetch_enriched_tenders_from_d1()
    batch_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()

    # Fetch active subscribers & watermarks
    req = urllib.request.Request(
        f"{API_BASE}/api/internal/subscribers",
        headers=_worker_headers(),
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        subs = json.loads(resp.read().decode("utf-8")).get("subscribers", [])

    updates = []
    emails_sent = 0
    webhooks_sent = 0

    for sub in subs:
        upd = {"user_id": sub["id"]}

        # A. Email watermark check (strictly enriched tenders with analyzed_at > last_email_sent_at)
        if RESEND_KEY and sub.get("digest_frequency") == "daily":
            new_for_email = match_since(enriched_tenders, sub, sub.get("last_email_sent_at"), require_enriched=True)
            if new_for_email:
                payload = json.dumps({
                    "from": FROM_EMAIL,
                    "to": [sub["email"]],
                    "reply_to": REPLY_TO,
                    "subject": f"Today's Open IT Tenders briefing ({len(new_for_email)} new)",
                    "html": render_email_html(sub, new_for_email),
                }).encode("utf-8")
                r = urllib.request.Request(
                    "https://api.resend.com/emails",
                    data=payload,
                    headers={"Authorization": f"Bearer {RESEND_KEY}", "Content-Type": "application/json", "User-Agent": "OpenITTenders-Dispatch/1.0"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(r, timeout=20) as resp:
                        res_data = json.loads(resp.read().decode("utf-8"))
                    upd["email_sent_at"] = batch_ts
                    upd["tender_uids"] = [t["uid"] for t in new_for_email[:12]]
                    upd["resend_message_id"] = res_data.get("id")
                    emails_sent += 1
                except Exception as exc:
                    print(f"Email error for {sub['id']}: {exc}", file=sys.stderr)

        # B. Outbound webhook watermark check (strictly enriched tenders with analyzed_at > last_webhook_sent_at)
        if sub.get("webhook_active") and is_safe_webhook_url(sub.get("webhook_url")):
            new_for_wh = match_since(enriched_tenders, sub, sub.get("last_webhook_sent_at"), require_enriched=True)
            if new_for_wh:
                payload_obj = build_webhook_payload(
                    event="tenders.new",
                    sent_at=batch_ts,
                    company=sub.get("company_name") or "",
                    tenders=new_for_wh[:25],
                    api_base=API_BASE,
                )
                wh_body = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")
                sig = hmac.new((sub.get("webhook_secret") or "").encode("utf-8"), wh_body, hashlib.sha256).hexdigest()
                wreq = urllib.request.Request(
                    sub["webhook_url"],
                    data=wh_body,
                    headers={
                        "Content-Type": "application/json",
                        "X-OIT-Event": "tenders.new",
                        "X-OIT-Signature": f"sha256={sig}",
                        "User-Agent": "OpenITTenders-Webhook/1.0",
                    },
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(wreq, timeout=15) as wresp:
                        if 200 <= wresp.status < 300:
                            upd["webhook_sent_at"] = batch_ts
                            webhooks_sent += 1
                except Exception as exc:
                    print(f"Webhook error for {sub['id']}: {exc}", file=sys.stderr)

        if "email_sent_at" in upd or "webhook_sent_at" in upd:
            updates.append(upd)

    # Persist watermarks + prune expired sessions
    mreq = urllib.request.Request(
        f"{API_BASE}/api/internal/mark-dispatched",
        data=json.dumps({"updates": updates}).encode("utf-8"),
        headers=_worker_headers(json_body=True),
        method="POST",
    )
    with urllib.request.urlopen(mreq, timeout=30) as mresp:
        print(f"Dispatch complete: enriched_pool={len(enriched_tenders)} subscribers={len(subs)} emails={emails_sent} webhooks={webhooks_sent} -> {mresp.read().decode('utf-8')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
