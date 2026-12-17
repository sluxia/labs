"""Deterministic normalized tender storage, scoring, JSON DB export, and digest renderer."""

from __future__ import annotations

import datetime
import html
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from sniper.connectors import TenderNotice
from sniper.dedup import _deadlines_compatible, _norm_buyer, _norm_country, _norm_title
from sniper.llm_refiner import is_non_english_notice
from sniper.normalize import FX_TO_EUR, SCHEMA_VERSION, normalize_notice

HIGH_VALUE_KEYWORDS = (
    "ai",
    "artificial intelligence",
    "machine learning",
    "automation",
    "cloud",
    "saas",
    "platform",
    "portal",
    "api",
    "data",
    "analytics",
    "cybersecurity",
    "cyber",
    "software",
    "digital transformation",
    "crm",
    "erp",
)
HIGH_VALUE_PATTERNS = [(kw, re.compile(rf"\b{re.escape(kw)}\b", re.IGNORECASE)) for kw in HIGH_VALUE_KEYWORDS]


def init_store(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tenders_v1 (
            uid TEXT PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL,
            external_id TEXT NOT NULL,
            region TEXT NOT NULL,
            country_code TEXT NOT NULL,
            status TEXT NOT NULL,
            published_at TEXT NOT NULL,
            deadline_at TEXT,
            budget_eur REAL,
            fit_score INTEGER NOT NULL,
            verdict TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            record_json TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tenders_v1_region ON tenders_v1(region, fit_score DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tenders_v1_status ON tenders_v1(status, fit_score DESC)")
    conn.commit()
    return conn


def score_tender(notice: TenderNotice, today: datetime.date | None = None) -> tuple[int, list[str]]:
    """Deterministically score a tender 0-100 for SME software/AI agency fit."""
    today = today or datetime.date.today()
    score = 30
    reasons: list[str] = []

    if not notice.source_url:
        return 0, ["Blocked: missing verified source URL"]

    if notice.deadline_date:
        try:
            dl = datetime.date.fromisoformat(notice.deadline_date)
            days_left = (dl - today).days
            if days_left < 0:
                return 0, ["Expired deadline"]
            if 7 <= days_left <= 60:
                score += 25
                reasons.append(f"Actionable window ({days_left} days left)")
            elif 1 <= days_left < 7:
                score += 10
                reasons.append(f"Urgent deadline ({days_left} days left)")
            else:
                score += 15
                reasons.append(f"Long horizon ({days_left} days left)")
        except ValueError:
            pass
    else:
        reasons.append("Deadline not structured in API")

    if notice.estimated_value is not None and notice.estimated_value > 1.0:
        cur = (notice.currency or "EUR").upper()
        eur_val = notice.estimated_value * FX_TO_EUR.get(cur, 1.0)
        if 25_000 <= eur_val <= 2_000_000:
            score += 20
            reasons.append(f"SME-sweet-spot budget ({cur} {notice.estimated_value:,.0f})")
        elif eur_val > 2_000_000:
            score += 10
            reasons.append(f"Large contract ({cur} {notice.estimated_value:,.0f})")
        else:
            score += 5
            reasons.append(f"Micro budget ({cur} {notice.estimated_value:,.0f})")

    haystack = f"{notice.title} {notice.summary}"
    matched = [kw for kw, pat in HIGH_VALUE_PATTERNS if pat.search(haystack)]
    if matched:
        score += min(20, 5 * len(matched))
        reasons.append("Keywords: " + ", ".join(matched[:4]))

    if notice.raw_language in ("eng", "en"):
        score += 5
        reasons.append("English notice")

    return min(score, 100), reasons


def upsert_tenders(notices: list[TenderNotice], db_path: Path, today: datetime.date | None = None) -> dict[str, int]:
    """Normalize and idempotently store tenders in SQLite, preserving first_seen_at and tracking amendments."""
    conn = init_store(db_path)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    inserted = 0
    updated_content = 0
    skipped_expired = 0
    try:
        for n in notices:
            fit_score, reasons = score_tender(n, today=today)
            if fit_score == 0:
                skipped_expired += 1
                continue
            record = normalize_notice(n, fit_score=fit_score, score_reasons=reasons, today=today, now_iso=now_iso)
            existing = conn.execute(
                "SELECT first_seen_at, content_hash FROM tenders_v1 WHERE uid = ?",
                (record["uid"],),
            ).fetchone()
            if existing:
                record["first_seen_at"] = existing["first_seen_at"]
                if existing["content_hash"] != record["content_hash"]:
                    updated_content += 1

            conn.execute(
                """
                INSERT INTO tenders_v1 (
                    uid, slug, source, external_id, region, country_code, status,
                    published_at, deadline_at, budget_eur, fit_score, verdict,
                    content_hash, first_seen_at, last_seen_at, record_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uid) DO UPDATE SET
                    status=excluded.status,
                    deadline_at=excluded.deadline_at,
                    budget_eur=excluded.budget_eur,
                    fit_score=excluded.fit_score,
                    verdict=excluded.verdict,
                    content_hash=excluded.content_hash,
                    last_seen_at=excluded.last_seen_at,
                    record_json=excluded.record_json
                """,
                (
                    record["uid"],
                    record["slug"],
                    record["source"],
                    record["external_id"],
                    record["region"],
                    record["country_code"],
                    record["status"],
                    record["published_at"],
                    record["deadline_at"],
                    record["budget"]["amount_eur"],
                    record["fit_score"],
                    record["verdict"],
                    record["content_hash"],
                    record["first_seen_at"],
                    record["last_seen_at"],
                    json.dumps(record, ensure_ascii=False),
                ),
            )
            inserted += 1
        conn.commit()
    finally:
        conn.close()
    return {"stored": inserted, "amended": updated_content, "skipped_expired": skipped_expired}


def _record_authority(rec: dict[str, Any]) -> tuple[int, int, str, int]:
    slug = str(rec.get("slug") or "").lower()
    if slug.startswith("uk-fts-"):
        auth = 100
    elif slug.startswith(("eu-ted-", "ca-canadabuys-", "au-austender-")) and not slug.startswith("eu-ted-utilities-"):
        auth = 96
    elif slug.startswith("ie-ted-") and not slug.startswith("ie-ted-pin-"):
        auth = 94
    elif slug.startswith(("uk-cf-", "ie-etenders-", "ca-open-canada-")):
        auth = 90
    elif slug.startswith("eu-ted-utilities-"):
        auth = 86
    else:
        auth = 80
    has_budget = 1 if float((rec.get("budget") or {}).get("amount_eur") or 0) > 0 else 0
    pub = str(rec.get("published_at") or rec.get("first_seen_at") or "")
    slen = len(str(rec.get("summary") or ""))
    return (has_budget, auth, pub, slen)


def deduplicate_exported_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate normalized records across multi-day SQLite cache exports."""
    winners: list[dict[str, Any]] = []
    by_bt: dict[str, int] = {}
    by_lt: dict[str, int] = {}

    for rec in records:
        if is_non_english_notice(str(rec.get("title") or ""), str(rec.get("summary") or ""))[0]:
            continue
        cc = _norm_country(str(rec.get("country_code") or rec.get("region") or "XX"))
        raw_buyer = str((rec.get("buyer") or {}).get("name") or "")
        buyer = "" if raw_buyer.strip().lower().endswith(("public buyer", "public authority")) else _norm_buyer(raw_buyer)
        norm_t = _norm_title(str(rec.get("title") or ""))
        if not norm_t:
            winners.append(rec)
            continue

        bt_key = f"{cc}|{buyer}|{norm_t[:72]}" if buyer and len(norm_t) >= 6 else ""
        lt_key = f"{cc}||{norm_t[:80]}" if len(norm_t) >= 20 else ""

        match_idx: int | None = None
        if bt_key and bt_key in by_bt:
            cand_idx = by_bt[bt_key]
            if _deadlines_compatible(winners[cand_idx].get("deadline_at"), rec.get("deadline_at")):
                match_idx = cand_idx
        if match_idx is None and lt_key and lt_key in by_lt:
            cand_idx = by_lt[lt_key]
            if _deadlines_compatible(winners[cand_idx].get("deadline_at"), rec.get("deadline_at")):
                match_idx = cand_idx

        if match_idx is not None:
            if _record_authority(rec) > _record_authority(winners[match_idx]):
                winners[match_idx] = rec
            if bt_key:
                by_bt[bt_key] = match_idx
            if lt_key:
                by_lt[lt_key] = match_idx
            continue

        new_idx = len(winners)
        winners.append(rec)
        if bt_key:
            by_bt[bt_key] = new_idx
        if lt_key:
            by_lt[lt_key] = new_idx

    return winners


def fetch_top_tenders(db_path: Path, limit: int = 100, min_score: int = 35) -> list[dict[str, Any]]:
    conn = init_store(db_path)
    try:
        rows = conn.execute(
            """
            SELECT record_json FROM tenders_v1
            WHERE status != 'expired' AND fit_score >= ?
            ORDER BY fit_score DESC, published_at DESC
            LIMIT ?
            """,
            (min_score, max(limit * 2, 5000)),
        ).fetchall()
        raw_records = [json.loads(r["record_json"]) for r in rows]
        return deduplicate_exported_records(raw_records)[:limit]
    finally:
        conn.close()


def export_json_db(db_path: Path, data_dir: Path, min_score: int = 35) -> dict[str, Any]:
    """Export partitioned static JSON DB (manifest + active + by-region + by-category) for GitHub/Astro/MCP."""
    records = fetch_top_tenders(db_path=db_path, limit=5000, min_score=min_score)
    by_region: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for rec in records:
        by_region[rec["region"].lower()].append(rec)
        for cat in rec["taxonomy"]["categories"]:
            by_category[cat].append(rec)

    v1_dir = data_dir / "v1"
    reg_dir = v1_dir / "by-region"
    cat_dir = v1_dir / "by-category"
    reg_dir.mkdir(parents=True, exist_ok=True)
    cat_dir.mkdir(parents=True, exist_ok=True)

    (v1_dir / "active.json").write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")

    region_counts: dict[str, int] = {}
    for region_key in ("eu", "uk", "au", "ca", "us", "other"):
        items = by_region.get(region_key, [])
        if items or region_key in ("eu", "uk", "au", "ca"):
            (reg_dir / f"{region_key}.json").write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
            region_counts[region_key] = len(items)

    category_counts: dict[str, int] = {}
    for cat_key, items in sorted(by_category.items()):
        (cat_dir / f"{cat_key}.json").write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
        category_counts[cat_key] = len(items)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "total_active": len(records),
        "counts_by_region": region_counts,
        "counts_by_category": category_counts,
        "fx_reference_to_eur": FX_TO_EUR,
        "files": {
            "active": "v1/active.json",
            "by_region": [f"v1/by-region/{k}.json" for k in region_counts],
            "by_category": [f"v1/by-category/{k}.json" for k in category_counts],
        },
    }
    (v1_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


def _format_budget(budget: dict[str, Any]) -> str:
    if budget.get("amount") is None:
        return "Undisclosed"
    base = f"{budget['currency']} {budget['amount']:,.0f}"
    if budget["currency"] != "EUR" and budget.get("amount_eur") is not None:
        return f"{base} (~€{budget['amount_eur']:,.0f})"
    return base


def render_markdown_digest(tenders: list[dict[str, Any]], generated_date: str | None = None) -> str:
    """Render a clean public Markdown weekly digest + Go/No-Go briefs from UnifiedTenderV1 records."""
    gen = generated_date or datetime.date.today().isoformat()
    lines = [
        f"# Tender Sniper — Open English IT/Software Public Tenders ({gen})",
        "",
        "Normalized (`v1.0`) from official government procurement APIs (**EU TED v3 English/IE**, **UK Find a Tender OCDS**, **UK Contracts Finder OCDS**, **Australia AusTender OCDS**, & **Canada CanadaBuys**).",
        "Every opportunity includes a deterministic agency-fit score, EUR-normalized budget band, and official portal link.",
        "",
        f"**Opportunities in this digest:** {len(tenders)}",
        "",
        "| Score | Region | Country | Categories | Buyer | Title | Budget | Deadline |",
        "| :---: | :---: | :---: | :--- | :--- | :--- | :---: | :---: |",
    ]
    for t in tenders:
        budget = _format_budget(t["budget"])
        deadline = t.get("deadline_at") or "See notice"
        cats = ", ".join(t["taxonomy"]["categories"][:2])
        short_title = t["title"].replace("|", "-")[:70]
        short_buyer = t["buyer"]["name"].replace("|", "-")[:34]
        lines.append(
            f"| **{t['fit_score']}** | `{t['region']}` | `{t['country_code']}` | `{cats}` | {short_buyer} | "
            f"[{short_title}]({t['portal_url']}) | {budget} | {deadline} |"
        )

    lines.extend(["", "---", "", "## 1-Page Go/No-Go Briefs (Top 5)", ""])
    for idx, t in enumerate(tenders[:5], 1):
        budget = _format_budget(t["budget"])
        deadline = t.get("deadline_at") or "Check official portal"
        cpvs = ", ".join(t["taxonomy"]["cpv_codes"] or t["taxonomy"]["naics_codes"]) or "N/A"
        cats = ", ".join(t["taxonomy"]["categories"])
        reasons = "; ".join(t.get("score_reasons") or [])
        lines.extend(
            [
                f"### {idx}. {t['title']}",
                f"- **Verdict:** `{t['verdict']}` (Fit Score: **{t['fit_score']}/100**) · **Categories:** `{cats}`",
                f"- **Buyer & Country:** {t['buyer']['name']} ({t['country_name']}, `{t['country_code']}`) · Source: `{t['source']}`",
                f"- **Budget:** {budget} (`{t['budget']['band']}`) · **Deadline:** {deadline}",
                f"- **CPV / NAICS Codes:** `{cpvs}` · **Slug:** `{t['slug']}`",
                f"- **Why It Scored Well:** {reasons}",
                f"- **Summary:** {t['summary']}",
                f"- **Official Source Link:** {t['portal_url']}",
                "",
            ]
        )
    return "\n".join(lines)


def render_html_digest(tenders: list[dict[str, Any]], generated_date: str | None = None) -> str:
    """Render a standalone, self-contained HTML preview page from UnifiedTenderV1 records."""
    gen = generated_date or datetime.date.today().isoformat()
    cards_html: list[str] = []
    for t in tenders:
        budget = _format_budget(t["budget"])
        deadline = t.get("deadline_at") or "See notice"
        badge_cls = "badge-go" if t["verdict"] == "STRONG_GO" else "badge-review"
        tags = [*(t["taxonomy"]["categories"][:3]), *(t.get("score_reasons") or [])[:2]]
        reasons_html = "".join(f'<span class="tag">{html.escape(r)}</span>' for r in tags)
        cards_html.append(
            f"""
            <article class="card">
              <div class="card-top">
                <span class="badge {badge_cls}">Fit {t['fit_score']}/100</span>
                <span class="meta">{html.escape(t['region'])} · {html.escape(t['country_name'])} ({html.escape(t['country_code'])}) · Due {html.escape(deadline)}</span>
                <span class="budget">{html.escape(budget)}</span>
              </div>
              <h3><a href="{html.escape(t['portal_url'])}" target="_blank" rel="noopener">{html.escape(t['title'])}</a></h3>
              <p class="buyer">Buyer: <strong>{html.escape(t['buyer']['name'])}</strong></p>
              <p class="summary">{html.escape(t['summary'][:340])}</p>
              <div class="tags">{reasons_html}</div>
            </article>
            """
        )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Tender Sniper — Live EU &amp; UK IT/AI Public Tenders ({html.escape(gen)})</title>
  <style>
    :root {{ --bg: #0b1020; --card: #121a2f; --text: #e6ecff; --muted: #9aa7c7; --accent: #38bdf8; --green: #22c55e; --amber: #f59e0b; }}
    body {{ margin: 0; font-family: Inter, system-ui, -apple-system, sans-serif; background: var(--bg); color: var(--text); line-height: 1.5; }}
    .wrap {{ max-width: 960px; margin: 0 auto; padding: 36px 20px 64px; }}
    header {{ border-bottom: 1px solid #1e293b; padding-bottom: 24px; margin-bottom: 28px; }}
    h1 {{ margin: 0 0 8px; font-size: 2rem; }}
    .sub {{ color: var(--muted); margin: 0 0 16px; }}
    .cta {{ display: inline-block; background: var(--accent); color: #04101d; font-weight: 700; padding: 10px 18px; border-radius: 8px; text-decoration: none; }}
    .card {{ background: var(--card); border: 1px solid #1f2a44; border-radius: 12px; padding: 20px; margin-bottom: 16px; }}
    .card-top {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 10px; font-size: 0.85rem; }}
    .badge {{ font-weight: 700; padding: 3px 9px; border-radius: 999px; }}
    .badge-go {{ background: rgba(34,197,94,0.18); color: #4ade80; }}
    .badge-review {{ background: rgba(245,158,11,0.18); color: #fbbf24; }}
    .meta {{ color: var(--muted); }}
    .budget {{ margin-left: auto; font-weight: 700; color: #e2e8f0; }}
    h3 {{ margin: 0 0 6px; font-size: 1.15rem; }}
    h3 a {{ color: #f8fafc; text-decoration: none; }}
    h3 a:hover {{ color: var(--accent); text-decoration: underline; }}
    .buyer {{ margin: 0 0 8px; color: #cbd5e1; font-size: 0.92rem; }}
    .summary {{ margin: 0 0 12px; color: var(--muted); font-size: 0.92rem; }}
    .tags {{ display: flex; flex-wrap: wrap; gap: 6px; }}
    .tag {{ font-size: 0.78rem; background: #1c2744; color: #bae6fd; padding: 3px 8px; border-radius: 6px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>Tender Sniper — Live Public IT &amp; AI Contracts</h1>
      <p class="sub">Normalized v1.0 feed updated {html.escape(gen)} from official EU TED v3 (English/IE), UK Find a Tender, UK Contracts Finder, Australia AusTender &amp; Canada CanadaBuys feeds.</p>
      <a class="cta" href="#subscribe">Get Custom Daily Alerts + MCP Access — $79/mo</a>
    </header>
    <main>
      {''.join(cards_html)}
    </main>
  </div>
</body>
</html>
"""
