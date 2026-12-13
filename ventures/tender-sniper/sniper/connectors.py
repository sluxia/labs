"""Official public procurement API connectors for Tender Sniper.

Uses only Python standard library HTTP/JSON clients against official open government APIs:
- EU TED Search API v3 (keyless)
- UK Contracts Finder OCDS API (keyless)
- US SAM.gov Opportunities API v2 (optional; requires SAM_API_KEY)
"""

from __future__ import annotations

import datetime
import json
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

USER_AGENT = "SluxiaTenderSniper/0.1 (+https://github.com/sluxia/labs)"

IT_KEYWORDS = (
    "software",
    "artificial intelligence",
    "machine learning",
    "generative ai",
    "ai platform",
    "ai solution",
    "cloud",
    "saas",
    "web application",
    "digital platform",
    "data platform",
    "cybersecurity",
    "cyber security",
    "devops",
    "api",
    "crm",
    "erp",
    "analytics",
    "ict",
    "it services",
    "software development",
    "servicenow",
)

IT_KEYWORD_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(k) for k in IT_KEYWORDS) + r")\b",
    re.IGNORECASE,
)


@dataclass(slots=True)
class TenderNotice:
    source: str
    external_id: str
    title: str
    buyer_name: str
    country: str
    published_date: str
    deadline_date: str | None
    estimated_value: float | None
    currency: str | None
    cpv_codes: list[str]
    summary: str
    source_url: str
    raw_language: str


def _pick_multilang(value: Any, preferred: tuple[str, ...] = ("eng", "en", "deu", "fra", "spa", "ces")) -> tuple[str, str]:
    """Extract a readable string and language code from TED multilingual fields."""
    if value is None:
        return "", "und"
    if isinstance(value, str):
        return value.strip(), "und"
    if isinstance(value, list):
        for item in value:
            text, lang = _pick_multilang(item, preferred)
            if text:
                return text, lang
        return "", "und"
    if isinstance(value, dict):
        for lang in preferred:
            if lang in value:
                val = value[lang]
                text = " ".join(str(x).strip() for x in val) if isinstance(val, list) else str(val).strip()
                if text:
                    return text, lang
        for lang, val in value.items():
            text = " ".join(str(x).strip() for x in val) if isinstance(val, list) else str(val).strip()
            if text:
                return text, str(lang)
    return "", "und"


def _normalize_iso_date(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, list):
        dates = [d for d in (_normalize_iso_date(x) for x in raw) if d]
        return sorted(dates)[-1] if dates else None
    text = str(raw).strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    return None


