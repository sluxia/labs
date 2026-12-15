"""Generate OpSec-safe voiceover scripts and 4-platform captions for Open IT Tenders."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

# Forbidden internal/stack terms per Agents.md OpSec rule
OPSEC_FORBIDDEN_RE = re.compile(
    r"\b(astro|github pages|github\.io|sqlite|python|node\.?js|cloudflare|d1|wrangler|"
    r"mcp|webhook|webhooks|ocds|unifiedtenderv1|uk_fts|uk_cf|eu_ted|au_austender|"
    r"ca_canadabuys|scraper|scrapers|github actions|claude code|cursor|codex|antigravity|"
    r"go/no-go|go-no-go)\b",
    re.IGNORECASE,
)

VOICEOVER_OPENERS = [
    "You should stop scrolling if your agency builds software or cloud systems.",
    "If your tech agency wants predictable public sector revenue, look at this.",
    "Hello software and cloud teams, a new government contract just went live.",
    "Public sector buyers are actively looking for a delivery partner on this one.",
    "If your engineering team has capacity this quarter, take a look at this tender.",
    "Here is a live public sector technology contract open for agency bids right now.",
    "Digital agencies chasing enterprise retainers, this public contract is worth a look.",
    "Another funded government software tender just dropped today.",
    "If you run a software studio or cloud consultancy, do not miss this brief.",
    "A new public sector technology tender is open for proposals right now.",
]

VOICEOVER_CLOSERS = [
    "Go to Open I T Tenders dot com and start your free three-day trial to get the full tender details, and share this video with your community for anyone looking for an opportunity like this.",
    "Visit Open I T Tenders dot com and start your free three-day trial for the full brief and documents, and share this video with your network for anyone ready to bid on this contract.",
    "Head to Open I T Tenders dot com and start your free three-day trial to access the full submission details, and pass this video along to your community so the right delivery partner sees it.",
    "Go to Open I T Tenders dot com and start your free three-day trial for the complete qualification brief, and share this video with peers in your community who build this kind of system.",
]


def select_social_variant(now: datetime | None = None) -> dict[str, Any]:
    """Deterministically rotate opener, closer, and light/dark theme every 2 hours by weekday + hour."""
    dt = now or datetime.now(timezone.utc)
    slot = dt.weekday() * 12 + (dt.hour // 2)
    return {
        "slot": slot,
        "opener": VOICEOVER_OPENERS[slot % len(VOICEOVER_OPENERS)],
        "closer": VOICEOVER_CLOSERS[slot % len(VOICEOVER_CLOSERS)],
        "theme": "light" if (slot % 2 == 0) else "dark",
    }


_ONES = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_MONTHS = [
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
_ORDINALS = {
    1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
    6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
    11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth", 15: "fifteenth",
    16: "sixteenth", 17: "seventeenth", 18: "eighteenth", 19: "nineteenth", 20: "twentieth",
    21: "twenty-first", 22: "twenty-second", 23: "twenty-third", 24: "twenty-fourth",
    25: "twenty-fifth", 26: "twenty-sixth", 27: "twenty-seventh", 28: "twenty-eighth",
    29: "twenty-ninth", 30: "thirtieth", 31: "thirty-first",
}
_CURRENCY_WORDS = {
    "GBP": ("pound", "pounds"),
    "£": ("pound", "pounds"),
    "EUR": ("euro", "euros"),
    "€": ("euro", "euros"),
    "USD": ("U S dollar", "U S dollars"),
    "$": ("dollar", "dollars"),
    "CAD": ("Canadian dollar", "Canadian dollars"),
    "AUD": ("Australian dollar", "Australian dollars"),
    "NZD": ("New Zealand dollar", "New Zealand dollars"),
}
_REGION_SPOKEN = {
    "UK": "the United Kingdom",
    "GB": "the United Kingdom",
    "IE": "Ireland",
    "AU": "Australia",
    "CA": "Canada",
    "EU": "Europe",
}


def _int_to_words(n: int) -> str:
    """Convert a non-negative integer (0..999,999,999) into natural English words."""
    if n < 0:
        return f"minus {_int_to_words(-n)}"
    if n < 20:
        return _ONES[n]
    if n < 100:
        t, rem = divmod(n, 10)
        return _TENS[t] if rem == 0 else f"{_TENS[t]}-{_ONES[rem]}"
    if n < 1_000:
        h, rem = divmod(n, 100)
        return f"{_ONES[h]} hundred" if rem == 0 else f"{_ONES[h]} hundred and {_int_to_words(rem)}"
    if n < 1_000_000:
        th, rem = divmod(n, 1_000)
        return f"{_int_to_words(th)} thousand" if rem == 0 else f"{_int_to_words(th)} thousand {_int_to_words(rem)}"
    if n < 1_000_000_000:
        m, rem = divmod(n, 1_000_000)
        return f"{_int_to_words(m)} million" if rem == 0 else f"{_int_to_words(m)} million {_int_to_words(rem)}"
    b, rem = divmod(n, 1_000_000_000)
    return f"{_int_to_words(b)} billion" if rem == 0 else f"{_int_to_words(b)} billion {_int_to_words(rem)}"


def _year_to_words(year: int) -> str:
    if 2000 <= year <= 2009:
        return f"two thousand and {_ONES[year - 2000]}" if year > 2000 else "two thousand"
    if 2010 <= year <= 2099:
        return f"twenty {_int_to_words(year - 2000)}"
    return _int_to_words(year)


def _amount_currency_to_words(amount: float, currency_code: str) -> str:
    code = (currency_code or "").strip().upper()
    singular, plural = _CURRENCY_WORDS.get(code, _CURRENCY_WORDS.get(currency_code, ("euro", "euros")))
    if amount >= 1_000_000:
        millions = round(amount / 1_000_000, 1)
        whole = int(millions)
        frac = int(round((millions - whole) * 10))
        if frac == 0:
            num_words = f"{_int_to_words(whole)} million"
        else:
            num_words = f"{_int_to_words(whole)} point {_ONES[frac]} million"
        return f"{num_words} {plural}"
    if amount >= 1_000:
        thousands = int(round(amount / 1_000))
        return f"{_int_to_words(thousands)} thousand {plural}"
    rounded = int(round(amount))
    unit = singular if rounded == 1 else plural
    return f"{_int_to_words(rounded)} {unit}"


def _format_budget_spoken(tender: dict[str, Any]) -> str:
    payload = tender.get("payload") or tender
    budget = payload.get("budget") or {}
    amount = budget.get("amount") or tender.get("budget_eur")
    currency = budget.get("currency") or ("EUR" if tender.get("budget_eur") else "")
    if not amount:
        return ""
    try:
        val = float(amount)
        if val <= 0:
            return ""
        return _amount_currency_to_words(val, str(currency))
    except Exception:
        return ""


def _iso_date_to_words(date_str: str) -> str:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", (date_str or "").strip())
    if not m:
        return ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return f"{_MONTHS[mo]} {_ORDINALS.get(d, _int_to_words(d))}, {_year_to_words(y)}"


def _clean_spoken_title(title: str, buyer: str = "") -> str:
    """Strip underscores, noisy procurement ref codes, and redundant trailing buyer name."""
    t = (title or "").replace("_", " ").strip()
    # Strip country-city prefix like "GB-Middlesbrough: " or "UK-London: "
    t = re.sub(r"^[A-Z]{2}-[A-Za-z\s]{2,28}:\s*", "", t)
    # Strip leading procurement ref codes like "CPT 26 25 - ", "CPT-26-25 ", "9F008-260063 - ", "TII517 - ", "Tii517 "
    t = re.sub(r"^(?:[A-Za-z]{1,6}[-/\s]?\d[\w/-]*|\d[\w/-]{3,})\s*(?:[-:/–—]\s*|\s+)", "", t)
    # Strip redundant trailing " for <Buyer>" or " - <Buyer>" when buyer is already spoken in opener
    if buyer and len(buyer.strip()) >= 4:
        escaped_buyer = re.escape(buyer.strip())
        t = re.sub(rf"\s+(?:for|by|at|with|-|–|—)\s+{escaped_buyer}\s*$", "", t, flags=re.IGNORECASE)
    # Collapse repeated whitespace/dashes
    t = re.sub(r"\s*[-–—]{2,}\s*", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" -:;")
    return t or "Public Sector IT Opportunity"


def _clean_spoken_summary(text: str, buyer: str = "", max_chars: int = 230) -> str:
    """Return complete sentences only (zero mid-sentence '...' cutoffs) and avoid repeating buyer name."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    # Strip raw alphanumeric procurement ref codes like "TRCD3068", "FSCS586", "BPM026968"
    cleaned = re.sub(r"\b[A-Z]{2,6}[-/]?\d{3,6}\b\s*[-:–—]?\s*", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    # Replace leading repeated buyer name with natural pronoun
    if buyer and len(buyer.strip()) >= 4:
        escaped_buyer = re.escape(buyer.strip())
        cleaned = re.sub(rf"^{escaped_buyer}\s+is\b", "They are", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(rf"^{escaped_buyer}\s+are\b", "They are", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(rf"^{escaped_buyer}\s+has\b", "They have", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(rf"^{escaped_buyer}\s+wishes\b", "They want", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(rf"^{escaped_buyer}\s+seeks\b", "They are seeking", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(rf"^{escaped_buyer}\s+requires\b", "They require", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(rf"^The\s+{escaped_buyer}\s+is\b", "They are", cleaned, flags=re.IGNORECASE)

    # Split into complete sentences (ending with ., !, or ?)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    complete = [s for s in sentences if s[-1] in ".!?"]
    if not complete:
        return ""

    chosen: list[str] = []
    total = 0
    for sent in complete:
        if len(sent) > max_chars and not chosen:
            # First sentence alone is long; keep it whole if <= 300 chars rather than slicing mid-sentence
            if len(sent) <= 300:
                chosen.append(sent)
            break
        if total + len(sent) + (1 if chosen else 0) <= max_chars:
            chosen.append(sent)
            total += len(sent) + (1 if len(chosen) > 1 else 0)
        else:
            break
    return " ".join(chosen)


def normalize_voiceover_for_speech(text: str) -> str:
    """Deterministically convert underscores, currencies, ISO dates, and digits into natural spoken words."""
    s = (text or "").replace("_", " ")
    s = s.replace("openittenders.com", "Open I T Tenders dot com")
    s = re.sub(r"\bOpen IT Tenders(?:\s+dot\s+com)?\b", "Open I T Tenders dot com", s, flags=re.IGNORECASE)
    s = re.sub(r"\bOpen I T Tenders(?!\s+dot\s+com)\b", "Open I T Tenders dot com", s, flags=re.IGNORECASE)
    s = s.replace(" — ", ", ").replace(" – ", ", ")
    s = s.replace(" / ", " or ")
    s = re.sub(r"\b24/7\b", "twenty-four seven", s)

    # ISO dates: 2027-01-22 -> January twenty-second, twenty twenty-seven
    s = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", lambda m: _iso_date_to_words(m.group(0)) or m.group(0), s)

    # Currency + amount patterns: GBP 1.2M, EUR 450k, £1,000,000, $250k, CAD 500,000
    def _repl_currency(m: re.Match[str]) -> str:
        cur = m.group(1)
        raw_num = m.group(2).replace(",", "")
        suffix = (m.group(3) or "").lower()
        try:
            val = float(raw_num)
        except Exception:
            return m.group(0)
        if suffix == "m":
            val *= 1_000_000
        elif suffix == "k":
            val *= 1_000
        elif suffix == "b":
            val *= 1_000_000_000
        return _amount_currency_to_words(val, cur)

    s = re.sub(
        r"\b(GBP|EUR|USD|CAD|AUD|NZD)\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*([kKmMbB])?\b",
        _repl_currency,
        s,
    )
    s = re.sub(
        r"(£|€|\$)\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*([kKmMbB])?\b",
        _repl_currency,
        s,
    )

    # Region codes in natural phrasing ("in UK" -> "in the United Kingdom")
    s = re.sub(r"\bin\s+UK\b", "in the United Kingdom", s)
    s = re.sub(r"\bin\s+GB\b", "in the United Kingdom", s)
    s = re.sub(r"\bin\s+IE\b", "in Ireland", s)
    s = re.sub(r"\bin\s+AU\b", "in Australia", s)
    s = re.sub(r"\bin\s+CA\b", "in Canada", s)
    s = re.sub(r"\bin\s+EU\b", "across Europe", s)

    # Standalone decimals like 1.5 -> one point five
    def _repl_decimal(m: re.Match[str]) -> str:
        whole = int(m.group(1))
        frac_digits = " ".join(_ONES[int(ch)] for ch in m.group(2))
        return f"{_int_to_words(whole)} point {frac_digits}"

    s = re.sub(r"\b(\d+)\.(\d+)\b", _repl_decimal, s)

    # Standalone integers (including 3-day -> three-day, years 2026 -> twenty twenty-six)
    def _repl_int(m: re.Match[str]) -> str:
        raw = m.group(0).replace(",", "")
        try:
            n = int(raw)
        except Exception:
            return m.group(0)
        if 2000 <= n <= 2099 and "," not in m.group(0):
            return _year_to_words(n)
        if n <= 999_999_999:
            return _int_to_words(n)
        return m.group(0)

    s = re.sub(r"\b\d{1,3}(?:,\d{3})+\b|\b\d+\b", _repl_int, s)

    # Final cleanup of stray underscores or multiple spaces
    s = re.sub(r"[|_]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _format_budget(tender: dict[str, Any]) -> str:
    payload = tender.get("payload") or tender
    budget = payload.get("budget") or {}
    amount = budget.get("amount") or tender.get("budget_eur")
    currency = budget.get("currency") or ("EUR" if tender.get("budget_eur") else "")
    if not amount:
        return ""
    try:
        val = float(amount)
        if val <= 0:
            return ""
        if val >= 1_000_000:
            return f"{currency} {val / 1_000_000:.1f}M".strip()
        if val >= 1_000:
            return f"{currency} {round(val / 1_000):,}k".strip()
        return f"{currency} {round(val):,}".strip()
    except Exception:
        return ""


def _format_deadline(tender: dict[str, Any]) -> str:
    dl = (tender.get("deadline_at") or (tender.get("payload") or {}).get("deadline_at") or "").strip()
    if not dl:
        return ""
    return dl[:10]


def _clean_summary(text: str, max_chars: int = 220) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars].rsplit(" ", 1)[0].rstrip(",;:-")
    return f"{cut}..."


URL_FORBIDDEN_RE = re.compile(
    r"(https?://\S+|www\.\S+|\b[a-z0-9-]+\.(?:com|org|net|io|co\.uk|gov\.uk)/\S*)",
    re.I,
)


def _clean_multiline(text: str) -> str:
    """Normalize whitespace and ban em dashes / exclamation marks while preserving line breaks and URLs."""
    cleaned = (text or "").replace("—", ", ").replace("–", ", ").replace("!", ".")
    lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in cleaned.splitlines()]
    out = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def strip_urls(text: str) -> str:
    """Remove raw URLs from social captions while preserving clean line breaks."""
    cleaned = URL_FORBIDDEN_RE.sub("", text or "")
    return _clean_multiline(cleaned)


def _trim_x_preserving_url(text: str, max_chars: int = 280) -> str:
    """Trim X caption to <= max_chars while keeping any trailing URL intact."""
    s = _clean_multiline(text)
    if len(s) <= max_chars:
        return s
    m = URL_FORBIDDEN_RE.search(s)
    if not m:
        return _clean_summary(s, max_chars - 3)
    url = m.group(0)
    body = strip_urls(s)
    avail = max(40, max_chars - len(url) - 2)
    trimmed_body = body[:avail].rsplit(" ", 1)[0].rstrip(",;:-")
    return f"{trimmed_body}\n\n{url}".strip()


def validate_social_copy(bundle: dict[str, Any]) -> dict[str, Any]:
    """Validate OpSec compliance and platform-native caption rules.

    - X & LinkedIn: multi-line, direct tender URLs preserved (X <= 280 chars).
    - Instagram, Facebook, YouTube, unified caption: multi-line, strictly ZERO URLs.
    """
    script = str(bundle.get("voiceover_script") or "").strip()
    captions = dict(bundle.get("captions") or {})
    unified = strip_urls(str(bundle.get("caption") or captions.get("instagram") or "").strip())
    for field_name, val in [
        ("voiceover_script", script),
        ("caption", unified),
        *[(f"captions.{k}", str(v)) for k, v in captions.items()],
    ]:
        match = OPSEC_FORBIDDEN_RE.search(val)
        if match:
            raise ValueError(f"OpSec violation in {field_name}: forbidden term '{match.group(0)}'")

    cleaned_caps = {
        "linkedin": _clean_multiline(str(captions.get("linkedin") or "")),
        "instagram": strip_urls(str(captions.get("instagram") or "")),
        "facebook": strip_urls(str(captions.get("facebook") or "")),
        "x": _trim_x_preserving_url(str(captions.get("x") or ""), 280),
        "youtube_title": strip_urls(str(captions.get("youtube_title") or ""))[:100].strip(),
        "youtube": strip_urls(str(captions.get("youtube") or "")),
    }

    return {
        "voiceover_script": normalize_voiceover_for_speech(script),
        "theme": str(bundle.get("theme") or "dark"),
        "caption": unified,
        "captions": cleaned_caps,
    }


def _deterministic_fallback(tender: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    payload = tender.get("payload") or tender
    slug = tender.get("slug") or payload.get("slug") or ""
    url = f"https://openittenders.com/tender/{slug}/" if slug else "https://openittenders.com/"
    title = (tender.get("title") or payload.get("title") or "Public Sector IT Opportunity").strip()
    buyer = (tender.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Buyer").strip()
    spoken_title = _clean_spoken_title(title, buyer)
    region = (tender.get("region") or payload.get("region") or "Public Sector").strip()
    spoken_region = _REGION_SPOKEN.get(region.upper(), region)
    budget_str = _format_budget(tender)
    spoken_budget = _format_budget_spoken(tender)
    deadline_str = _format_deadline(tender)
    spoken_deadline = _iso_date_to_words(deadline_str)
    caption_summary = _clean_spoken_summary(payload.get("summary") or "", "", max_chars=240)
    spoken_summary = _clean_spoken_summary(payload.get("summary") or "", buyer, max_chars=230)

    variant = select_social_variant(now)
    budget_phrase = f"a {spoken_budget} contract" if spoken_budget else "a new public sector contract"
    deadline_phrase = f", with bids due {spoken_deadline}" if spoken_deadline else ""
    parts = [
        variant["opener"],
        f"{buyer} in {spoken_region} just opened {budget_phrase} for {spoken_title}{deadline_phrase}.",
    ]
    if spoken_summary:
        parts.append(spoken_summary)
    parts.append(variant["closer"])
    voiceover = normalize_voiceover_for_speech(" ".join(parts))

    # Build platform-native multi-line captions strictly from known fields
    # (Direct URL on X & LinkedIn; strictly zero URLs on Instagram, Facebook, YouTube, and unified caption)
    headline_prefix = f"{budget_str} {region}" if budget_str else region
    meta_lines = [f"Buyer: {buyer}"]
    if budget_str:
        meta_lines.append(f"Estimated Value: {budget_str}")
    if deadline_str:
        meta_lines.append(f"Deadline: {deadline_str}")

    li_sections = [
        f"{headline_prefix} Public-Sector IT Opportunity: {spoken_title}",
        "\n".join(meta_lines),
    ]
    if caption_summary:
        li_sections.append(caption_summary)
    li_sections.append(f"Read the full structured bid brief and start your 3-day free trial:\n{url}")
    li_sections.append("#PublicSectorIT #GovTech #ITTenders #SoftwareAgencies")
    linkedin = "\n\n".join(li_sections)

    ig_head = f"{headline_prefix} IT tender open now: {spoken_title}"
    ig_meta = f"Buyer: {buyer}" + (f" · Due {deadline_str}" if deadline_str else "")
    ig_sections = [ig_head, ig_meta]
    if caption_summary:
        ig_sections.append(caption_summary)
    ig_sections.append("Start your 3-day free trial for daily matched tender alerts via the link in bio.")
    ig_sections.append("#OpenITTenders #GovTech #PublicSectorIT #SoftwareAgency #TechTenders")
    instagram = "\n\n".join(ig_sections)

    fb_sections = [f"{headline_prefix} IT Tender: {spoken_title}", ig_meta]
    if caption_summary:
        fb_sections.append(caption_summary)
    fb_sections.append("Read the structured brief and start your 3-day free trial via the link in bio.")
    facebook = "\n\n".join(fb_sections)

    # Multi-line zero-URL unified caption (<= 260 chars, safe universal fallback)
    uni_tags = "#GovTech #ITTenders #PublicSectorIT"
    uni_title = spoken_title if len(spoken_title) <= 64 else spoken_title[:64].rsplit(" ", 1)[0].rstrip(",;:-")
    uni_buyer = buyer if len(buyer) <= 40 else buyer[:40].rsplit(" ", 1)[0].rstrip(",;:-")
    uni_line1 = f"{headline_prefix} IT Tender: {uni_title}"
    uni_line2 = f"Buyer: {uni_buyer}" + (f" · Due {deadline_str}" if deadline_str else "")
    uni_cta = "Full bid brief and 3-day free trial in bio."
    unified = f"{uni_line1}\n\n{uni_line2}\n{uni_cta}\n\n{uni_tags}"
    if len(unified) > 260:
        avail = max(30, 260 - len(f"{headline_prefix} IT Tender: \n\n{uni_line2}\n{uni_cta}\n\n{uni_tags}"))
        uni_title = spoken_title[:avail].rsplit(" ", 1)[0].rstrip(",;:-(")
        uni_line1 = f"{headline_prefix} IT Tender: {uni_title}"
        unified = f"{uni_line1}\n\n{uni_line2}\n{uni_cta}\n\n{uni_tags}"

    # X caption: multi-line, <= 280 chars, WITH direct tender URL
    x_cta = f"Full brief + 3-day free trial:\n{url}"
    x_raw = f"{uni_line1}\n\n{uni_line2}\n\n{x_cta}"
    x = _trim_x_preserving_url(x_raw, 280)

    yt_title_raw = f"{headline_prefix} IT Tender: {spoken_title}"
    youtube_title = yt_title_raw if len(yt_title_raw) <= 98 else yt_title_raw[:95].rsplit(" ", 1)[0].rstrip(",;:-")
    yt_sections = [
        youtube_title,
        "\n".join(meta_lines),
    ]
    if caption_summary:
        yt_sections.append(caption_summary)
    yt_sections.append("Search Open IT Tenders or check our channel bio for the full structured bid brief and a 3-day free trial.")
    yt_sections.append("#Shorts #GovTech #ITTenders #PublicSectorIT #SoftwareAgency")
    youtube = "\n\n".join(yt_sections)

    return validate_social_copy(
        {
            "voiceover_script": voiceover,
            "theme": variant["theme"],
            "caption": unified,
            "captions": {
                "linkedin": linkedin,
                "instagram": instagram,
                "facebook": facebook,
                "x": x,
                "youtube_title": youtube_title,
                "youtube": youtube,
            },
        }
    )


def _call_llm_for_social(tender: dict[str, Any]) -> dict[str, Any] | None:
    """Generate platform-native social copy using rotating CSV Gemini -> Groq slots (zero hardcoded models)."""
    from sniper.deep_enricher import _extract_json_object, build_provider_slots

    slots = build_provider_slots(os.environ)
    if not slots:
        return None

    payload = tender.get("payload") or tender
    slug = tender.get("slug") or payload.get("slug") or ""
    url = f"https://openittenders.com/tender/{slug}/" if slug else "https://openittenders.com/"
    raw_title = tender.get("title") or payload.get("title") or ""
    facts = {
        "title": raw_title,
        "spoken_title": _clean_spoken_title(raw_title),
        "buyer": tender.get("buyer_name") or (payload.get("buyer") or {}).get("name"),
        "region": tender.get("region") or payload.get("region"),
        "budget": _format_budget(tender),
        "spoken_budget": _format_budget_spoken(tender),
        "deadline": _format_deadline(tender),
        "spoken_deadline": _iso_date_to_words(_format_deadline(tender)),
        "summary": _clean_summary(payload.get("summary") or "", 320),
        "url": url,
    }

    prompt = (
        "You are the social media copywriter for Open IT Tenders (openittenders.com).\n"
        "Campaign goal: grab attention in the first 3 seconds and drive software, cloud, data, and AI agencies to start a 3-day free trial.\n"
        "Write a 30-40 second spoken voiceover script (65-90 words, conversational, no emojis, no markdown, strong 3-second hook + 'Open I T Tenders dot com' 3-day free trial CTA) "
        "and dedicated platform-native multi-line captions (linkedin, instagram, facebook, x, youtube_title, youtube) plus a zero-URL unified caption for this tender.\n"
        "STRICT RULES:\n"
        "- NEVER use em dashes, exclamation marks, or hype cliches. Write plain, sharp B2B English.\n"
        "- In voiceover_script: write ALL numbers, dates, and currencies as full spoken English words (e.g. 'one million pounds', 'three-day trial', 'January twenty-second'). NEVER use digits, currency codes (GBP/EUR/CAD/AUD), underscores, or procurement reference codes in voiceover_script.\n"
        "- NEVER mention tech stack, backend, APIs, scrapers, databases, AI agents, or internal tools.\n"
        "- NEVER give prescriptive Go/No-Go advice; present objective facts so agencies decide.\n"
        "- PLATFORM-SPECIFIC URL RULES:\n"
        f"  1. x: Punchy news-drop hook, multi-line, <= 260 characters, MUST include the direct URL {url}\n"
        f"  2. linkedin: Editorial B2B agency brief (buyer, budget, scope, deadline, why agencies should review), multi-line, MUST include the direct URL {url}\n"
        "  3. instagram: Scannable visual hook + bullet-free short lines + 'Link in bio' CTA + niche hashtags. STRICTLY ZERO URLs.\n"
        "  4. facebook: Clear agency opportunity post + 'Link in bio' CTA. STRICTLY ZERO URLs.\n"
        "  5. youtube_title (<= 95 chars) & youtube: Search-friendly Shorts description + 'Search Open IT Tenders or check our channel bio for the full brief and 3-day free trial' + #Shorts. STRICTLY ZERO URLs.\n"
        "  6. caption (unified fallback): Multi-line, <= 250 chars, STRICTLY ZERO URLs.\n"
        "- EVERY caption MUST be multi-lined with clean line breaks (\\n\\n).\n"
        "Return ONLY valid JSON: {\"voiceover_script\": \"...\", \"caption\": \"...\", \"captions\": {\"linkedin\": \"...\", \"instagram\": \"...\", \"facebook\": \"...\", \"x\": \"...\", \"youtube_title\": \"...\", \"youtube\": \"...\"}}.\n\n"
        f"Tender facts:\n{json.dumps(facts)}"
    )

    for provider, api_key, model in slots:
        try:
            if provider == "gemini":
                api_url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{urllib.parse.quote(model, safe='')}:generateContent?key={urllib.parse.quote(api_key, safe='')}"
                )
                body = json.dumps(
                    {
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.35, "responseMimeType": "application/json"},
                    }
                ).encode("utf-8")
                headers = {"Content-Type": "application/json"}
            else:
                api_url = "https://api.groq.com/openai/v1/chat/completions"
                body = json.dumps(
                    {
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.35,
                        "response_format": {"type": "json_object"},
                    }
                ).encode("utf-8")
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "OpenITTenders-Social/1.0",
                }
            req = urllib.request.Request(api_url, data=body, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if provider == "gemini":
                parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
                content = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
            else:
                content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            parsed = _extract_json_object(content)
            # Enforce exact tender URL on X and LinkedIn (prevents LLM URL hallucination or omission)
            caps_raw = dict(parsed.get("captions") or {})
            for url_plat in ("x", "linkedin"):
                raw_txt = str(caps_raw.get(url_plat) or "").strip()
                if raw_txt and url not in raw_txt:
                    clean_body = strip_urls(raw_txt)
                    caps_raw[url_plat] = f"{clean_body}\n\n{url}".strip()
            parsed["captions"] = caps_raw

            validated = validate_social_copy(parsed)
            vo = validated.get("voiceover_script") or ""
            uni = validated.get("caption") or ""
            yt = (validated.get("captions") or {}).get("youtube") or ""
            if (
                len(vo) < 60
                or "open i t tenders dot com" not in vo.lower()
                or not uni
                or len(uni) > 280
                or "\n" not in uni
                or not yt
                or "\n" not in yt
            ):
                continue
            return validated
        except Exception:
            continue
    return None


def generate_social_copy(tender: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Generate validated voiceover script + 4-platform captions (LLM with deterministic fallback)."""
    variant = select_social_variant(now)
    llm_result = _call_llm_for_social(tender)
    if llm_result:
        llm_result["theme"] = variant["theme"]
        return llm_result
    return _deterministic_fallback(tender, now=now)
