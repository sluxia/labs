"""Generate OpSec-safe voiceover scripts and 4-platform captions for Open IT Tenders."""

from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any

# Forbidden internal/stack terms per Agents.md OpSec rule
OPSEC_FORBIDDEN_RE = re.compile(
    r"\b(astro|github pages|github\.io|sqlite|python|node\.?js|cloudflare|d1|wrangler|"
    r"mcp|webhook|webhooks|ocds|unifiedtenderv1|uk_fts|uk_cf|eu_ted|au_austender|"
    r"ca_canadabuys|scraper|scrapers|github actions|claude code|cursor|codex|antigravity|"
    r"go/no-go|go-no-go)\b",
    re.IGNORECASE,
)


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


def _clean_spoken_title(title: str) -> str:
    """Strip underscores and noisy procurement reference codes from titles for spoken voiceover."""
    t = (title or "").replace("_", " ").strip()
    # Strip country-city prefix like "GB-Middlesbrough: " or "UK-London: "
    t = re.sub(r"^[A-Z]{2}-[A-Za-z\s]{2,28}:\s*", "", t)
    # Strip leading procurement ref codes like "CPT 26 25 - ", "CPT-26-25 ", "9F008-260063 - ", "TII517 - "
    t = re.sub(r"^(?:[A-Z]{1,6}[-/\s]?\d[\w/-]*|\d[\w/-]{3,})\s*(?:[-:/–—]\s*|\s+)", "", t)
    # Collapse repeated whitespace/dashes
    t = re.sub(r"\s*[-–—]{2,}\s*", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" -:;")
    return t or "Public Sector IT Opportunity"


def normalize_voiceover_for_speech(text: str) -> str:
    """Deterministically convert underscores, currencies, ISO dates, and digits into natural spoken words."""
    s = (text or "").replace("_", " ")
    s = s.replace("openittenders.com", "Open I T Tenders dot com")
    s = re.sub(r"\bOpen IT Tenders\b", "Open I T Tenders", s, flags=re.IGNORECASE)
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
        return "Undisclosed budget"
    try:
        val = float(amount)
        if val >= 1_000_000:
            return f"{currency} {val / 1_000_000:.1f}M".strip()
        if val >= 1_000:
            return f"{currency} {round(val / 1_000):,}k".strip()
        return f"{currency} {round(val):,}".strip()
    except Exception:
        return "Undisclosed budget"


def _format_deadline(tender: dict[str, Any]) -> str:
    dl = (tender.get("deadline_at") or (tender.get("payload") or {}).get("deadline_at") or "").strip()
    if not dl:
        return "Open deadline"
    return dl[:10]


def _clean_summary(text: str, max_chars: int = 220) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars].rsplit(" ", 1)[0].rstrip(",;:-")
    return f"{cut}..."


def validate_social_copy(bundle: dict[str, Any]) -> dict[str, Any]:
    """Validate OpSec compliance and platform length constraints."""
    script = str(bundle.get("voiceover_script") or "").strip()
    captions = dict(bundle.get("captions") or {})
    for field_name, val in [("voiceover_script", script), *[(f"captions.{k}", str(v)) for k, v in captions.items()]]:
        match = OPSEC_FORBIDDEN_RE.search(val)
        if match:
            raise ValueError(f"OpSec violation in {field_name}: forbidden term '{match.group(0)}'")

    x_cap = str(captions.get("x") or "").strip()
    if len(x_cap) > 280:
        # Trim cleanly at word boundary while preserving URL if present
        captions["x"] = _clean_summary(x_cap, 277)

    return {
        "voiceover_script": normalize_voiceover_for_speech(script),
        "captions": {
            "linkedin": str(captions.get("linkedin") or "").strip(),
            "instagram": str(captions.get("instagram") or "").strip(),
            "facebook": str(captions.get("facebook") or "").strip(),
            "x": str(captions.get("x") or "").strip(),
        },
    }


