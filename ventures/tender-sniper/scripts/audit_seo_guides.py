#!/usr/bin/env python3
"""Deterministic SEO & my-voice quality gate for authored Agency Guides (>= 1,200 words)."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

DIST_ROOT = Path("ventures/tender-sniper/web/dist")
MIN_WORDS = 1200

OPSEC_RE = re.compile(
    r"\b(tender sniper|astro|github pages|sqlite|wrangler|cloudflare|scraper|ocds|unifiedtenderv1|mcp)\b",
    re.IGNORECASE,
)
BANNED_RE = re.compile(
    r"\b(teams?|ensures?|ensuring|streamline[sd]?|typically|frequently|often|generally|might|could|catch(?:es|ing)?|caught|expos(?:e|es|ed|ing|exposure)|unlocks?|key|comprehensive|third-party|real-time|immediately|leverage[sd]?|seamless(?:ly)?|robust|cutting-edge)\b",
    re.IGNORECASE,
)


def audit_guide(html_path: Path) -> list[str]:
    errors: list[str] = []
    html = html_path.read_text(encoding="utf-8")
    m = re.search(r"<article\b.*?</article>", html, re.S)
    if not m:
        return ["missing <article> block"]
    art_html = m.group(0)
    plain = re.sub(r"<[^>]+>", " ", art_html)
    plain = re.sub(r"\s+", " ", plain).strip()
    words = [w for w in plain.split() if any(c.isalpha() for c in w)]
    if len(words) < MIN_WORDS:
        errors.append(f"word count {len(words)} < {MIN_WORDS}")
    if "—" in plain:
        errors.append("contains em dash")
    if "!" in plain:
        errors.append("contains exclamation mark")
    opsec = sorted(set(x.group(0).lower() for x in OPSEC_RE.finditer(plain)))
    if opsec:
        errors.append(f"OpSec leak: {opsec}")
    banned = sorted(set(x.group(0).lower() for x in BANNED_RE.finditer(plain)))
    if banned:
        errors.append(f"banned words: {banned}")

    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    types = []
    for b in blocks:
        parsed = json.loads(b)
        for it in (parsed if isinstance(parsed, list) else [parsed]):
            types.append(it.get("@type"))
    for req in ("Article", "FAQPage", "BreadcrumbList"):
        if req not in types:
            errors.append(f"missing JSON-LD @type={req}")
    return errors


def main() -> int:
    if not DIST_ROOT.exists():
        print(f"Missing built dist dir: {DIST_ROOT}", file=sys.stderr)
        return 1

    targets = sorted(
        list((DIST_ROOT / "guides").glob("*/index.html"))
        + list((DIST_ROOT / "tenders").glob("*/*/index.html"))
        + list((DIST_ROOT / "buyers").glob("*/index.html"))
    )

    failed = 0
    for p in targets:
        slug = str(p.parent.relative_to(DIST_ROOT))
        html = p.read_text(encoding="utf-8")
        m = re.search(r"<article\b.*?</article>", html, re.S)
        plain = re.sub(r"<[^>]+>", " ", m.group(0) if m else html)
        wc = len([w for w in plain.split() if any(c.isalpha() for c in w)])
        errs = audit_guide(p)
        status = "PASS" if not errs else "FAIL"
        print(f"[{status}] {slug:48s} ({wc} words) {'; '.join(errs)}")
        if errs:
            failed += 1

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
