"""Deterministic tender storage, opportunity scoring, and Go/No-Go brief/digest renderer."""

from __future__ import annotations

import datetime
import html
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from sniper.connectors import TenderNotice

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
        CREATE TABLE IF NOT EXISTS tenders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uid TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL,
            external_id TEXT NOT NULL,
            title TEXT NOT NULL,
            buyer_name TEXT NOT NULL,
            country TEXT NOT NULL,
            published_date TEXT NOT NULL,
            deadline_date TEXT,
            estimated_value REAL,
            currency TEXT,
            cpv_codes_json TEXT NOT NULL,
            summary TEXT NOT NULL,
            source_url TEXT NOT NULL,
            raw_language TEXT NOT NULL,
            fit_score INTEGER NOT NULL,
            score_reasons_json TEXT NOT NULL,
            ingested_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def score_tender(notice: TenderNotice, today: datetime.date | None = None) -> tuple[int, list[str]]:
    """Deterministically score a tender 0-100 for SME software/AI agency fit."""
    today = today or datetime.date.today()
    score = 30
    reasons: list[str] = []

    if not notice.source_url:
        return 0, ["Blocked: missing verified source URL"]

    # Deadline window check (ideal: 7 to 60 days out)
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

    # Disclosed budget bonus (sweet spot for small-to-mid agencies: 25k - 2M)
    if notice.estimated_value is not None:
        if 25_000 <= notice.estimated_value <= 2_000_000:
            score += 20
            reasons.append(f"SME-sweet-spot budget ({notice.currency or ''} {notice.estimated_value:,.0f})")
        elif notice.estimated_value > 2_000_000:
            score += 10
            reasons.append(f"Large contract ({notice.currency or ''} {notice.estimated_value:,.0f})")
        else:
            score += 5
            reasons.append(f"Micro budget ({notice.currency or ''} {notice.estimated_value:,.0f})")

    # Keyword & CPV relevance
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
    """Idempotently store scored tenders in SQLite."""
    conn = init_store(db_path)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    inserted = 0
    skipped_expired = 0
    try:
        for n in notices:
            fit_score, reasons = score_tender(n, today=today)
            if fit_score == 0:
                skipped_expired += 1
                continue
            uid = f"{n.source}:{n.external_id}"
            conn.execute(
                """
                INSERT INTO tenders (
                    uid, source, external_id, title, buyer_name, country,
                    published_date, deadline_date, estimated_value, currency,
                    cpv_codes_json, summary, source_url, raw_language,
                    fit_score, score_reasons_json, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uid) DO UPDATE SET
                    title=excluded.title,
                    deadline_date=excluded.deadline_date,
                    estimated_value=excluded.estimated_value,
                    currency=excluded.currency,
                    summary=excluded.summary,
                    fit_score=excluded.fit_score,
                    score_reasons_json=excluded.score_reasons_json,
                    ingested_at=excluded.ingested_at
                """,
                (
                    uid,
                    n.source,
                    n.external_id,
                    n.title,
                    n.buyer_name,
                    n.country,
                    n.published_date,
                    n.deadline_date,
                    n.estimated_value,
                    n.currency,
                    json.dumps(n.cpv_codes),
                    n.summary,
                    n.source_url,
                    n.raw_language,
                    fit_score,
                    json.dumps(reasons),
                    now,
                ),
            )
            inserted += 1
        conn.commit()
    finally:
        conn.close()
    return {"stored": inserted, "skipped_expired": skipped_expired}


def fetch_top_tenders(db_path: Path, limit: int = 15, min_score: int = 40) -> list[dict[str, Any]]:
    conn = init_store(db_path)
    try:
        rows = conn.execute(
            """
            SELECT * FROM tenders
            WHERE fit_score >= ?
            ORDER BY fit_score DESC, published_date DESC
            LIMIT ?
            """,
            (min_score, limit),
        ).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["cpv_codes"] = json.loads(d.pop("cpv_codes_json"))
            d["score_reasons"] = json.loads(d.pop("score_reasons_json"))
            results.append(d)
        return results
    finally:
        conn.close()


def _format_budget(val: float | None, cur: str | None) -> str:
    if val is None:
        return "Undisclosed"
    return f"{cur or ''} {val:,.0f}".strip()


