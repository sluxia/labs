#!/usr/bin/env python3
"""CLI entrypoint for Tender Sniper autonomous pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from sniper.briefs import MatchProfile, export_briefs
from sniper.connectors import (
    fetch_au_austender,
    fetch_ca_canadabuys,
    fetch_eu_ted,
    fetch_ie_etenders,
    fetch_ie_ted,
    fetch_uk_contracts_finder,
    fetch_uk_find_a_tender,
)
from sniper.engine import export_json_db, fetch_top_tenders, render_html_digest, render_markdown_digest, upsert_tenders

DEFAULT_DB = BASE_DIR / "data" / "tenders.sqlite3"
DEFAULT_OUT = BASE_DIR / "output"

# Phase 1 Lock: strictly UK, Ireland, Australia, Canada, and English-language EU/TED notices.
# US SAM.gov is intentionally excluded from default Phase 1 runs.
PHASE_1_CONNECTORS = (
    ("EU_TED", fetch_eu_ted),
    ("IE_TED", fetch_ie_ted),
    ("IE_ETENDERS", fetch_ie_etenders),
    ("UK_FTS", fetch_uk_find_a_tender),
    ("UK_CF", fetch_uk_contracts_finder),
    ("AU_AUSTENDER", fetch_au_austender),
    ("CA_CANADABUYS", fetch_ca_canadabuys),
)


def run_pipeline(days_back: int, limit: int, db_path: Path, out_dir: Path) -> dict:
    errors: list[str] = []
    counts_by_source: dict[str, int] = {}
    all_notices = []

    for name, fn in PHASE_1_CONNECTORS:
        try:
            batch = fn(days_back=days_back, limit=limit)
            counts_by_source[name] = len(batch)
            all_notices.extend(batch)
        except Exception as exc:  # noqa: BLE001
            counts_by_source[name] = 0
            errors.append(f"{name}: {exc}")

    stats = upsert_tenders(all_notices, db_path=db_path)
    manifest = export_json_db(db_path=db_path, data_dir=out_dir / "data", min_score=35)
    top = fetch_top_tenders(db_path=db_path, limit=15, min_score=35)
    briefs = export_briefs(db_path=db_path, out_dir=out_dir, min_score=35, limit=20)

    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "latest_digest.md"
    html_path = out_dir / "latest_digest.html"
    md_path.write_text(render_markdown_digest(top), encoding="utf-8")
    html_path.write_text(render_html_digest(top), encoding="utf-8")

    return {
        "fetched": len(all_notices),
        "counts_by_source": counts_by_source,
        "stored": stats["stored"],
        "amended": stats["amended"],
        "skipped_expired": stats["skipped_expired"],
        "json_db_manifest": str(out_dir / "data" / "v1" / "manifest.json"),
        "counts_by_region": manifest["counts_by_region"],
        "counts_by_category": manifest["counts_by_category"],
        "markdown_digest": str(md_path),
        "html_digest": str(html_path),
        "briefs_exported": len(briefs),
        "briefs_dir": str(out_dir / "briefs"),
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tender Sniper Autonomous Pipeline")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="cmd", required=True)

    run_p = sub.add_parser("run", help="Ingest live tenders, normalize to v1, export JSON DB & digests")
    run_p.add_argument("--days-back", type=int, default=60)
    run_p.add_argument("--limit", type=int, default=120)
    run_p.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)

    briefs_p = sub.add_parser("briefs", help="Export backend-only preference-matched tender briefs from SQLite store")
    briefs_p.add_argument("--min-score", type=int, default=35)
    briefs_p.add_argument("--limit", type=int, default=20)
    briefs_p.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    briefs_p.add_argument(
        "--profile",
        type=Path,
        default=None,
        help="Optional path to JSON MatchProfile file for preference evaluation",
    )

    args = parser.parse_args(argv)
    if args.cmd == "run":
        result = run_pipeline(
            days_back=args.days_back,
            limit=args.limit,
            db_path=args.db,
            out_dir=args.out_dir,
        )
        print(json.dumps(result, indent=2))
        return 0
    if args.cmd == "briefs":
        profile = None
        if args.profile is not None:
            raw_profile = json.loads(args.profile.read_text(encoding="utf-8"))
            profile = MatchProfile.from_dict(raw_profile)
        briefs = export_briefs(
            db_path=args.db,
            out_dir=args.out_dir,
            min_score=args.min_score,
            limit=args.limit,
            profile=profile,
        )
        print(
            json.dumps(
                {
                    "briefs_exported": len(briefs),
                    "briefs_dir": str(args.out_dir / "briefs"),
                    "profile_configured": bool(profile and profile.is_configured()),
                    "uids": [b["uid"] for b in briefs],
                },
                indent=2,
            )
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
