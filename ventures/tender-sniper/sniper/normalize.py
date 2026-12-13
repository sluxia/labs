"""Cross-source normalization layer for Tender Sniper (Unified Schema v1).

Normalizes heterogeneous official procurement feeds (EU TED English/Ireland,
UK Contracts Finder, UK Find a Tender Service, Australia AusTender, Canada CanadaBuys)
into one canonical structure with ISO-3166 alpha-2 countries, ISO-639-1 languages,
EUR-converted budget bands, unified IT categories, clean plain text,
deterministic SEO slugs, and SHA-256 content hashes.
"""

from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
import unicodedata
from typing import Any

from sniper.connectors import TenderNotice

SCHEMA_VERSION = "1.0"

# Reference FX rates to EUR for deterministic cross-border budget filtering/banding.
# Exact source currency & amount are always preserved alongside amount_eur.
FX_TO_EUR: dict[str, float] = {
    "EUR": 1.0,
    "GBP": 1.18,
    "USD": 0.93,
    "CHF": 1.06,
    "CZK": 0.040,
    "PLN": 0.23,
    "SEK": 0.088,
    "DKK": 0.134,
    "NOK": 0.085,
    "HUF": 0.0025,
    "RON": 0.20,
    "BGN": 0.51,
    "AUD": 0.61,
    "CAD": 0.68,
}

# ISO-3166 alpha-3 -> (alpha-2, English name, region)
COUNTRY_MAP: dict[str, tuple[str, str, str]] = {
    "AUT": ("AT", "Austria", "EU"),
    "BEL": ("BE", "Belgium", "EU"),
    "BGR": ("BG", "Bulgaria", "EU"),
    "HRV": ("HR", "Croatia", "EU"),
    "CYP": ("CY", "Cyprus", "EU"),
    "CZE": ("CZ", "Czechia", "EU"),
    "DNK": ("DK", "Denmark", "EU"),
    "EST": ("EE", "Estonia", "EU"),
    "FIN": ("FI", "Finland", "EU"),
    "FRA": ("FR", "France", "EU"),
    "DEU": ("DE", "Germany", "EU"),
    "GRC": ("GR", "Greece", "EU"),
    "HUN": ("HU", "Hungary", "EU"),
    "IRL": ("IE", "Ireland", "EU"),
    "ITA": ("IT", "Italy", "EU"),
    "LVA": ("LV", "Latvia", "EU"),
    "LTU": ("LT", "Lithuania", "EU"),
    "LUX": ("LU", "Luxembourg", "EU"),
    "MLT": ("MT", "Malta", "EU"),
    "NLD": ("NL", "Netherlands", "EU"),
    "POL": ("PL", "Poland", "EU"),
    "PRT": ("PT", "Portugal", "EU"),
    "ROU": ("RO", "Romania", "EU"),
    "SVK": ("SK", "Slovakia", "EU"),
    "SVN": ("SI", "Slovenia", "EU"),
    "ESP": ("ES", "Spain", "EU"),
    "SWE": ("SE", "Sweden", "EU"),
    "NOR": ("NO", "Norway", "EU"),
    "CHE": ("CH", "Switzerland", "EU"),
    "ISL": ("IS", "Iceland", "EU"),
    "GBR": ("GB", "United Kingdom", "UK"),
    "AUS": ("AU", "Australia", "AU"),
    "CAN": ("CA", "Canada", "CA"),
    "USA": ("US", "United States", "US"),
}

ALPHA2_LOOKUP: dict[str, tuple[str, str, str]] = {v[0]: v for v in COUNTRY_MAP.values()}

LANG_MAP: dict[str, str] = {
    "eng": "en",
    "deu": "de",
    "ger": "de",
    "fra": "fr",
    "fre": "fr",
    "spa": "es",
    "ita": "it",
    "nld": "nl",
    "pol": "pl",
    "ces": "cs",
    "cze": "cs",
    "slk": "sk",
    "ron": "ro",
    "hun": "hu",
    "bul": "bg",
    "hrv": "hr",
    "dan": "da",
    "fin": "fi",
    "swe": "sv",
    "ell": "el",
    "por": "pt",
    "est": "et",
    "lav": "lv",
    "lit": "lt",
    "slv": "sl",
    "gle": "ga",
    "mlt": "mt",
}