def _parse_float(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, list):
        nums = [n for n in (_parse_float(x) for x in raw) if n is not None]
        return max(nums) if nums else None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def fetch_eu_ted(days_back: int = 14, limit: int = 25, timeout: int = 25) -> list[TenderNotice]:
    """Fetch open EU IT/Software contract notices from official TED Search API v3."""
    today = datetime.date.today()
    since_str = (today - datetime.timedelta(days=days_back)).strftime("%Y%m%d")
    query = (
        f"(classification-cpv=72000000 OR classification-cpv=48000000) "
        f"AND publication-date>={since_str} AND notice-type=cn-standard"
    )
    payload = {
        "query": query,
        "fields": [
            "publication-number",
            "notice-title",
            "buyer-name",
            "buyer-country",
            "publication-date",
            "deadline-receipt-tender-date-lot",
            "estimated-value-glo",
            "estimated-value-cur-glo",
            "classification-cpv",
            "description-glo",
        ],
        "limit": limit,
        "scope": "ACTIVE",
    }
    req = urllib.request.Request(
        "https://api.ted.europa.eu/v3/notices/search",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    notices: list[TenderNotice] = []
    for item in data.get("notices", []):
        pub_num = str(item.get("publication-number") or "").strip()
        if not pub_num:
            continue
        title, title_lang = _pick_multilang(item.get("notice-title"))
        buyer, _ = _pick_multilang(item.get("buyer-name"))
        desc, _ = _pick_multilang(item.get("description-glo"))
        countries = item.get("buyer-country") or []
        country = str(countries[0]) if isinstance(countries, list) and countries else str(countries or "EU")
        cpvs_raw = item.get("classification-cpv") or []
        cpvs = sorted({str(c) for c in (cpvs_raw if isinstance(cpvs_raw, list) else [cpvs_raw]) if c})
        pub_date = _normalize_iso_date(item.get("publication-date")) or today.isoformat()
        deadline = _normalize_iso_date(item.get("deadline-receipt-tender-date-lot"))
        est_val = _parse_float(item.get("estimated-value-glo"))
        cur_raw = item.get("estimated-value-cur-glo")
        currency = str(cur_raw[0]) if isinstance(cur_raw, list) and cur_raw else (str(cur_raw) if cur_raw else None)

        notices.append(
            TenderNotice(
                source="EU_TED",
                external_id=pub_num,
                title=title or f"EU Tender {pub_num}",
                buyer_name=buyer or "EU Public Buyer",
                country=country,
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=est_val,
                currency=currency or ("EUR" if est_val is not None else None),
                cpv_codes=cpvs,
                summary=(desc or title)[:1200],
                source_url=f"https://ted.europa.eu/en/notice/-/detail/{pub_num}",
                raw_language=title_lang,
            )
        )
    return notices


def fetch_uk_contracts_finder(days_back: int = 14, limit: int = 25, timeout: int = 25) -> list[TenderNotice]:
    """Fetch open UK digital/IT tenders from Contracts Finder OCDS API."""
    today = datetime.date.today()
    published_from = (today - datetime.timedelta(days=days_back)).isoformat() + "T00:00:00Z"
    params = urllib.parse.urlencode(
        {
            "stages": "tender",
            "publishedFrom": published_from,
            "size": min(max(limit * 3, 25), 100),
        }
    )
    url = f"https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?{params}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    notices: list[TenderNotice] = []
    for rel in data.get("releases", []):
        tender = rel.get("tender") or {}
        ocid = str(rel.get("ocid") or tender.get("id") or "").strip()
        if not ocid:
            continue
        title = str(tender.get("title") or "").strip()
        desc = str(tender.get("description") or "").strip()
        cpvs: list[str] = []
        for item in tender.get("items") or []:
            cls = item.get("classification") or {}
            if cls.get("id"):
                cpvs.append(str(cls["id"]))
        cls_main = tender.get("classification") or {}
        if cls_main.get("id"):
            cpvs.append(str(cls_main["id"]))
        cpvs = sorted(set(cpvs))

        haystack = f"{title} {desc}"
        is_it_cpv = any(c.startswith(("72", "48")) for c in cpvs)
        is_it_kw = bool(IT_KEYWORD_RE.search(haystack))
        if not (is_it_cpv or is_it_kw):
            continue

        buyer = (rel.get("buyer") or {}).get("name") or "UK Public Buyer"
        pub_date = _normalize_iso_date(rel.get("date")) or today.isoformat()
        deadline = _normalize_iso_date((tender.get("tenderPeriod") or {}).get("endDate"))
        val_obj = tender.get("value") or {}
        est_val = _parse_float(val_obj.get("amount"))
        currency = str(val_obj.get("currency") or "GBP") if est_val is not None else None
        notice_id = str(tender.get("id") or ocid)
        source_url = f"https://www.contractsfinder.service.gov.uk/Notice/{urllib.parse.quote(notice_id)}"

        notices.append(
            TenderNotice(
                source="UK_CF",
                external_id=ocid,
                title=title or f"UK Tender {ocid}",
                buyer_name=str(buyer),
                country="GBR",
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=est_val,
                currency=currency,
                cpv_codes=cpvs,
                summary=(desc or title)[:1200],
                source_url=source_url,
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break
    return notices


def fetch_us_sam_gov(days_back: int = 14, limit: int = 25, timeout: int = 25) -> list[TenderNotice]:
    """Fetch open US federal IT/Software RFPs from SAM.gov (requires SAM_API_KEY)."""
    api_key = os.environ.get("SAM_API_KEY", "").strip()
    if not api_key:
        return []
    today = datetime.date.today()
    posted_from = (today - datetime.timedelta(days=days_back)).strftime("%m/%d/%Y")
    posted_to = today.strftime("%m/%d/%Y")
    params = urllib.parse.urlencode(
        {
            "api_key": api_key,
            "postedFrom": posted_from,
            "postedTo": posted_to,
            "ncode": "541511",
            "limit": limit,
        }
    )
    url = f"https://api.sam.gov/opportunities/v2/search?{params}"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    notices: list[TenderNotice] = []
    for opp in data.get("opportunitiesData", []):
        notice_id = str(opp.get("noticeId") or "").strip()
        if not notice_id:
            continue
        title = str(opp.get("title") or "").strip()
        buyer = str(opp.get("fullParentPathName") or opp.get("organizationType") or "US Federal Agency")
        pub_date = _normalize_iso_date(opp.get("postedDate")) or today.isoformat()
        deadline = _normalize_iso_date(opp.get("responseDeadLine"))
        ui_link = str(opp.get("uiLink") or f"https://sam.gov/opp/{notice_id}/view")
        notices.append(
            TenderNotice(
                source="US_SAM",
                external_id=notice_id,
                title=title or f"US SAM Opportunity {notice_id}",
                buyer_name=buyer,
                country="USA",
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=None,
                currency=None,
                cpv_codes=[str(opp.get("naicsCode") or "541511")],
                summary=str(opp.get("description") or title)[:600],
                source_url=ui_link,
                raw_language="eng",
            )
        )
    return notices
