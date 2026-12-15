#!/usr/bin/env python3
"""Open IT Tenders @agent-social-media Roundup Producer.

Generates 9:16 vertical animated editorial roundup reels (Top 3 / Top 5) with:
- Dynamic 25+ market x category x angle topic rotation from live D1 tenders
- Option B Pexels continuous portrait video B-roll (duration >= narration + 2s, zero looping; static fallback)
- Real inline Open IT Tenders SVG logo + exact Layout.astro Light/Dark brand tokens (zero gradient hue)
- Borderless 4-word highlighted karaoke captions synced to edge-tts WordBoundary timestamps
- Full unchopped titles, natural spoken numbers/currencies/dates, and OpSec-validated 4-platform captions
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(VENTURE_ROOT))

from social.record_video import DEFAULT_VOICE, DEFAULT_VOICE_PITCH, VIDEO_HEIGHT, VIDEO_WIDTH  # noqa: E402
from social.run_social import DEFAULT_API_BASE, _api_request, _post_slack, _upload_file_to_slack  # noqa: E402
from social.script_and_captions import (  # noqa: E402
    _clean_spoken_summary,
    _clean_spoken_title,
    _format_budget,
    _format_budget_spoken,
    _iso_date_to_words,
    normalize_voiceover_for_speech,
    select_social_variant,
    validate_social_copy,
)

DEFAULT_OUT_DIR = VENTURE_ROOT / "output" / "social_roundups"
NON_ENGLISH_RE = re.compile(
    r"\b(mae|wedi|gwasanaethau|cyffredin|chwaraeon|dangosfwrdd|oplossing|overheidsopdracht|"
    r"dienstverlening|levering|beschaffung|ausschreibung|wartung|betrieb|weiterentwicklung|"
    r"kanton|dienstleistungen|softwareentwicklung|marché|fourniture|prestation)\b",
    re.IGNORECASE,
)

LOGO_SVG = (
    '<svg class="wordmark-mark" viewBox="0 0 384 288" width="22" height="16.5" aria-hidden="true">'
    '<path fill="currentColor" fill-rule="evenodd" d="M 86 0 L 384 0 L 384 46 L 340 46 L 340 288 '
    'L 294 288 L 294 46 L 172 46 L 172 202 A 86 86 0 0 1 86 288 A 86 86 0 0 1 0 202 L 0 86 '
    'A 86 86 0 0 1 86 0 Z M 86 46 A 40 40 0 0 0 46 86 L 46 202 A 40 40 0 0 0 126 202 L 126 86 '
    'A 40 40 0 0 0 86 46 Z" />'
    '<rect x="210" y="84" width="46" height="204" fill="var(--accent)" />'
    "</svg>"
)

MARKET_META: dict[str, dict[str, Any]] = {
    "UK": {
        "label": "UK",
        "spoken": "United Kingdom",
        "tag": "UK ROUNDUP",
        "pexels": ["London skyline aerial", "London city architecture", "modern software office"],
    },
    "CA": {
        "label": "Canada",
        "spoken": "Canada",
        "tag": "CANADA ROUNDUP",
        "pexels": ["Toronto skyline", "Vancouver city aerial", "modern tech office"],
    },
    "AU": {
        "label": "Australia",
        "spoken": "Australia",
        "tag": "AUSTRALIA ROUNDUP",
        "pexels": ["Sydney skyline", "Melbourne city architecture", "modern office team"],
    },
    "IE": {
        "label": "Ireland",
        "spoken": "Ireland",
        "tag": "IRELAND ROUNDUP",
        "pexels": ["Dublin city", "European modern architecture", "software developer office"],
    },
    "EU": {
        "label": "European",
        "spoken": "European",
        "tag": "EUROPE ROUNDUP",
        "pexels": ["European city skyline", "modern corporate architecture", "cloud data center"],
    },
    "ALL": {
        "label": "Global English",
        "spoken": "public sector",
        "tag": "GLOBAL ROUNDUP",
        "pexels": ["modern city skyline", "software engineering office", "server room data center"],
    },
}

CATEGORY_META: dict[str, dict[str, str]] = {
    "all": {"label": "IT & Digital", "spoken": "technology and software", "kicker": "PUBLIC-SECTOR IT & DIGITAL"},
    "software-dev": {"label": "Software & Dev", "spoken": "software engineering", "kicker": "SOFTWARE DEVELOPMENT"},
    "cloud-infra": {"label": "Cloud & Infra", "spoken": "cloud and infrastructure", "kicker": "CLOUD & INFRASTRUCTURE"},
    "ai-data": {"label": "AI & Data", "spoken": "A I and data analytics", "kicker": "AI & DATA ANALYTICS"},
    "crm-erp": {"label": "CRM & ERP", "spoken": "C R M and enterprise platform", "kicker": "CRM & ENTERPRISE PLATFORMS"},
    "cybersecurity": {"label": "Cybersecurity", "spoken": "cybersecurity", "kicker": "CYBERSECURITY & COMPLIANCE"},
    "it-consulting": {"label": "IT Advisory", "spoken": "digital transformation", "kicker": "DIGITAL TRANSFORMATION"},
}

ANGLE_META: dict[str, dict[str, str]] = {
    "closing_soon": {"headline_suffix": "Closing Soon", "spoken_suffix": "closing soon"},
    "highest_value": {"headline_suffix": "With Top Budgets", "spoken_suffix": "with the largest budgets"},
    "recently_published": {"headline_suffix": "Just Opened", "spoken_suffix": "that just opened"},
    "agency_friendly": {"headline_suffix": "Open for Agency Bids", "spoken_suffix": "open for agency bids right now"},
}


def build_roundup_themes() -> list[dict[str, str]]:
    """Build a 30+ dynamic roundup topic matrix across markets, categories, and angles."""
    themes: list[dict[str, str]] = []
    # Market x Angle combinations (24)
    for market in ("UK", "CA", "AU", "IE", "EU", "ALL"):
        for angle in ("closing_soon", "highest_value", "recently_published", "agency_friendly"):
            themes.append({"market": market, "category": "all", "angle": angle})
    # Category x Market/Global combinations (12+)
    for category in ("software-dev", "cloud-infra", "ai-data", "crm-erp", "cybersecurity", "it-consulting"):
        themes.append({"market": "UK", "category": category, "angle": "closing_soon"})
        themes.append({"market": "ALL", "category": category, "angle": "agency_friendly"})
    return themes


def _is_english_tender(tender: dict[str, Any]) -> bool:
    payload = tender.get("payload") or tender
    lang = str(payload.get("language") or "en").strip().lower()
    if lang and not lang.startswith("en"):
        return False
    blob = f"{tender.get('title') or payload.get('title') or ''} {payload.get('summary') or ''}"
    return not bool(NON_ENGLISH_RE.search(blob))


def _tender_categories(tender: dict[str, Any]) -> set[str]:
    payload = tender.get("payload") or tender
    cats = (payload.get("taxonomy") or {}).get("categories") or []
    out = {str(c).strip().lower() for c in cats if c}
    if "data-analytics" in out or "ai-ml" in out:
        out.add("ai-data")
    return out


def _tender_days_left(tender: dict[str, Any]) -> int | None:
    payload = tender.get("payload") or tender
    if payload.get("days_remaining") is not None:
        try:
            return int(payload["days_remaining"])
        except Exception:
            pass
    dl = (tender.get("deadline_at") or payload.get("deadline_at") or "").strip()[:10]
    if not dl:
        return None
    try:
        dt = datetime.strptime(dl, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return max(0, (dt - datetime.now(timezone.utc)).days)
    except Exception:
        return None


def _tender_budget_val(tender: dict[str, Any]) -> float:
    payload = tender.get("payload") or tender
    b = (payload.get("budget") or {}).get("amount_eur") or tender.get("budget_eur") or (payload.get("budget") or {}).get("amount")
    try:
        return float(b or 0)
    except Exception:
        return 0.0


def clean_full_roundup_title(raw_title: str, buyer: str = "") -> str:
    """Preserve the complete meaningful title (never chop mid-phrase); strip only noisy ref prefixes/suffixes."""
    t = _clean_spoken_title(raw_title, buyer)
    t = re.sub(r"^(?:Tender|RFP|RFT|ITT|RFQ)\s+[\w/-]+\s*[-–—:]\s*", "", t, flags=re.IGNORECASE)
    # Strip trailing or parenthesized numeric procurement ref codes like "210901/8077" or "(210901-8077)"
    t = re.sub(r"\s*\(?\b\d{4,}[/-]\d{2,}\b\)?", "", t)
    t = t.replace('"', "").replace("'", "").strip(" -:;")
    return t or "Public Sector IT Opportunity"


def _prep_spoken_text(text: str) -> str:
    s = re.sub(r"\(AI\)", "", text)
    s = re.sub(r"\bAI\b", "A I", s)
    s = re.sub(r"\bCRM\b", "C R M", s)
    s = re.sub(r"\bERP\b", "E R P", s)
    return normalize_voiceover_for_speech(s)


def _is_outside_cooldown(tender: dict[str, Any], now: datetime, cooldown_days: int = 14) -> bool:
    """Return True if tender has never been featured in a roundup or was featured >= cooldown_days ago."""
    ts = str(tender.get("roundup_featured_at") or "").strip()
    if not ts:
        return True
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return (now - dt).days >= cooldown_days
    except Exception:
        return True


def _in_deadline_window(tender: dict[str, Any], min_days: int, max_days: int) -> bool:
    """Enforce actionable bid buffer window (7-21d closing soon, 10-60d standard; never <7d or >60d)."""
    days = _tender_days_left(tender)
    if days is None:
        return False
    return min_days <= days <= max_days


def select_roundup_set(
    pool: list[dict[str, Any]],
    *,
    count: int = 3,
    now: datetime | None = None,
    theme_index: int | None = None,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Select a dynamic roundup theme and its matching Top N fresh English tenders in the actionable buffer window."""
    dt = now or datetime.now(timezone.utc)
    themes = build_roundup_themes()
    start_idx = theme_index if theme_index is not None else (dt.timetuple().tm_yday * 6 + dt.hour // 4) % len(themes)

    english_pool = [
        t for t in pool
        if _is_english_tender(t)
        and _is_outside_cooldown(t, dt, cooldown_days=14)
        and (t.get("title") or (t.get("payload") or {}).get("title"))
        and (t.get("buyer_name") or ((t.get("payload") or {}).get("buyer") or {}).get("name"))
    ]

    # Sort helper: strictly prioritize never-featured (roundup_featured_at IS NULL) first
    def _unfeatured_rank(t: dict[str, Any]) -> int:
        return 0 if not t.get("roundup_featured_at") else 1

    for offset in range(len(themes)):
        spec = themes[(start_idx + offset) % len(themes)]
        filtered = list(english_pool)
        if spec["market"] != "ALL":
            filtered = [t for t in filtered if (t.get("region") or (t.get("payload") or {}).get("region")) == spec["market"]]
        if spec["category"] != "all":
            filtered = [t for t in filtered if spec["category"] in _tender_categories(t)]

        if spec["angle"] == "closing_soon":
            # Closing soon urgency window: 7 to 21 days left
            candidates = [t for t in filtered if _in_deadline_window(t, 7, 21)]
            candidates.sort(key=lambda t: (_unfeatured_rank(t), _tender_days_left(t) or 999, -_tender_budget_val(t)))
        elif spec["angle"] == "highest_value":
            # Standard actionable window: 10 to 60 days left with disclosed budget
            candidates = [t for t in filtered if _in_deadline_window(t, 10, 60) and _tender_budget_val(t) > 0]
            candidates.sort(key=lambda t: (_unfeatured_rank(t), -_tender_budget_val(t)))
        elif spec["angle"] == "recently_published":
            candidates = [t for t in filtered if _in_deadline_window(t, 10, 60)]
            candidates.sort(
                key=lambda t: (
                    _unfeatured_rank(t),
                    str((t.get("payload") or {}).get("published_at") or t.get("updated_at") or ""),
                ),
                reverse=False,
            )
            # Keep unfeatured first, then newest published_at
            candidates.sort(
                key=lambda t: str((t.get("payload") or {}).get("published_at") or t.get("updated_at") or ""),
                reverse=True,
            )
            candidates.sort(key=_unfeatured_rank)
        else:
            candidates = [t for t in filtered if _in_deadline_window(t, 10, 60)]
            candidates.sort(key=lambda t: (_unfeatured_rank(t), -(float(t.get("score") or 0)), -_tender_budget_val(t)))

        if len(candidates) >= count:
            return spec, candidates[:count]

    # Fallback: any English tenders in the global 7-60 day actionable window
    fallback = [t for t in english_pool if _in_deadline_window(t, 7, 60)]
    fallback.sort(key=lambda t: (_unfeatured_rank(t), -(float(t.get("score") or 0)), -_tender_budget_val(t)))
    return {"market": "ALL", "category": "all", "angle": "agency_friendly"}, fallback[:count]


def build_roundup_content(
    spec: dict[str, str],
    tenders: list[dict[str, Any]],
    *,
    visual_theme: str = "light",
) -> dict[str, Any]:
    """Build structured cards, spoken beats, and OpSec-safe 4-platform captions (known facts only)."""
    count = len(tenders)
    count_word = {3: "three", 4: "four", 5: "five"}.get(count, str(count))
    m_meta = MARKET_META.get(spec["market"], MARKET_META["ALL"])
    c_meta = CATEGORY_META.get(spec["category"], CATEGORY_META["all"])
    a_meta = ANGLE_META.get(spec["angle"], ANGLE_META["agency_friendly"])

    headline = f"Top {count} {m_meta['label']} {c_meta['label']} Tenders {a_meta['headline_suffix']}"
    cover_spoken = _prep_spoken_text(
        f"Here are the top {count_word} {m_meta['spoken']} {c_meta['spoken']} tenders {a_meta['spoken_suffix']}."
    )

    ordinal_words = ["one", "two", "three", "four", "five"]
    cards: list[dict[str, Any]] = []
    segments: list[tuple[str, str]] = [("cover", cover_spoken)]

    for idx, t in enumerate(tenders, 1):
        payload = t.get("payload") or t
        buyer = str(t.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Buyer").strip()
        if buyer.isupper() and len(buyer) > 6:
            buyer = buyer.title()
        raw_title = str(t.get("title") or payload.get("title") or "Public Sector IT Opportunity").strip()
        full_title = clean_full_roundup_title(raw_title, buyer)
        title_font = 23 if len(full_title) > 78 else (25 if len(full_title) > 55 else 28)

        budget_disp = _format_budget(t)
        budget_spoken = _format_budget_spoken(t)
        dl = str(t.get("deadline_at") or payload.get("deadline_at") or "").strip()[:10]
        spoken_dl = _iso_date_to_words(dl) if dl else ""
        days = _tender_days_left(t)
        if days == 1:
            days_badge = "1 day left"
        elif days is not None and days > 1:
            days_badge = f"{days} days left"
        else:
            days_badge = "Open now"

        scope = _clean_spoken_summary(str(payload.get("summary") or ""), buyer, max_chars=135)
        if not scope:
            scope = _clean_spoken_summary(str(payload.get("summary") or ""), buyer, max_chars=200)

        region_code = str(t.get("region") or payload.get("region") or m_meta["label"]).strip()
        slug = str(t.get("slug") or payload.get("slug") or "").strip()
        url = f"https://openittenders.com/tender/{slug}/" if slug else "https://openittenders.com/"

        # Spoken beat: strictly known facts only
        ord_word = ordinal_words[idx - 1] if idx <= len(ordinal_words) else str(idx)
        bits = [f"Number {ord_word}: {buyer}."]
        if budget_spoken:
            bits.append(f"{budget_spoken} for {full_title}")
        else:
            bits.append(f"Open contract for {full_title}")
        if spoken_dl:
            bits[-1] += f", due {spoken_dl}."
        else:
            bits[-1] += "."
        segments.append((f"item_{idx}_head", _prep_spoken_text(" ".join(bits))))

        cards.append(
            {
                "rank": f"0{idx}",
                "buyer": buyer,
                "region": region_code,
                "title": full_title,
                "title_font": title_font,
                "budget": budget_disp,
                "deadline": dl,
                "days_badge": days_badge,
                "scope": scope,
                "url": url,
            }
        )

    cta_spoken = select_social_variant().get("closer") or (
        "Go to Open I T Tenders dot com and start your free three-day trial to get the full tender details, "
        "and share this video with your community for anyone looking for an opportunity like this."
    )
    segments.append(("cta", cta_spoken))

    # Build OpSec-safe, multi-line, zero-URL platform captions (known facts only)
    bullet_lines = []
    for c in cards:
        parts = [f"{c['rank']}. {c['buyer']}: {c['title']}"]
        extras = [x for x in (c["budget"], f"Due {c['deadline']}" if c["deadline"] else "") if x]
        if extras:
            parts.append(f"({' · '.join(extras)})")
        bullet_lines.append(" ".join(parts))
    bullets_block = "\n".join(bullet_lines)

    linkedin = (
        f"{headline}\n\n"
        f"{bullets_block}\n\n"
        f"Start your 3-day free trial for daily matched public-sector IT briefs:\nhttps://openittenders.com/\n\n"
        f"#PublicSectorIT #GovTech #ITTenders #SoftwareAgencies"
    )
    instagram = (
        f"{headline}\n\n"
        f"{bullets_block}\n\n"
        f"Get daily matched tender briefs across the UK, Ireland, Canada, Australia, and Europe.\n"
        f"Start your 3-day free trial via the link in bio.\n\n"
        f"#OpenITTenders #GovTech #PublicSectorIT #SoftwareAgency #TechTenders"
    )
    facebook = (
        f"{headline}\n\n"
        f"{bullets_block}\n\n"
        f"Read the full structured briefs and start a 3-day free trial via the link in bio."
    )

    # Multi-line zero-URL unified caption (<= 260 chars, safe universal fallback)
    uni_tags = "#GovTech #ITTenders #PublicSectorIT"
    uni_cta = "Full bid briefs and 3-day free trial in bio."
    short_lines = []
    for c in cards[:3]:
        b_short = c["buyer"] if len(c["buyer"]) <= 28 else c["buyer"][:28].rsplit(" ", 1)[0].rstrip(",;:-")
        extra = f" ({c['budget']})" if c["budget"] else ""
        short_lines.append(f"{c['rank']}. {b_short}{extra}")
    uni_body = "\n".join(short_lines)
    unified = f"{headline}\n\n{uni_body}\n\n{uni_cta}\n{uni_tags}"
    if len(unified) > 260:
        avail = max(30, 260 - len(f"{headline}\n\n\n\n{uni_cta}\n{uni_tags}"))
        uni_body = uni_body[:avail].rsplit("\n", 1)[0].strip() or short_lines[0][:avail]
        unified = f"{headline}\n\n{uni_body}\n\n{uni_cta}\n{uni_tags}"

    x_text = f"{headline}\n\n{uni_body}\n\nFull briefs + 3-day free trial:\nhttps://openittenders.com/"
    youtube_title = headline if len(headline) <= 98 else headline[:95].rsplit(" ", 1)[0].rstrip(",;:-")
    youtube = (
        f"{youtube_title}\n\n"
        f"{bullets_block}\n\n"
        f"Search Open IT Tenders or check our channel bio for the full structured bid briefs and a 3-day free trial.\n\n"
        f"#Shorts #GovTech #ITTenders #PublicSectorIT #SoftwareAgency"
    )

    validated = validate_social_copy(
        {
            "voiceover_script": " ".join(s for _, s in segments),
            "theme": visual_theme,
            "caption": unified,
            "captions": {
                "linkedin": linkedin,
                "instagram": instagram,
                "facebook": facebook,
                "x": x_text,
                "youtube_title": youtube_title,
                "youtube": youtube,
            },
        }
    )

    # Variant A combined-pot display when all roundup cards share a disclosed currency
    currencies = set()
    total_amt = 0.0
    for t in tenders:
        p = t.get("payload") or t
        b = p.get("budget") or {}
        amt = float(b.get("amount") or 0)
        cur = str(b.get("currency") or "").strip().upper()
        if amt > 0 and cur:
            currencies.add(cur)
            total_amt += amt
        else:
            currencies.clear()
            total_amt = 0.0
            break
    combined_budget_disp = ""
    if len(currencies) == 1 and total_amt > 0:
        cur = next(iter(currencies))
        combined_budget_disp = f"{cur} {total_amt / 1_000_000:.1f}M" if total_amt >= 1_000_000 else f"{cur} {round(total_amt / 1_000):,}k"

    return {
        "spec": spec,
        "headline": headline,
        "combined_budget": combined_budget_disp,
        "kicker": c_meta["kicker"],
        "tag": m_meta["tag"],
        "pexels_queries": m_meta["pexels"],
        "theme": visual_theme,
        "cards": cards,
        "segments": segments,
        "voiceover_script": validated["voiceover_script"],
        "caption": validated["caption"],
        "captions": validated["captions"],
    }


def _fetch_pexels_portrait_video(
    queries: list[str],
    min_duration_sec: int,
    out_mp4: Path,
) -> Path | None:
    """Option B: Fetch a single continuous Pexels portrait video with duration >= min_duration_sec (zero looping)."""
    api_key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not api_key:
        print("[roundup] PEXELS_API_KEY not set; using static brand background", file=sys.stderr)
        return None

    candidates: list[dict[str, Any]] = []
    for q in queries:
        qs = urllib.parse.urlencode(
            {
                "query": q,
                "orientation": "portrait",
                "per_page": 15,
                "min_duration": max(15, min_duration_sec),
            }
        )
        req = urllib.request.Request(
            f"https://api.pexels.com/videos/search?{qs}",
            headers={"Authorization": api_key, "User-Agent": "OpenITTenders-Roundup/1.0"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for vid in data.get("videos") or []:
                if int(vid.get("duration") or 0) >= min_duration_sec:
                    candidates.append(vid)
        except Exception as exc:
            print(f"[roundup] Pexels query {q!r} failed: {exc}", file=sys.stderr)
        if len(candidates) >= 5:
            break

    if not candidates:
        print(
            f"[roundup] No Pexels portrait video >= {min_duration_sec}s found; using clean static brand background",
            file=sys.stderr,
        )
        return None

    chosen = random.choice(candidates)
    vfiles = [
        vf for vf in (chosen.get("video_files") or [])
        if vf.get("file_type") == "video/mp4" and vf.get("link")
    ]
    if not vfiles:
        return None
    # Prefer HD portrait (height >= 960, <= 1920)
    vfiles.sort(key=lambda vf: abs(int(vf.get("height") or 0) - 1280))
    dl_url = vfiles[0]["link"]
    raw_path = out_mp4.with_name("pexels_raw.mp4")
    try:
        req = urllib.request.Request(dl_url, headers={"User-Agent": "OpenITTenders-Roundup/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw_path.write_bytes(resp.read())
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(raw_path),
                "-t", str(min_duration_sec + 4),
                "-vf", "scale=450:800:force_original_aspect_ratio=increase,crop=450:800,fps=24",
                "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "22",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(out_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        raw_path.unlink(missing_ok=True)
        return out_mp4 if out_mp4.exists() else None
    except Exception as exc:
        print(f"[roundup] Pexels download/transcode failed: {exc}", file=sys.stderr)
        return None


async def _synth_segments_with_words(
    segments: list[tuple[str, str]],
    tmp_dir: Path,
    voice: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[Path, float]], float]:
    import edge_tts

    timings: list[dict[str, Any]] = []
    all_words: list[dict[str, Any]] = []
    mp3_paths: list[tuple[Path, float]] = []
    t_cursor = 0.0

    for i, (key, text) in enumerate(segments):
        p = tmp_dir / f"part_{i}_{key}.mp3"
        comm = edge_tts.Communicate(text, voice, rate="-2%", pitch=DEFAULT_VOICE_PITCH, boundary="WordBoundary")
        words: list[dict[str, Any]] = []
        with p.open("wb") as f:
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    f.write(chunk["data"])
                elif chunk.get("type") == "WordBoundary":
                    w_txt = str(chunk.get("text") or "").strip()
                    if w_txt:
                        words.append(
                            {
                                "t": round(t_cursor + float(chunk.get("offset", 0)) / 10_000_000.0, 3),
                                "d": round(float(chunk.get("duration", 0)) / 10_000_000.0, 3),
                                "w": w_txt,
                            }
                        )
        probe = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(p)],
            capture_output=True, text=True, check=True,
        )
        dur = float(json.loads(probe.stdout)["format"]["duration"])
        pause = 0.35
        timings.append({"key": key, "start": round(t_cursor, 3), "dur": round(dur, 3), "pause": pause})
        all_words.extend(words)
        mp3_paths.append((p, dur + pause))
        t_cursor += dur + pause

    return timings, all_words, mp3_paths, t_cursor


def render_roundup_video(
    content: dict[str, Any],
    *,
    output_mp4: Path,
    voice: str = DEFAULT_VOICE,
) -> float:
    """Synthesize voiceover, fetch Option B continuous Pexels B-roll, and render 1080x1920 9:16 MP4."""
    from playwright.sync_api import sync_playwright

    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required to render roundup video")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="oit_roundup_") as td:
        tmp = Path(td)
        timings, all_words, mp3_paths, total_audio_sec = asyncio.run(
            _synth_segments_with_words(content["segments"], tmp, voice)
        )
        total_sec = total_audio_sec + 1.4

        # Master audio
        af = "highpass=f=80,lowpass=f=12500,acompressor=threshold=-18dB:ratio=2.4:attack=15:release=140,loudnorm=I=-14:TP=-1.5:LRA=9"
        padded_wavs: list[Path] = []
        for i, (p, target_dur) in enumerate(mp3_paths):
            wav = tmp / f"part_{i}.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-i", str(p), "-af", f"apad=whole_dur={target_dur:.3f}", "-t", f"{target_dur:.3f}", str(wav)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            padded_wavs.append(wav)
        concat_txt = tmp / "audio_concat.txt"
        concat_txt.write_text("\n".join(f"file '{w}'" for w in padded_wavs), encoding="utf-8")
        master_mp3 = tmp / "master_voiceover.mp3"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-af", f"{af},apad=pad_dur=1.4", "-c:a", "libmp3lame", "-b:a", "192k", str(master_mp3)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        # Option B: fetch a single continuous Pexels portrait video >= narration + 2s (static flat fallback if none)
        required_sec = math.ceil(total_sec) + 2
        broll_mp4 = _fetch_pexels_portrait_video(content["pexels_queries"], required_sec, tmp / "broll.mp4")

        chunks = [
            {
                "start": all_words[i]["t"],
                "end": round(all_words[min(i + 3, len(all_words) - 1)]["t"] + all_words[min(i + 3, len(all_words) - 1)]["d"] + 0.15, 3),
                "words": all_words[i : i + 4],
            }
            for i in range(0, len(all_words), 4)
        ]

        cards = content["cards"]
        total_items = len(cards)
        theme = "light" if content.get("theme") == "light" else "dark"
        broll_tag = (
            f'<video id="brollVideo" src="{broll_mp4.as_uri()}" autoplay muted playsinline></video>'
            if broll_mp4
            else ""
        )

        teaser_rows_html = "".join(
            f"""
            <div class="teaser-row">
              <div style="display:flex;gap:12px;align-items:baseline;min-width:0;">
                <span style="color:var(--accent);font-weight:800;font-size:14px;">{c['rank']}</span>
                <span style="font-size:14px;font-weight:600;color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{html.escape(c['buyer'])}</span>
              </div>
              <span style="font-size:14px;font-weight:800;color:var(--signal);flex-shrink:0;">{html.escape(c['budget'] or c['days_badge'])}</span>
            </div>"""
            for c in cards
        )

        item_scenes_html = []
        for idx, c in enumerate(cards, 1):
            metrics_cells = []
            if c["budget"]:
                metrics_cells.append(f'<div><div class="m-label">Estimated Value</div><div class="m-val accent">{html.escape(c["budget"])}</div></div>')
            if c["deadline"]:
                metrics_cells.append(f'<div><div class="m-label">Deadline</div><div class="m-val">{html.escape(c["deadline"])}</div></div>')
            metrics_html = (
                f'<div class="rule" data-step="rule1"></div><div class="metrics reveal" data-step="metrics">{"".join(metrics_cells)}</div><div class="rule" data-step="rule2" style="margin-bottom:16px;"></div>'
                if metrics_cells
                else '<div class="rule" data-step="rule1" style="margin-bottom:16px;"></div>'
            )
            item_scenes_html.append(
                f"""
                <div class="scene" id="scene_item_{idx}">
                  <div class="reveal" data-step="rank" style="display:flex;align-items:baseline;justify-content:space-between;margin-bottom:10px;">
                    <span style="font-family:'Newsreader',Georgia,serif;font-size:58px;font-weight:700;line-height:1;color:var(--accent);">{c['rank']}</span>
                    <span style="font-size:12px;font-weight:800;letter-spacing:0.08em;text-transform:uppercase;color:var(--signal);">{html.escape(c['days_badge'])}</span>
                  </div>
                  <div class="reveal" data-step="buyer" style="font-size:13px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:var(--ink-muted);margin-bottom:8px;">
                    {html.escape(c['buyer'])} · {html.escape(c['region'])}
                  </div>
                  <h2 class="reveal" data-step="title" style="font-size:{c['title_font']}px;line-height:1.15;margin-bottom:18px;">
                    {html.escape(c['title'])}
                  </h2>
                  {metrics_html}
                  <p class="reveal" data-step="scope" style="font-size:15px;line-height:1.48;color:var(--ink-muted);">
                    {html.escape(c['scope'])}
                  </p>
                </div>"""
            )

        stage_html = f"""<!doctype html>
<html lang="en" data-theme="{theme}">
<head>
<meta charset="utf-8">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Newsreader:opsz,wght@6..72,600;6..72,700&family=Plus+Jakarta+Sans:wght@500;600;700;800&display=swap" rel="stylesheet">
<style>
  [data-theme="dark"] {{
    --bg: #0b0f17; --scrim: rgba(11, 15, 23, 0.58); --border: rgba(243, 244, 246, 0.18);
    --ink: #f9fafb; --ink-muted: #e5e7eb; --accent: #38bdf8; --signal: #f59e0b;
    --kw-dim: #9ca3af; --kw-spoken: #ffffff; --kw-active: #f59e0b;
    --cap-shadow: 0 2px 12px rgba(0, 0, 0, 0.92);
  }}
  [data-theme="light"] {{
    --bg: #f6f5f1; --scrim: rgba(246, 245, 241, 0.72); --border: rgba(17, 24, 39, 0.18);
    --ink: #111827; --ink-muted: #1f2937; --accent: #0b4f6c; --signal: #b45309;
    --kw-dim: #6b7280; --kw-spoken: #111827; --kw-active: #0b4f6c;
    --cap-shadow: 0 1px 10px rgba(246, 245, 241, 0.95);
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{ width: 450px; height: 800px; overflow: hidden; background: var(--bg); color: var(--ink); font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, sans-serif; -webkit-font-smoothing: antialiased; }}
  #brollVideo {{ position: fixed; inset: 0; width: 450px; height: 800px; object-fit: cover; z-index: 0; opacity: 1; }}
  .scrim {{ position: fixed; inset: 0; background: var(--scrim); z-index: 1; }}
  .stage {{ position: relative; z-index: 2; width: 450px; height: 800px; padding: 36px 32px 30px; display: flex; flex-direction: column; justify-content: space-between; }}
  .masthead {{ display: flex; align-items: center; justify-content: space-between; padding-bottom: 14px; border-bottom: 1px solid var(--border); }}
  .wordmark {{ display: inline-flex; align-items: center; gap: 8px; font-family: 'Newsreader', Georgia, serif; font-weight: 600; font-size: 16px; letter-spacing: 0.055em; text-transform: uppercase; color: var(--ink); white-space: nowrap; }}
  .wordmark-mark {{ width: 22px; height: 16.5px; flex-shrink: 0; display: block; }}
  .tag {{ font-size: 11px; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase; color: var(--accent); }}
  .scene {{ position: absolute; left: 32px; right: 32px; top: 92px; bottom: 158px; display: flex; flex-direction: column; justify-content: center; opacity: 0; pointer-events: none; transition: opacity 0.35s ease; }}
  .scene.active {{ opacity: 1; }}
  h1, h2 {{ font-family: 'Newsreader', Georgia, serif; font-weight: 700; letter-spacing: -0.02em; color: var(--ink); }}
  .reveal {{ opacity: 0; transform: translateY(14px); transition: opacity 0.42s cubic-bezier(0.22,1,0.36,1), transform 0.42s cubic-bezier(0.22,1,0.36,1); }}
  .reveal.in {{ opacity: 1; transform: translateY(0); }}
  .rule {{ height: 1px; background: var(--border); width: 0%; transition: width 0.5s cubic-bezier(0.22,1,0.36,1); }}
  .rule.in {{ width: 100%; }}
  .teaser-row {{ display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 12px 0; border-top: 1px solid var(--border); }}
  .metrics {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 16px; padding: 14px 0; }}
  .m-label {{ font-size: 11px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: var(--ink-muted); margin-bottom: 4px; }}
  .m-val {{ font-size: 20px; font-weight: 800; color: var(--ink); }}
  .m-val.accent {{ color: var(--accent); }}
  .btn-cta {{ display: inline-block; background: #f59e0b; color: #0b0f17; font-size: 18px; font-weight: 800; padding: 16px 26px; border-radius: 8px; }}
  .caption-zone {{ position: absolute; left: 26px; right: 26px; bottom: 68px; height: 74px; display: flex; align-items: center; justify-content: center; text-align: center; z-index: 10; }}
  .caption-pill {{ display: inline-flex; flex-wrap: wrap; justify-content: center; gap: 6px; padding: 4px 8px; background: transparent; border: none; font-size: 19px; font-weight: 800; line-height: 1.25; text-shadow: var(--cap-shadow); }}
  .kw {{ color: var(--kw-dim); transition: color 0.08s ease; }}
  .kw.spoken {{ color: var(--kw-spoken); }}
  .kw.active {{ color: var(--kw-active); }}
  .footer {{ display: flex; align-items: center; justify-content: space-between; padding-top: 12px; border-top: 1px solid var(--border); font-size: 12px; font-weight: 700; color: var(--ink-muted); }}
  .progress-track {{ width: 110px; height: 4px; background: var(--border); border-radius: 2px; overflow: hidden; }}
  .progress-fill {{ height: 100%; width: 0%; background: var(--accent); transition: width 0.25s linear; }}
  #cursor {{ position: fixed; left: 0; top: 0; width: 38px; height: 38px; z-index: 99; opacity: 0; transform: translate(330px, 700px); transition: transform 0.7s cubic-bezier(0.22,1,0.36,1), opacity 0.25s ease; filter: drop-shadow(0 3px 6px rgba(0,0,0,0.45)); }}
  #ripple {{ position: fixed; width: 22px; height: 22px; margin: -11px 0 0 -11px; border-radius: 999px; border: 3px solid #f59e0b; z-index: 98; opacity: 0; }}
  @keyframes rip {{ 0% {{ opacity: 0.95; transform: scale(0.4); }} 100% {{ opacity: 0; transform: scale(2.8); }} }}
  .rip-go {{ animation: rip 0.8s ease-out forwards; }}
</style>
</head>
<body>
{broll_tag}
<div class="scrim"></div>
<div class="stage">
  <div class="masthead">
    <div class="wordmark">{LOGO_SVG}<span>Open IT Tenders</span></div>
    <div class="tag" id="topTag">{html.escape(content['tag'])}</div>
  </div>
  <div class="scene active" id="scene_cover">
    {f'<div style="font-size:11px;font-weight:800;letter-spacing:0.14em;text-transform:uppercase;color:var(--accent);margin-bottom:6px;">COMBINED CONTRACT VALUE</div><div style="font-family:Newsreader,Georgia,serif;font-size:54px;font-weight:700;line-height:0.98;letter-spacing:-0.03em;color:var(--signal);margin-bottom:14px;">{html.escape(content["combined_budget"])}</div>' if content.get("combined_budget") else f'<div style="font-size:12px;font-weight:700;letter-spacing:0.14em;text-transform:uppercase;color:var(--accent);margin-bottom:12px;">{html.escape(content["kicker"])}</div>'}
    <h1 style="font-size:{34 if content.get('combined_budget') else 40}px;line-height:1.06;margin-bottom:14px;">{html.escape(content['headline'])}</h1>
    <p style="font-size:15px;line-height:1.45;color:var(--ink-muted);margin-bottom:18px;">
      Funded public contracts open for agency bids right now.
    </p>
    <div>{teaser_rows_html}</div>
  </div>
  {"".join(item_scenes_html)}
  <div class="scene" id="scene_cta">
    <div class="reveal" data-step="kicker" style="font-size:12px;font-weight:700;letter-spacing:0.14em;text-transform:uppercase;color:var(--accent);margin-bottom:12px;">FULL BRIEF &amp; DOCUMENTS</div>
    <h1 class="reveal" data-step="headline" style="font-size:38px;line-height:1.08;margin-bottom:16px;">Access official documents &amp; bid criteria</h1>
    <p class="reveal" data-step="sub" style="font-size:15px;line-height:1.48;color:var(--ink-muted);margin-bottom:24px;">Submission portal links, qualification checklists, and matched tenders across UK, Ireland, Canada, Australia, and Europe.</p>
    <div class="reveal" data-step="btn">
      <span class="btn-cta" id="ctaBtn">Start 3-day free trial</span>
      <div style="margin-top:16px;font-size:16px;font-weight:700;color:var(--ink);">openittenders.com</div>
      <div style="margin-top:8px;font-size:13px;font-weight:600;color:var(--ink-muted);">Share with someone in your community who bids on contracts like this</div>
    </div>
  </div>
  <div class="caption-zone"><div class="caption-pill" id="captionPill" style="opacity:0;"></div></div>
  <div class="footer"><span>openittenders.com</span><div class="progress-track"><div class="progress-fill" id="prog"></div></div></div>
</div>
<div id="ripple"></div>
<div id="cursor"><svg viewBox="0 0 28 28" width="38" height="38" xmlns="http://www.w3.org/2000/svg"><path d="M4 2 L4 23 L9.8 17.8 L13.8 26 L17.1 24.4 L13.1 16.2 L21 16.2 Z" fill="#ffffff" stroke="#111111" stroke-width="2" stroke-linejoin="round"/></svg></div>
<script>
window.__CHUNKS = {json.dumps(chunks)};
window.__TIMINGS = {json.dumps(timings)};
window.__TOTAL = {round(total_sec, 3)};
window.__COUNT = {total_items};
window.__START_ANIM = () => {{
  const t0 = performance.now();
  const pill = document.getElementById('captionPill');
  const prog = document.getElementById('prog');
  const fired = new Set();
  function tick() {{
    const sec = (performance.now() - t0) / 1000.0;
    prog.style.width = Math.min(100, (sec / window.__TOTAL) * 100).toFixed(1) + '%';
    let activeChunk = null;
    for (const ch of window.__CHUNKS) {{
      if (sec >= ch.start && sec <= ch.end) {{ activeChunk = ch; break; }}
    }}
    if (activeChunk) {{
      pill.style.opacity = '1';
      pill.innerHTML = activeChunk.words.map(w => {{
        let cls = 'kw';
        if (sec >= w.t && sec <= w.t + Math.max(w.d, 0.16)) cls = 'kw active';
        else if (sec > w.t) cls = 'kw spoken';
        return `<span class="${{cls}}">${{w.w}}</span>`;
      }}).join(' ');
    }} else {{
      pill.style.opacity = '0';
    }}
    for (const seg of window.__TIMINGS) {{
      const k = seg.key;
      if (k.startsWith('item_') && sec >= seg.start && !fired.has(k + '_0')) {{
        fired.add(k + '_0');
        const idx = k.split('_')[1];
        document.querySelectorAll('.scene').forEach(el => el.classList.remove('active'));
        const sc = document.getElementById('scene_item_' + idx);
        sc.classList.add('active');
        document.getElementById('topTag').textContent = '0' + idx + ' OF 0' + window.__COUNT;
        sc.querySelector('[data-step="rank"]')?.classList.add('in');
        sc.querySelector('[data-step="buyer"]')?.classList.add('in');
      }}
      if (k.startsWith('item_') && sec >= seg.start + 0.65 && !fired.has(k + '_1')) {{
        fired.add(k + '_1');
        document.getElementById('scene_item_' + k.split('_')[1])?.querySelector('[data-step="title"]')?.classList.add('in');
      }}
      if (k.startsWith('item_') && sec >= seg.start + 1.4 && !fired.has(k + '_2')) {{
        fired.add(k + '_2');
        const sc = document.getElementById('scene_item_' + k.split('_')[1]);
        sc?.querySelector('[data-step="rule1"]')?.classList.add('in');
        sc?.querySelector('[data-step="metrics"]')?.classList.add('in');
        sc?.querySelector('[data-step="rule2"]')?.classList.add('in');
      }}
      if (k.startsWith('item_') && sec >= seg.start + 2.4 && !fired.has(k + '_3')) {{
        fired.add(k + '_3');
        document.getElementById('scene_item_' + k.split('_')[1])?.querySelector('[data-step="scope"]')?.classList.add('in');
      }}
      if (k === 'cta' && sec >= seg.start && !fired.has('cta_0')) {{
        fired.add('cta_0');
        document.querySelectorAll('.scene').forEach(el => el.classList.remove('active'));
        const sc = document.getElementById('scene_cta');
        sc.classList.add('active');
        document.getElementById('topTag').textContent = '3-DAY FREE TRIAL';
        sc.querySelector('[data-step="kicker"]')?.classList.add('in');
        sc.querySelector('[data-step="headline"]')?.classList.add('in');
      }}
      if (k === 'cta' && sec >= seg.start + 0.9 && !fired.has('cta_1')) {{
        fired.add('cta_1');
        const sc = document.getElementById('scene_cta');
        sc.querySelector('[data-step="sub"]')?.classList.add('in');
        sc.querySelector('[data-step="btn"]')?.classList.add('in');
      }}
      if (k === 'cta' && sec >= seg.start + 2.6 && !fired.has('cta_cur')) {{
        fired.add('cta_cur');
        const btn = document.getElementById('ctaBtn');
        const cur = document.getElementById('cursor');
        const r = btn.getBoundingClientRect();
        cur.style.opacity = '1';
        requestAnimationFrame(() => {{ cur.style.transform = `translate(${{Math.round(r.left + r.width*0.55)}}px, ${{Math.round(r.top + r.height*0.55)}}px)`; }});
      }}
      if (k === 'cta' && sec >= seg.start + 3.4 && !fired.has('cta_rip')) {{
        fired.add('cta_rip');
        const btn = document.getElementById('ctaBtn');
        const rip = document.getElementById('ripple');
        const r = btn.getBoundingClientRect();
        rip.style.left = Math.round(r.left + r.width*0.55) + 'px';
        rip.style.top = Math.round(r.top + r.height*0.55) + 'px';
        rip.classList.add('rip-go');
      }}
    }}
    if (sec < window.__TOTAL + 0.5) requestAnimationFrame(tick);
  }}
  requestAnimationFrame(tick);
}};
</script>
</body>
</html>"""

        html_path = tmp / "roundup_stage.html"
        html_path.write_text(stage_html, encoding="utf-8")

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(
                viewport={"width": 450, "height": 800},
                device_scale_factor=1,
                record_video_dir=str(tmp),
                record_video_size={"width": 450, "height": 800},
            )
            t0 = time.monotonic()
            page = ctx.new_page()
            page.goto(html_path.as_uri(), wait_until="domcontentloaded", timeout=30000)
            try:
                page.evaluate("() => document.fonts.ready")
            except Exception:
                pass
            page.wait_for_timeout(400)
            load_offset = round(time.monotonic() - t0, 3)
            page.evaluate("window.__START_ANIM()")
            page.wait_for_timeout(int((total_sec + 0.4) * 1000))
            raw_webm = Path(page.video.path())
            ctx.close()
            browser.close()

        subprocess.run(
            [
                "ffmpeg", "-y",
                "-ss", f"{load_offset:.3f}", "-i", str(raw_webm),
                "-i", str(master_mp3),
                "-vf", f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:flags=lanczos",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k",
                "-shortest", "-movflags", "+faststart",
                str(output_mp4),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    return round(total_sec, 2)


def main() -> int:
    parser = argparse.ArgumentParser(description="Open IT Tenders Roundup Video Producer")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--local-json", help="Optional local active.json for offline testing")
    parser.add_argument("--count", type=int, default=3, choices=[3, 5])
    parser.add_argument("--theme", default="auto", choices=["auto", "light", "dark"])
    parser.add_argument("--voice", default=DEFAULT_VOICE)
    parser.add_argument("--skip-media", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    api_base = os.environ.get("OIT_API_BASE", DEFAULT_API_BASE).rstrip("/")
    secret = os.environ.get("INTERNAL_DIGEST_SECRET", "").strip()

    if args.local_json:
        pool = json.loads(Path(args.local_json).read_text(encoding="utf-8"))
    else:
        if not secret:
            raise RuntimeError("INTERNAL_DIGEST_SECRET is required when not using --local-json")
        res = _api_request("GET", f"{api_base}/api/internal/social/pool?limit=160", secret)
        pool = res.get("tenders") or []

    now = datetime.now(timezone.utc)
    spec, chosen = select_roundup_set(pool, count=args.count, now=now)
    if len(chosen) < 2:
        print(json.dumps({"ok": True, "skipped": True, "reason": "Not enough live English tenders"}))
        return 0

    visual_theme = ("light" if (now.timetuple().tm_yday + now.hour // 4) % 2 == 0 else "dark") if args.theme == "auto" else args.theme
    content = build_roundup_content(spec, chosen, visual_theme=visual_theme)

    slug = f"roundup-{spec['market'].lower()}-{spec['category']}-{spec['angle']}-{now.strftime('%Y%m%d-%H%M')}"
    out_dir = Path(args.out_dir) / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    mp4_path = out_dir / f"{slug}.mp4"
    (out_dir / "voiceover_script.txt").write_text(content["voiceover_script"], encoding="utf-8")
    (out_dir / "captions.json").write_text(json.dumps(content["captions"], indent=2), encoding="utf-8")

    duration_sec = 0.0
    if not args.skip_media:
        duration_sec = render_roundup_video(content, output_mp4=mp4_path, voice=args.voice)

    bundle = {
        "kind": "roundup",
        "slug": slug,
        "headline": content["headline"],
        "title": content["headline"],
        "tender_url": "https://openittenders.com/",
        "theme": visual_theme,
        "count": len(chosen),
        "duration_sec": duration_sec,
        "voiceover_script": content["voiceover_script"],
        "caption": content["caption"],
        "captions": content["captions"],
        "files": {"video_mp4": str(mp4_path)},
        "created_at": now.isoformat(),
    }

    if not args.dry_run:
        if secret:
            featured_slugs = [str(t.get("slug") or (t.get("payload") or {}).get("slug") or "") for t in chosen]
            featured_slugs = [s for s in featured_slugs if s]
            if featured_slugs:
                try:
                    _api_request(
                        "POST",
                        f"{api_base}/api/internal/social/roundup-mark",
                        secret,
                        {"slugs": featured_slugs},
                    )
                except Exception as exc:
                    print(f"[roundup] roundup-mark warning: {exc}", file=sys.stderr)

        run_url = os.environ.get("GITHUB_RUN_URL", str(out_dir))
        task_id = f"RND-{now.strftime('%Y%m%d-%H%M')}"
        review_msg = (
            f"🔎 `@agent-social-media` submitted *{task_id}* (Roundup · {visual_theme}) for `@mgr-reviewer`: *{content['headline']}*\n"
            f"• *Slug:* `{slug}`\n"
            f"• *Artifacts:* {run_url}\n\n"
            f"*Unified Caption:*\n```{content['caption']}```"
        )
        thread_ts = _upload_file_to_slack("SLACK_CH_REVIEWS", mp4_path, f"{slug}.mp4", review_msg)
        if not thread_ts:
            thread_ts = _post_slack("SLACK_CH_REVIEWS", review_msg, username="agent-social-media") or ""
        if thread_ts and thread_ts != "ok":
            bundle["review_thread_ts"] = thread_ts
            bundle["task_id"] = task_id

    bundle_path = out_dir / "bundle.json"
    bundle_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")

    print(json.dumps({"ok": True, "slug": slug, "headline": content["headline"], "theme": visual_theme, "bundle_path": str(bundle_path), "duration_sec": duration_sec}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