def _deterministic_fallback(tender: dict[str, Any]) -> dict[str, Any]:
    payload = tender.get("payload") or tender
    slug = tender.get("slug") or payload.get("slug") or ""
    url = f"https://openittenders.com/tender/{slug}/" if slug else "https://openittenders.com/"
    title = (tender.get("title") or payload.get("title") or "Public Sector IT Opportunity").strip()
    spoken_title = _clean_spoken_title(title)
    buyer = (tender.get("buyer_name") or (payload.get("buyer") or {}).get("name") or "Public Buyer").strip()
    region = (tender.get("region") or payload.get("region") or "Public Sector").strip()
    spoken_region = _REGION_SPOKEN.get(region.upper(), region)
    budget_str = _format_budget(tender)
    spoken_budget = _format_budget_spoken(tender)
    deadline_str = _format_deadline(tender)
    spoken_deadline = _iso_date_to_words(deadline_str)
    summary = _clean_summary(payload.get("summary") or "", 180)

    budget_phrase = f"a {spoken_budget} contract" if spoken_budget else "a new public sector contract"
    deadline_phrase = f", with bids due {spoken_deadline}" if spoken_deadline else ""
    voiceover = (
        f"Stop scrolling if your agency builds software or cloud systems. "
        f"{buyer} in {spoken_region} just opened {budget_phrase} for {spoken_title}{deadline_phrase}. "
        f"{summary} "
        f"Start your free three-day trial at Open I T Tenders to get matched public-sector briefs delivered daily."
    )
    voiceover = normalize_voiceover_for_speech(voiceover)

    linkedin = (
        f"{budget_str} {region} Public-Sector IT Opportunity: {title}\n\n"
        f"Buyer: {buyer}\n"
        f"Estimated Value: {budget_str}\n"
        f"Deadline: {deadline_str}\n\n"
        f"{summary}\n\n"
        f"View the full brief & start a 3-day free trial for daily matched tenders: {url}\n\n"
        f"#PublicSectorIT #GovTech #ITTenders #SoftwareAgencies"
    )

    instagram = (
        f"{budget_str} {region} IT tender just dropped: {title} (due {deadline_str}).\n\n"
        f"Buyer: {buyer}. {summary}\n\n"
        f"Get daily matched tender alerts — start your 3-day free trial at openittenders.com (link in bio).\n\n"
        f"#OpenITTenders #GovTech #PublicSectorIT #SoftwareAgency #TechTenders"
    )

    facebook = (
        f"{budget_str} {region} IT Tender: {title}\n"
        f"Buyer: {buyer} | Deadline: {deadline_str}\n\n"
        f"{summary}\n\n"
        f"Read the structured brief and sign up for daily matched alerts (3-day free trial): {url}"
    )

    x_base = f"{budget_str} {region} IT tender: {title[:80]} — {buyer[:40]} (due {deadline_str}). Get daily matched alerts: {url}"
    x = x_base if len(x_base) <= 280 else f"{x_base[:245].rsplit(' ', 1)[0]}... {url}"[:280]

    return validate_social_copy(
        {
            "voiceover_script": voiceover,
            "captions": {
                "linkedin": linkedin,
                "instagram": instagram,
                "facebook": facebook,
                "x": x,
            },
        }
    )


def _call_llm_for_social(tender: dict[str, Any]) -> dict[str, Any] | None:
    model = os.environ.get("SOCIAL_LLM_MODEL", "").strip()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    api_url = os.environ.get("LLM_API_URL", "").strip() or "https://models.inference.ai.azure.com/chat/completions"
    api_key = os.environ.get("LLM_API_KEY", "").strip() or token
    if not api_key or not model:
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
        "Campaign goal: grab attention in the first 3 seconds and drive software/cloud/AI agencies to sign up for the 3-day free trial.\n"
        "Write a 30-40 second spoken voiceover script (65-90 words, conversational, no emojis, no markdown, strong 3-second hook + signup CTA) "
        "and 4 platform captions (linkedin, instagram, facebook, x) for this tender.\n"
        "STRICT RULES:\n"
        "- In voiceover_script: write ALL numbers, dates, and currencies as full spoken English words (e.g. 'one million pounds', 'three-day trial', 'January twenty-second'). NEVER use digits, currency codes (GBP/EUR/CAD/AUD), underscores, or procurement reference codes in voiceover_script.\n"
        "- NEVER mention tech stack, backend, APIs, scrapers, databases, AI agents, or internal tools.\n"
        "- NEVER give prescriptive Go/No-Go advice; present objective facts so agencies decide.\n"
        "- X caption MUST be <= 280 characters and include the URL.\n"
        "- LinkedIn & Facebook captions must include the URL and a clear signup CTA.\n"
        "Return ONLY valid JSON: {\"voiceover_script\": \"...\", \"captions\": {\"linkedin\": \"...\", \"instagram\": \"...\", \"facebook\": \"...\", \"x\": \"...\"}}.\n\n"
        f"Tender facts:\n{json.dumps(facts)}"
    )

    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.4,
            "response_format": {"type": "json_object"},
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        api_url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return validate_social_copy(parsed)
    except Exception:
        return None


def generate_social_copy(tender: dict[str, Any]) -> dict[str, Any]:
    """Generate validated voiceover script + 4-platform captions (LLM with deterministic fallback)."""
    llm_result = _call_llm_for_social(tender)
    if llm_result:
        return llm_result
    return _deterministic_fallback(tender)
