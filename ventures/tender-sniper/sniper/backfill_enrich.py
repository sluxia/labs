#!/usr/bin/env python3
"""Gradual free-tier-safe enrichment backfill runner.

Fetches up to `--limit` un-enriched tenders from Cloudflare D1 via
`GET /api/internal/unenriched-tenders`, runs env-driven Gemini -> Groq deep
analysis (zero hardcoded models), and syncs `analysis_json` back to D1
(automatically pruning any non-IT deliverables).

Exits cleanly in ~2 seconds with 0 LLM calls once all active tenders are enriched.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request

from sniper.deep_enricher import AllProvidersExhaustedError, analyze_tender

API_BASE = os.environ.get("OIT_API_BASE", "https://openittenders.com").rstrip("/")
INTERNAL_SECRET = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _api_request(method: str, path: str, payload: dict | None = None, timeout: int = 45) -> dict:
    if not INTERNAL_SECRET:
        raise RuntimeError("INTERNAL_DIGEST_SECRET is not set.")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=data,
        headers={
            "Authorization": f"Bearer {INTERNAL_SECRET}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Cache-Control": "no-cache",
            "User-Agent": BROWSER_USER_AGENT,
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gradually backfill deep AI briefs for un-enriched live tenders in D1.")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--pace", type=float, default=2.0)
    args = parser.parse_args(argv)

    batch = _api_request("GET", f"/api/internal/unenriched-tenders?limit={args.limit}")
    tenders = batch.get("tenders") or []
    remaining_before = int(batch.get("remaining_before") or 0)

    if not tenders:
        print(json.dumps({"ok": True, "remaining_before": 0, "enriched": 0, "vetoed": 0, "message": "All live tenders are enriched."}))
        return 0

    enriched_payloads = []
    vetoed_count = 0
    failures = []
    exhausted_slots: set[tuple[str, str, str]] = set()
    stopped_early = False
    stopped_early_reason = ""

    for idx, t in enumerate(tenders):
        try:
            analysis = analyze_tender(t, exhausted_slots=exhausted_slots)
            t["analysis"] = analysis
            t["analyzed_at"] = analysis["_meta"]["analyzed_at"]
            if not analysis.get("is_true_it_deliverable", True):
                vetoed_count += 1
            enriched_payloads.append(t)
        except AllProvidersExhaustedError as exc:
            stopped_early = True
            stopped_early_reason = str(exc)
            failures.append(f"{t.get('slug')}: {exc}")
            break
        except Exception as exc:
            failures.append(f"{t.get('slug')}: {exc}")
        if args.pace > 0 and idx + 1 < len(tenders):
            time.sleep(args.pace)

    sync_res = {"upserted": 0, "vetoed_removed": 0}
    if enriched_payloads:
        for i in range(0, len(enriched_payloads), 25):
            chunk = enriched_payloads[i : i + 25]
            part = _api_request("POST", "/api/internal/sync-tenders", {"tenders": chunk, "prune": False})
            if not part.get("ok"):
                raise RuntimeError(f"backfill sync-tenders failed: {part}")
            sync_res["upserted"] += int(part.get("upserted") or 0)
            sync_res["vetoed_removed"] += int(part.get("vetoed_removed") or 0)
        if sync_res["upserted"] + sync_res["vetoed_removed"] == 0:
            raise RuntimeError(
                f"Refusing silent 0-upsert backfill sync for {len(enriched_payloads)} enriched tenders."
            )

    summary = {
        "ok": True,
        "remaining_before": remaining_before,
        "attempted": idx + 1 if tenders else 0,
        "enriched_sent": len(enriched_payloads),
        "vetoed_non_it": vetoed_count,
        "exhausted_slots_count": len(exhausted_slots),
        "stopped_early": stopped_early,
        "stopped_early_reason": stopped_early_reason,
        "sync_result": sync_res,
        "estimated_remaining_after": max(0, remaining_before - len(enriched_payloads)),
        "failures": failures,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