def render_markdown_digest(tenders: list[dict[str, Any]], generated_date: str | None = None) -> str:
    """Render a clean public Markdown weekly digest + Go/No-Go briefs."""
    gen = generated_date or datetime.date.today().isoformat()
    lines = [
        f"# Tender Sniper — Open EU & UK IT/Software Public Tenders ({gen})",
        "",
        "Curated automatically from official government procurement APIs (**EU TED v3** & **UK Contracts Finder OCDS**).",
        "Every opportunity includes a deterministic agency-fit score and direct official submission link.",
        "",
        f"**Opportunities in this digest:** {len(tenders)}",
        "",
        "| Score | Source | Country | Buyer | Title | Budget | Deadline |",
        "| :---: | :---: | :---: | :--- | :--- | :---: | :---: |",
    ]
    for t in tenders:
        budget = _format_budget(t.get("estimated_value"), t.get("currency"))
        deadline = t.get("deadline_date") or "See notice"
        short_title = t["title"].replace("|", "-").replace("\n", " ")[:75]
        short_buyer = t["buyer_name"].replace("|", "-").replace("\n", " ")[:40]
        lines.append(
            f"| **{t['fit_score']}** | `{t['source']}` | {t['country']} | {short_buyer} | "
            f"[{short_title}]({t['source_url']}) | {budget} | {deadline} |"
        )

    lines.extend(["", "---", "", "## 1-Page Go/No-Go Briefs (Top 5)", ""])
    for idx, t in enumerate(tenders[:5], 1):
        budget = _format_budget(t.get("estimated_value"), t.get("currency"))
        deadline = t.get("deadline_date") or "Check official portal"
        cpvs = ", ".join(t.get("cpv_codes") or []) or "N/A"
        reasons = "; ".join(t.get("score_reasons") or [])
        verdict = "STRONG GO" if t["fit_score"] >= 75 else "REVIEW"
        lines.extend(
            [
                f"### {idx}. {t['title']}",
                f"- **Verdict:** `{verdict}` (Fit Score: **{t['fit_score']}/100**)",
                f"- **Buyer & Country:** {t['buyer_name']} ({t['country']}) · Source: `{t['source']}`",
                f"- **Estimated Budget:** {budget} · **Deadline:** {deadline}",
                f"- **CPV / NAICS Codes:** `{cpvs}`",
                f"- **Why It Scored Well:** {reasons}",
                f"- **Summary:** {t['summary']}",
                f"- **Official Source Link:** {t['source_url']}",
                "",
            ]
        )
    return "\n".join(lines)


def render_html_digest(tenders: list[dict[str, Any]], generated_date: str | None = None) -> str:
    """Render a standalone, self-contained HTML public landing & digest page."""
    gen = generated_date or datetime.date.today().isoformat()
    cards_html: list[str] = []
    for t in tenders:
        budget = _format_budget(t.get("estimated_value"), t.get("currency"))
        deadline = t.get("deadline_date") or "See notice"
        badge_cls = "badge-go" if t["fit_score"] >= 75 else "badge-review"
        reasons_html = "".join(
            f'<span class="tag">{html.escape(r)}</span>' for r in (t.get("score_reasons") or [])[:4]
        )
        cards_html.append(
            f"""
            <article class="card">
              <div class="card-top">
                <span class="badge {badge_cls}">Fit {t['fit_score']}/100</span>
                <span class="meta">{html.escape(t['source'])} · {html.escape(t['country'])} · Due {html.escape(deadline)}</span>
                <span class="budget">{html.escape(budget)}</span>
              </div>
              <h3><a href="{html.escape(t['source_url'])}" target="_blank" rel="noopener">{html.escape(t['title'])}</a></h3>
              <p class="buyer">Buyer: <strong>{html.escape(t['buyer_name'])}</strong></p>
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
  <title>Tender Sniper — Live EU & UK IT/AI Public Tenders ({html.escape(gen)})</title>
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
      <p class="sub">Updated {html.escape(gen)} from official EU TED v3 &amp; UK Contracts Finder APIs. Stop reading 90-page procurement PDFs—get 1-page Go/No-Go briefs daily.</p>
      <a class="cta" href="#subscribe">Get Custom Daily Alerts — $79/mo (Free Weekly Digest)</a>
    </header>
    <main>
      {''.join(cards_html)}
    </main>
  </div>
</body>
</html>
"""
