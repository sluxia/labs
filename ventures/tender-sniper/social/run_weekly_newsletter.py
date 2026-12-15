#!/usr/bin/env python3
"""Open IT Tenders — Weekly LinkedIn Newsletter Producer (Monday 07:45 UTC).

Selects the Top 10 highest-signal English IT tenders closing in 14-45 days across
UK, Ireland, Australia, Canada, and English-language EU, renders a my-voice-audited
LinkedIn Newsletter Markdown edition, and posts it to SLACK_CH_SOCIAL (#social-ready).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from social.run_roundup import _is_english_tender
from social.run_social import DEFAULT_API_BASE, _api_request, _post_slack
from social.script_and_captions import _clean_spoken_summary, _clean_spoken_title

DEFAULT_OUT_DIR = REPO_ROOT / "output" / "weekly_newsletter"

MARKET_NAMES = {
    "UK": "United Kingdom",
    "IE": "Ireland",
    "AU": "Australia",
    "CA": "Canada",
    "EU": "EU (English)",
}

OPSEC_RE = re.compile(
    r"\b(astro|github pages|sqlite|wrangler|cloudflare|scraper|ocds|unifiedtenderv1|tender sniper|mcp|webhook)\b",
    re.IGNORECASE,
)


def _days_left(deadline_at: str | None, now: datetime) -> int | None:
    if not deadline_at:
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", str(deadline_at).strip())
    if not m:
        return None
    try:
        dt = datetime.strptime(m.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return (dt - now.replace(hour=0, minute=0, second=0, microsecond=0)).days
    except Exception:
        return None


def _budget_display(tender: dict[str, Any]) -> str:
    payload = tender.get("payload") or {}
    b = payload.get("budget") or {}
    amt = b.get("amount")
    cur = (b.get("currency") or "").upper()
    if amt and float(amt) > 0 and cur:
        val = float(amt)
        if val >= 1_000_000:
            return f"{cur} {val / 1_000_000:.1f}M"
        if val >= 1_000:
            return f"{cur} {round(val / 1_000)}k"
        return f"{cur} {int(val)}"
    eur = float(tender.get("budget_eur") or b.get("amount_eur") or 0)
    if eur > 0:
        if eur >= 1_000_000:
            return f"EUR {eur / 1_000_000:.1f}M"
        if eur >= 1_000:
            return f"EUR {round(eur / 1_000)}k"
        return f"EUR {int(eur)}"
    return "Budget not disclosed"


def _budget_eur(tender: dict[str, Any]) -> float:
    payload = tender.get("payload") or {}
    b = payload.get("budget") or {}
    return float(tender.get("budget_eur") or b.get("amount_eur") or 0)


def _market_code(tender: dict[str, Any]) -> str:
    cc = str(tender.get("country_code") or "").upper()
    if cc == "IE":
        return "IE"
    return str(tender.get("region") or "UK").upper()


def select_newsletter_tenders(
    pool: list[dict[str, Any]],
    *,
    count: int = 10,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    english = [t for t in pool if _is_english_tender(t) and t.get("slug") and t.get("title")]

    def _window_filter(min_d: int, max_d: int) -> list[dict[str, Any]]:
        out = []
        for t in english:
            dl = _days_left(t.get("deadline_at") or (t.get("payload") or {}).get("deadline_at"), now)
            if dl is not None and min_d <= dl <= max_d:
                out.append(t)
        return out

    candidates = _window_filter(14, 45)
    if len(candidates) < count:
        seen = {t["slug"] for t in candidates}
        for t in _window_filter(7, 90):
            if t["slug"] not in seen:
                candidates.append(t)
                seen.add(t["slug"])
    if len(candidates) < count:
        seen = {t["slug"] for t in candidates}
        for t in english:
            if t["slug"] not in seen:
                candidates.append(t)
                seen.add(t["slug"])

    # Sort by disclosed budget descending, then score descending
    candidates.sort(key=lambda t: (_budget_eur(t) > 0, _budget_eur(t), float(t.get("score") or 0)), reverse=True)

    # Cap at 4 per market so all English markets get visibility
    chosen: list[dict[str, Any]] = []
    per_market: dict[str, int] = {}
    for t in candidates:
        mk = _market_code(t)
        if per_market.get(mk, 0) >= 4:
            continue
        chosen.append(t)
        per_market[mk] = per_market.get(mk, 0) + 1
        if len(chosen) >= count:
            break
    if len(chosen) < count:
        seen = {t["slug"] for t in chosen}
        for t in candidates:
            if t["slug"] not in seen:
                chosen.append(t)
                seen.add(t["slug"])
            if len(chosen) >= count:
                break
    return chosen


def format_newsletter_markdown(
    tenders: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    site_base: str = DEFAULT_API_BASE,
) -> dict[str, str]:
    now = now or datetime.now(timezone.utc)
    date_label = now.strftime("%d %B %Y").lstrip("0")
    total_eur = sum(_budget_eur(t) for t in tenders)
    priced_count = sum(1 for t in tenders if _budget_eur(t) > 0)
    pot_str = (
        f"EUR {total_eur / 1_000_000:.1f}M"
        if total_eur >= 1_000_000
        else (f"EUR {round(total_eur / 1_000)}k" if total_eur >= 1_000 else "")
    )

    headline = (
        f"This Week in Public IT Tenders ({date_label}): {pot_str} in Disclosed Software, Cloud, and AI Contracts"
        if pot_str
        else f"This Week in Public IT Tenders ({date_label}): {len(tenders)} Active Software, Cloud, and AI Contracts"
    )

    lines: list[str] = [
        f"# {headline}",
        "",
        (
            f"Public buyers across the United Kingdom, Ireland, Australia, Canada, and English-language European institutions opened {len(tenders)} notable technology contracts closing in the coming weeks. "
            + (
                f"Disclosed budgets across {priced_count} of these notices total {pot_str}, with submission windows open for agency bids."
                if pot_str
                else "Each notice below has an active submission window open for agency bids."
            )
        ),
        "",
        "Each contract links directly to its summary page on openittenders.com, where subscribers read the full structured bid brief, deliverables, evaluation weightings, mandatory certifications, buyer reference codes, and official submission portal details.",
        "",
    ]

    for idx, t in enumerate(tenders, start=1):
        payload = t.get("payload") or {}
        buyer = str(t.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Authority").strip()
        raw_title = str(t.get("title") or payload.get("title") or "Public IT Tender").strip()
        clean_title = _clean_spoken_title(raw_title, buyer)
        mk = _market_code(t)
        market_label = MARKET_NAMES.get(mk, mk)
        budget = _budget_display(t)
        deadline = str(t.get("deadline_at") or payload.get("deadline_at") or "See official notice")[:10]
        analysis = t.get("analysis") or {}
        raw_summary = str(analysis.get("executive_summary") or payload.get("summary") or "").strip()
        raw_summary = re.sub(r"^NOTICE OF PROPOSED PROCUREMENT\s*", "", raw_summary, flags=re.IGNORECASE)
        summary = _clean_spoken_summary(raw_summary, "", max_chars=210)
        if not summary:
            summary = f"{buyer} opened this {market_label} public-sector IT tender with a {deadline} submission deadline."
        url = f"{site_base.rstrip('/')}/tender/{t['slug']}/?utm_source=devto&utm_medium=syndication"

        lines.append(f"## {idx}. {clean_title}")
        lines.append("")
        lines.append(f"**Buyer:** {buyer} ({market_label}) | **Budget:** {budget} | **Deadline:** {deadline}")
        lines.append("")
        if summary:
            lines.append(summary)
            lines.append("")
        lines.append(f"[Open full bid brief and official notice link →]({url})")
        lines.append("")

    checker_url = f"{site_base.rstrip('/')}/tools/readiness-check/?utm_source=devto&utm_medium=syndication"
    trial_url = f"{site_base.rstrip('/')}/#access"
    lines.extend(
        [
            "---",
            "",
            "## Check how many live public IT tenders fit your agency",
            "",
            f"Run the free diagnostic across all five English markets: [Open the Public IT Tender Readiness Checker →]({checker_url})",
            "",
            f"Want matched alerts and structured bid briefs inside your private workspace? [Start a 3-day free trial ($0 for 3 days, cancel anytime) →]({trial_url})",
        ]
    )

    body = "\n".join(lines).replace("—", "-").replace("!", ".")
    if OPSEC_RE.search(body):
        body = OPSEC_RE.sub("platform", body)

    stamp = now.strftime("%Y-%m-%d")
    digest_url = f"{site_base.rstrip('/')}/digest/{stamp}/"
    top_lines = []
    for idx, t in enumerate(tenders[:5], start=1):
        payload = t.get("payload") or {}
        buyer = str(t.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Authority").strip()
        raw_title = str(t.get("title") or payload.get("title") or "Public IT Tender").strip()
        clean_title = _clean_spoken_title(raw_title, buyer)
        budget = _budget_display(t)
        top_lines.append(f"{idx}. {clean_title} ({buyer} | {budget})")
    linkedin_post = (
        f"{headline}\n\n"
        + "\n".join(top_lines)
        + f"\n\nFull Top {len(tenders)} breakdown and direct links: {digest_url}\n"
        + f"Check your agency alignment in 15 seconds: {site_base.rstrip('/')}/tools/readiness-check/\n"
        + "#GovTech #ITTenders #PublicSectorIT"
    )
    if len(linkedin_post) > 1250:
        linkedin_post = linkedin_post[:1240].rsplit(" ", 1)[0]

    structured_items = []
    for idx, t in enumerate(tenders, start=1):
        payload = t.get("payload") or {}
        buyer = str(t.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Authority").strip()
        raw_title = str(t.get("title") or payload.get("title") or "Public IT Tender").strip()
        clean_title = _clean_spoken_title(raw_title, buyer)
        mk = _market_code(t)
        market_label = MARKET_NAMES.get(mk, mk)
        budget = _budget_display(t)
        deadline = str(t.get("deadline_at") or payload.get("deadline_at") or "See official notice")[:10]
        analysis = t.get("analysis") or {}
        raw_summary = str(analysis.get("executive_summary") or payload.get("summary") or "").strip()
        raw_summary = re.sub(r"^NOTICE OF PROPOSED PROCUREMENT\s*", "", raw_summary, flags=re.IGNORECASE)
        summary = _clean_spoken_summary(raw_summary, "", max_chars=240)
        if not summary:
            summary = f"{buyer} opened this {market_label} public-sector IT tender with a {deadline} submission deadline."
        if OPSEC_RE.search(summary):
            summary = OPSEC_RE.sub("platform", summary)
        structured_items.append(
            {
                "rank": idx,
                "slug": t["slug"],
                "title": clean_title,
                "buyer": buyer,
                "market": market_label,
                "budget": budget,
                "deadline": deadline,
                "summary": summary.replace("—", "-").replace("!", "."),
            }
        )

    return {
        "slug": stamp,
        "date": stamp,
        "date_label": date_label,
        "headline": headline,
        "pot_str": pot_str,
        "priced_count": priced_count,
        "intro": (
            f"Public buyers across the United Kingdom, Ireland, Australia, Canada, and English-language European institutions opened {len(tenders)} notable technology contracts closing in the coming weeks. "
            + (
                f"Disclosed budgets across {priced_count} of these notices total {pot_str}, with submission windows open for agency bids."
                if pot_str
                else "Each notice below has an active submission window open for agency bids."
            )
        ),
        "items": structured_items,
        "markdown": body,
        "linkedin_post": linkedin_post,
    }


def publish_to_devto(edition: dict[str, Any], *, api_base: str = DEFAULT_API_BASE) -> dict[str, Any]:
    """Publish the weekly digest to Dev.to with canonical_url pointing back to openittenders.com."""
    api_key = os.environ.get("DEVTO_API_KEY", "").strip()
    if not api_key:
        return {"ok": False, "skipped": True, "reason": "DEVTO_API_KEY not set"}

    import urllib.error
    import urllib.request

    canonical = f"{api_base.rstrip('/')}/digest/{edition['slug']}/"
    # Strip leading H1 since Dev.to renders article.title as the H1
    body_md = re.sub(r"^#\s+[^\n]+\n+", "", str(edition.get("markdown") or ""), count=1).strip()
    payload = {
        "article": {
            "title": str(edition["headline"])[:120],
            "published": True,
            "body_markdown": body_md,
            "canonical_url": canonical,
            "tags": ["govtech", "consulting", "cloud", "ai"],
            "description": str(edition.get("intro") or "")[:155],
        }
    }
    req = urllib.request.Request(
        "https://dev.to/api/articles",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/vnd.forem.api-v1+json",
            "User-Agent": "OpenITTenders-Syndicator/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {"ok": True, "id": data.get("id"), "url": data.get("url"), "canonical_url": canonical}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        return {"ok": False, "status": exc.code, "error": err_body[:300]}


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate weekly digest article & LinkedIn/Substack edition from active IT tenders")
    parser.add_argument("--local-json", help="Optional local active.json for offline testing")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--web-digests-dir", default=str(REPO_ROOT / "web" / "src" / "data" / "digests"))
    parser.add_argument("--write-web-digest", action="store_true", help="Write structured JSON into web/src/data/digests/ for Astro /digest/ blog")
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    api_base = os.environ.get("OIT_API_BASE", DEFAULT_API_BASE).rstrip("/")
    secret = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()

    if args.local_json:
        raw_items = json.loads(Path(args.local_json).read_text(encoding="utf-8"))
        pool = [
            {
                "slug": it.get("slug"),
                "region": it.get("region"),
                "country_code": it.get("country_code"),
                "title": it.get("title"),
                "buyer_name": (it.get("buyer") or {}).get("name"),
                "deadline_at": it.get("deadline_at"),
                "budget_eur": (it.get("budget") or {}).get("amount_eur"),
                "score": (it.get("scoring") or {}).get("score") or it.get("score") or 0,
                "payload": it,
            }
            for it in raw_items
        ]
    else:
        if not secret:
            raise RuntimeError("INTERNAL_DIGEST_SECRET is required when not using --local-json")
        res = _api_request("GET", f"{api_base}/api/internal/social/pool?limit=250", secret)
        pool = res.get("tenders") or []

    chosen = select_newsletter_tenders(pool, count=args.count)
    if not chosen:
        print(json.dumps({"ok": True, "skipped": True, "reason": "No eligible tenders found"}))
        return 0

    edition = format_newsletter_markdown(chosen, site_base=api_base)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    md_path = out_dir / f"linkedin-newsletter-{stamp}.md"
    md_path.write_text(edition["markdown"], encoding="utf-8")

    web_json_path = None
    if args.write_web_digest:
        web_dir = Path(args.web_digests_dir)
        web_dir.mkdir(parents=True, exist_ok=True)
        web_json_path = web_dir / f"{stamp}.json"
        web_json_path.write_text(json.dumps(edition, indent=2), encoding="utf-8")

    devto_res = None
    if not args.dry_run:
        devto_res = publish_to_devto(edition, api_base=api_base)
        devto_line = f"Dev.to Syndicated: {devto_res.get('url')}\n" if (devto_res and devto_res.get("ok")) else ""
        slack_preview = (
            f"*Weekly Digest Published ({stamp})*\n"
            f"Canonical URL: {api_base}/digest/{stamp}/\n"
            f"{devto_line}\n"
            f"*LinkedIn Feed Post (ready for Buffer/Make):*\n{edition['linkedin_post']}\n\n"
            f"*Full Digest Markdown:*\n" + edition["markdown"][:2200]
        )
        _post_slack("SLACK_CH_SOCIAL", slack_preview, username="agent-social-media")

    print(
        json.dumps(
            {
                "ok": True,
                "count": len(chosen),
                "headline": edition["headline"],
                "markdown_path": str(md_path),
                "web_json_path": str(web_json_path) if web_json_path else None,
                "devto": devto_res,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