SOURCE_MAP: dict[str, str] = {
    "EU_TED": "eu_ted",
    "EU_EC_SEDIA": "eu_ec_sedia",
    "EU_OECD": "eu_oecd",
    "EU_TED_PIN": "eu_ted_pin",
    "EU_TED_UTILITIES": "eu_ted_utilities",
    "EU_DOFFIN_NO": "eu_doffin_no",
    "EU_UNGM": "eu_ungm",
    "IE_TED": "ie_ted",
    "IE_ETENDERS": "ie_etenders",
    "IE_ETENDERS_IT": "ie_etenders_it",
    "IE_TED_PIN": "ie_ted_pin",
    "IE_DATA_GOV": "ie_data_gov",
    "UK_CF": "uk_cf",
    "UK_FTS": "uk_fts",
    "UK_SCOTLAND_PCS": "uk_scotland_pcs",
    "UK_SELL2WALES": "uk_sell2wales",
    "UK_ETENDERS_NI": "uk_etenders_ni",
    "AU_AUSTENDER": "au_austender",
    "AU_VIC": "au_vic",
    "AU_ACT": "au_act",
    "AU_SA": "au_sa",
    "AU_TAS": "au_tas",
    "AU_NT": "au_nt",
    "CA_CANADABUYS": "ca_canadabuys",
    "CA_OPEN_CANADA": "ca_open_canada",
    "CA_SASKTENDERS": "ca_sasktenders",
    "CA_TORONTO": "ca_toronto",
    "CA_QUEBEC_SEAO": "ca_quebec_seao",
    "CA_ALBERTA_APC": "ca_alberta_apc",
    "US_SAM": "us_sam",
}

CATEGORY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ai-ml", re.compile(r"\b(?:ai|artificial intelligence|machine learning|llm|large language model|generative ai|nlp|computer vision|rpa|intelligent automation)\b", re.I)),
    ("cybersecurity", re.compile(r"\b(?:cybersecurity|cyber security|cyber|infosec|information security|soc|siem|mdr|mxdr|penetration test\w*|vulnerability|zero trust|identity access|iam|ransomware|firewall)\b", re.I)),
    ("cloud-infra", re.compile(r"\b(?:cloud|aws|azure|gcp|google cloud|kubernetes|vmware|devops|hosting|data cent(?:re|er)|colocation|disaster recovery|backup and recovery)\b", re.I)),
    ("web-mobile-ux", re.compile(r"\b(?:website|web design|web development|web presence|cms|content management|drupal|wordpress|mobile app\w*|ux|ui/ux|user research|accessibility audit|digital experience)\b", re.I)),
    ("managed-it", re.compile(r"\b(?:managed it|it managed|service desk|help ?desk|it support|end[- ]user compute|microsoft 365|office 365|m365|software licen[cs]\w*|enterprise licen[cs]\w*|servicenow)\b", re.I)),
    ("networking-telecom", re.compile(r"\b(?:sd-wan|network(?:ing)?\s+(?:infrastructure|upgrade|services)|wi-?fi|wireless network|voip|unified communications|contact cent(?:re|er)|telephony|sip trunk\w*|telecom\w*|dark ?fibre)\b", re.I)),
    ("crm-erp", re.compile(r"\b(?:crm|erp|sap|salesforce|dynamics|workday|hris|hcm|case management|edrms|document management|records management|curriculum management|financial management system|electronic health record|ehr|lms|learning management)\b", re.I)),
    ("data-analytics", re.compile(r"\b(?:data platform|data analytics|data warehouse|data lake|data governance|data management|business intelligence|analytics|reporting|survey data|etl|database|systems integration)\b", re.I)),
    ("gis-iot", re.compile(r"\b(?:gis|geospatial|digital twin|scada|telemetry|iot|internet of things|smart cit\w*|anpr|rfid|spatial data|mapping platform)\b", re.I)),
    ("hardware-infra", re.compile(r"\b(?:server(?:s|\s+infrastructure)|storage server\w*|laptops?|workstations?|tablets?|chromebooks?|macbook|mac ?studio|ict hardware|computer hardware|audio[- ]?visual|control room)\b", re.I)),
    ("software-dev", re.compile(r"\b(?:software|application|web|portal|platform|api|development|custom|saas|microservices)\b", re.I)),
)

HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")
NON_SLUG_RE = re.compile(r"[^a-z0-9]+")


def clean_text(raw: str, max_len: int | None = None) -> str:
    """Unescape HTML entities, strip tags, and collapse CRLF/whitespace."""
    text = html.unescape(raw or "")
    text = HTML_TAG_RE.sub(" ", text)
    text = WHITESPACE_RE.sub(" ", text).strip()
    if max_len is not None and len(text) > max_len:
        cut = text[: max_len - 1]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        text = cut.rstrip(" ,;:-") + "…"
    return text


def normalize_country(raw_country: str) -> tuple[str, str, str]:
    code = (raw_country or "").strip().upper()
    if code in COUNTRY_MAP:
        return COUNTRY_MAP[code]
    if code in ALPHA2_LOOKUP:
        return ALPHA2_LOOKUP[code]
    if code == "UK":
        return COUNTRY_MAP["GBR"]
    if code == "EU":
        return ("EU", "European Union", "EU")
    return (code[:2] if len(code) >= 2 else "XX", code or "Unknown", "OTHER")


def normalize_language(raw_lang: str) -> str:
    lang = (raw_lang or "").strip().lower()
    if len(lang) == 2:
        return lang
    return LANG_MAP.get(lang, "und")


