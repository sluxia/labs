#!/usr/bin/env python3
"""Submit built Open IT Tenders URLs to IndexNow (Bing, ChatGPT Search, DuckDuckGo, Yandex)."""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

HOST = "openittenders.com"
INDEXNOW_KEY = "7c9e4a2b8f1d406ea5c3b719d8f204e6"
KEY_LOCATION = f"https://{HOST}/{INDEXNOW_KEY}.txt"
ENDPOINT = "https://api.indexnow.org/indexnow"


def extract_urls(dist_dir: Path, max_urls: int = 500) -> list[str]:
    urls: list[str] = []
    seen: set[str] = set()
    for name in ("sitemap-pages.xml", "sitemap-tenders.xml"):
        p = dist_dir / name
        if not p.exists():
            continue
        for loc in re.findall(r"<loc>([^<]+)</loc>", p.read_text(encoding="utf-8")):
            clean = loc.strip()
            if clean.startswith(f"https://{HOST}/") and clean not in seen:
                seen.add(clean)
                urls.append(clean)
                if len(urls) >= max_urls:
                    return urls
    return urls


def submit_indexnow(urls: list[str]) -> tuple[int, str]:
    payload = {
        "host": HOST,
        "key": INDEXNOW_KEY,
        "keyLocation": KEY_LOCATION,
        "urlList": urls,
    }
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "OpenITTenders-IndexNow/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="ignore")


def main() -> int:
    parser = argparse.ArgumentParser(description="Ping IndexNow with built sitemap URLs")
    parser.add_argument("--dist", default="ventures/tender-sniper/web/dist", help="Built Astro dist directory")
    parser.add_argument("--max-urls", type=int, default=500)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    urls = extract_urls(Path(args.dist), max_urls=args.max_urls)
    if not urls:
        print("IndexNow: no sitemap URLs found, skipping.")
        return 0
    if args.dry_run:
        print(json.dumps({"ok": True, "dry_run": True, "count": len(urls), "sample": urls[:5]}))
        return 0

    status, body = submit_indexnow(urls)
    print(json.dumps({"ok": status in (200, 202), "status": status, "submitted": len(urls), "body": body[:200]}))
    return 0 if status in (200, 202) else 1


if __name__ == "__main__":
    raise SystemExit(main())
