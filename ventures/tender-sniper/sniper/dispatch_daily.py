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

import datetime
import hashlib
import hmac
import html
import json
import os
import sys
import urllib.request
from pathlib import Path

API_BASE = os.environ.get("OIT_API_BASE", "https://openittenders.com").rstrip("/")
INTERNAL_SECRET = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()
RESEND_KEY = os.environ.get("RESEND_API_KEY", "").strip()
FROM_EMAIL = "Maria at Open IT Tenders <maria@mail.openittenders.com>"
REPLY_TO = "maria@openittenders.com"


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


def match_since(tenders: list[dict], sub: dict, since_iso: str | None) -> list[dict]:
    markets = {_norm_market(m) for m in json.loads(sub.get("target_markets_json") or "[]") if m}
    cats = {str(c).strip().lower() for c in json.loads(sub.get("categories_json") or "[]") if c}
    min_val = int(sub.get("min_value_eur") or 0)
    min_lead = int(sub.get("min_lead_days") or 0)
    must_kw = [w.strip().lower() for w in (sub.get("must_have_keywords") or "").split(",") if w.strip()]
    excl_kw = [w.strip().lower() for w in (sub.get("exclude_keywords") or "").split(",") if w.strip()]
    since_ts = _parse_iso(since_iso)
    now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()

    out = []
    for t in tenders:
        seen_ts = _parse_iso(t.get("first_seen_at") or t.get("published_at"))
        if since_ts > 0 and seen_ts > 0 and seen_ts <= since_ts:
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
        if min_lead > 0 and t.get("deadline_at"):
            dl_ts = _parse_iso(t["deadline_at"])
            if dl_ts > 0 and (dl_ts - now_ts) / 86400.0 < min_lead:
                continue
        hay = f"{t.get('title', '')} {t.get('summary', '')} {(t.get('buyer') or {}).get('name', '')}".lower()
        if excl_kw and any(w in hay for w in excl_kw):
            continue
        if must_kw and not any(w in hay for w in must_kw):
            continue
        out.append(t)
    return sorted(out, key=lambda x: x.get("fit_score", 0), reverse=True)


def render_email_html(sub: dict, matched: list[dict]) -> str:
    unsub = f"{API_BASE}/api/unsubscribe?token={sub['unsubscribe_token']}"
    rows = []
    for t in matched[:12]:
        b = t.get("budget") or {}
        budget = f"{b.get('currency', '')} {b['amount']:,.0f}" if b.get("amount") else "Undisclosed"
        deadline = (t.get("deadline_at") or "See notice")[:10]
        href = f"{API_BASE}/tender/{t['slug']}/"
        rows.append(
            f"<tr><td style='padding:16px 0;border-bottom:1px solid #e5e7eb;'>"
            f"<div style='font-size:12px;font-weight:700;color:#0B4F6C;text-transform:uppercase;letter-spacing:0.05em;margin-bottom:4px;'>"
            f"{html.escape(t.get('region',''))} · {html.escape(t.get('country_name',''))} · {html.escape(budget)} · Due {html.escape(deadline)}</div>"
            f"<a href='{href}' style='font-family:Georgia,serif;font-size:18px;font-weight:600;color:#111827;text-decoration:none;display:block;margin-bottom:4px;'>{html.escape(t.get('title',''))}</a>"
            f"<div style='font-size:13px;color:#4B5563;margin-bottom:6px;'>{html.escape((t.get('buyer') or {}).get('name','Public Authority'))}</div>"
            f"<a href='{href}' style='font-size:13px;font-weight:600;color:#0B4F6C;text-decoration:none;'>View tender brief &rarr;</a>"
            f"</td></tr>"
        )
    company = html.escape(sub.get("company_name") or "there")
    return (
        f"<div style='background:#F6F5F1;padding:32px 16px;font-family:-apple-system,sans-serif;color:#111827;'>"
        f"<div style='max-width:600px;margin:0 auto;background:#FFFFFF;border:1px solid #d6d3c9;border-radius:8px;overflow:hidden;'>"
        f"<div style='background:#0B0F17;padding:22px 28px;border-bottom:4px solid #F59E0B;'>"
        f"<div style='font-family:Georgia,serif;font-size:16px;font-weight:600;letter-spacing:0.06em;color:#F3F4F6;'>OPEN IT TENDERS</div></div>"
        f"<div style='padding:24px 28px;'><p style='margin:0 0 12px;'>Hi {company},</p>"
        f"<p style='margin:0 0 18px;color:#4B5563;'>Here are <strong>{len(matched)}</strong> new IT opportunities published since your last briefing.</p>"
        f"<table width='100%' cellpadding='0' cellspacing='0'>{''.join(rows)}</table>"
        f"<div style='margin-top:24px;'><a href='{API_BASE}/workspace/' style='display:inline-block;background:#B45309;color:#FFFFFF;font-size:14px;font-weight:600;padding:11px 20px;border-radius:6px;text-decoration:none;'>Open workspace</a></div>"
        f"<p style='margin:24px 0 0;font-size:14px;color:#4B5563;'>Best,<br/><strong>Maria</strong><br/>Open IT Tenders · maria@openittenders.com</p>"
        f"<p style='margin:20px 0 0;padding-top:14px;border-top:1px solid #e5e7eb;font-size:12px;color:#6B7280;'><a href='{unsub}' style='color:#0B4F6C;'>Unsubscribe in one click</a></p>"
        f"</div></div></div>"
    )