def normalize_budget(amount: float | None, currency: str | None) -> dict[str, Any]:
    if amount is None or amount <= 1.0:
        return {"amount": None, "currency": None, "amount_eur": None, "band": "undisclosed"}
    cur = (currency or "EUR").strip().upper()
    rate = FX_TO_EUR.get(cur)
    amount_eur = round(amount * rate, 2) if rate is not None else None
    if amount_eur is None:
        band = "undisclosed"
    elif amount_eur < 25_000:
        band = "micro"
    elif amount_eur <= 250_000:
        band = "sme"
    elif amount_eur <= 2_000_000:
        band = "mid"
    else:
        band = "enterprise"
    return {
        "amount": round(float(amount), 2),
        "currency": cur,
        "amount_eur": amount_eur,
        "band": band,
    }


def classify_categories(title: str, summary: str, cpv_codes: list[str], naics_codes: list[str]) -> list[str]:
    haystack = f"{title} {summary}"
    cats = [slug for slug, pat in CATEGORY_RULES if pat.search(haystack)]
    if not cats:
        if any(c.startswith("302") for c in cpv_codes):
            cats.append("hardware-infra")
        elif any(c.startswith(("324", "325", "642")) for c in cpv_codes):
            cats.append("networking-telecom")
        elif any(c.startswith("722") for c in cpv_codes) or "541511" in naics_codes:
            cats.append("software-dev")
        elif any(c.startswith(("72", "48")) for c in cpv_codes) or any(n.startswith("5415") for n in naics_codes):
            cats.append("it-consulting")
        else:
            cats.append("it-consulting")
    return cats


def make_slug(source: str, country_code: str, title: str, external_id: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii").lower()
    words = [w for w in NON_SLUG_RE.split(ascii_title) if w][:7]
    short_hash = hashlib.sha256(f"{source}:{external_id}".encode("utf-8")).hexdigest()[:8]
    parts = [source.replace("_", "-"), country_code.lower(), *words, short_hash]
    slug = "-".join(p for p in parts if p)
    return NON_SLUG_RE.sub("-", slug).strip("-")


def compute_content_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def normalize_notice(
    notice: TenderNotice,
    fit_score: int,
    score_reasons: list[str],
    today: datetime.date | None = None,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Convert a raw connector TenderNotice into a validated UnifiedTenderV1 dict."""
    today = today or datetime.date.today()
    now_iso = now_iso or datetime.datetime.now(datetime.timezone.utc).isoformat()

    source = SOURCE_MAP.get(notice.source, notice.source.lower())
    uid = f"{source}:{notice.external_id}"
    title = clean_text(notice.title, max_len=240)
    summary = clean_text(notice.summary, max_len=600)
    buyer_name = clean_text(notice.buyer_name, max_len=160)
    country_code, country_name, region = normalize_country(notice.country)
    language = normalize_language(notice.raw_language)
    budget = normalize_budget(notice.estimated_value, notice.currency)

    # Split CPV vs NAICS cleanly
    cpv_codes = sorted({c for c in notice.cpv_codes if len(c) == 8 and c.isdigit()})
    naics_codes = sorted({c for c in notice.cpv_codes if len(c) == 6 and c.isdigit()})
    allowed_cats = {slug for slug, _ in CATEGORY_RULES} | {"it-consulting"}
    override_cats = [c for c in (notice.categories_override or []) if c in allowed_cats]
    categories = override_cats if override_cats else classify_categories(title, summary, cpv_codes, naics_codes)

    days_remaining: int | None = None
    status = "unknown"
    if notice.deadline_date:
        try:
            dl = datetime.date.fromisoformat(notice.deadline_date)
            days_remaining = (dl - today).days
            if days_remaining < 0:
                status = "expired"
            elif days_remaining <= 10:
                status = "closing_soon"
            else:
                status = "open"
        except ValueError:
            status = "unknown"
    else:
        status = "open"

    verdict = "STRONG_GO" if fit_score >= 75 else ("REVIEW" if fit_score >= 50 else "SKIP")
    slug = make_slug(source, country_code, title, notice.external_id)

    core_for_hash = {
        "title": title,
        "summary": summary,
        "deadline_at": notice.deadline_date,
        "budget": budget,
        "cpv_codes": cpv_codes,
        "naics_codes": naics_codes,
        "portal_url": notice.source_url,
    }
    content_hash = compute_content_hash(core_for_hash)

    return {
        "schema_version": SCHEMA_VERSION,
        "uid": uid,
        "slug": slug,
        "source": source,
        "external_id": notice.external_id,
        "status": status,
        "content_hash": content_hash,
        "title": title,
        "summary": summary,
        "language": language,
        "country_code": country_code,
        "country_name": country_name,
        "region": region,
        "buyer": {
            "name": buyer_name,
            "country_code": country_code,
        },
        "portal_url": notice.source_url,
        "published_at": notice.published_date,
        "deadline_at": notice.deadline_date,
        "days_remaining": days_remaining,
        "budget": budget,
        "taxonomy": {
            "cpv_codes": cpv_codes,
            "naics_codes": naics_codes,
            "categories": categories,
        },
        "fit_score": fit_score,
        "verdict": verdict,
        "score_reasons": score_reasons,
        "first_seen_at": now_iso,
        "last_seen_at": now_iso,
    }