def main() -> int:
    if not INTERNAL_SECRET:
        print("INTERNAL_DIGEST_SECRET not set; skipping dispatch.")
        return 0

    tenders_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("ventures/tender-sniper/output/data/v1/active.json")
    tenders = json.loads(tenders_path.read_text(encoding="utf-8"))
    batch_ts = datetime.datetime.now(datetime.timezone.utc).isoformat()

    # Worker Request #1: Fetch active subscribers & watermarks
    req = urllib.request.Request(
        f"{API_BASE}/api/internal/subscribers",
        headers={"Authorization": f"Bearer {INTERNAL_SECRET}", "User-Agent": "OpenITTenders-Dispatch/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        subs = json.loads(resp.read().decode("utf-8")).get("subscribers", [])

    updates = []
    emails_sent = 0
    webhooks_sent = 0

    for sub in subs:
        upd = {"user_id": sub["id"]}

        # A. Email watermark check
        if RESEND_KEY and sub.get("digest_frequency") == "daily":
            new_for_email = match_since(tenders, sub, sub.get("last_email_sent_at"))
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

        # B. Outbound webhook watermark check
        if sub.get("webhook_active") and sub.get("webhook_url"):
            new_for_wh = match_since(tenders, sub, sub.get("last_webhook_sent_at"))
            if new_for_wh:
                wh_body = json.dumps({
                    "event": "tenders.new",
                    "sent_at": batch_ts,
                    "count": len(new_for_wh),
                    "tenders": [
                        {
                            "uid": t["uid"],
                            "title": t["title"],
                            "buyer": (t.get("buyer") or {}).get("name"),
                            "region": t.get("region"),
                            "country": t.get("country_name"),
                            "budget": t.get("budget"),
                            "deadline_at": t.get("deadline_at"),
                            "categories": (t.get("taxonomy") or {}).get("categories", []),
                            "url": f"{API_BASE}/tender/{t['slug']}/",
                        }
                        for t in new_for_wh[:25]
                    ],
                }).encode("utf-8")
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

    # Worker Request #0: Sync latest active tenders into D1 live_tenders for subscriber briefs & matched feed
    try:
        sreq = urllib.request.Request(
            f"{API_BASE}/api/internal/sync-tenders",
            data=json.dumps({"tenders": tenders, "prune": True}).encode("utf-8"),
            headers={"Authorization": f"Bearer {INTERNAL_SECRET}", "Content-Type": "application/json", "User-Agent": "OpenITTenders-Dispatch/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(sreq, timeout=45) as sresp:
            print(f"Synced live tenders to D1: {sresp.read().decode('utf-8')}")
    except Exception as exc:
        print(f"Warning: failed to sync live_tenders: {exc}", file=sys.stderr)

    # Worker Request #2: Persist watermarks + prune expired sessions
    mreq = urllib.request.Request(
        f"{API_BASE}/api/internal/mark-dispatched",
        data=json.dumps({"updates": updates}).encode("utf-8"),
        headers={"Authorization": f"Bearer {INTERNAL_SECRET}", "Content-Type": "application/json", "User-Agent": "OpenITTenders-Dispatch/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(mreq, timeout=30) as mresp:
        print(f"Dispatch complete: subscribers={len(subs)} emails={emails_sent} webhooks={webhooks_sent} -> {mresp.read().decode('utf-8')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
