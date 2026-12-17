"""Official public procurement API connectors for Tender Sniper.

Uses only Python standard library HTTP/JSON/CSV/XML clients against official open government feeds:
- EU TED Search API v3 (keyless; Phase 1 English-only & dedicated Ireland filter)
- Ireland eTenders public search portal (keyless HTML parser)
- UK Find a Tender Service (FTS) OCDS API v1.0 (keyless)
- UK Contracts Finder OCDS API (keyless)
- Australia AusTender Public RSS feed + Current ATM List + detail pages (keyless)
- Canada CanadaBuys Open Tender CSV feed (keyless)
- US SAM.gov Opportunities API v2 (optional; disabled in Phase 1 default runs)
"""

from __future__ import annotations

import csv
import datetime
import email.utils
import html
import io
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Iterator

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER_USER_AGENT = USER_AGENT
_PROXY_CURSOR = 0


def _build_browser_headers(accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return a realistic browser HTTP header set for external portal requests."""
    headers = {
        "User-Agent": BROWSER_USER_AGENT,
        "Accept": accept,
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
    }
    if extra:
        headers.update(extra)
    return headers


def _get_proxy_pool() -> list[str]:
    """Return optional comma/newline-separated proxy URLs from TENDER_SNIPER_PROXIES."""
    raw = os.environ.get("TENDER_SNIPER_PROXIES", "").strip()
    if not raw:
        return []
    return [p.strip() for p in re.split(r"[\s,;]+", raw) if p.strip()]


def _urlopen_resilient(req: urllib.request.Request, timeout: int = 25):
    """Open URL directly, or rotate through TENDER_SNIPER_PROXIES on 403/429/503 when configured."""
    global _PROXY_CURSOR
    proxies = _get_proxy_pool()
    if not proxies:
        return urllib.request.urlopen(req, timeout=timeout)

    last_exc: Exception | None = None
    attempts = min(len(proxies), 4)
    for _ in range(attempts):
        proxy_url = proxies[_PROXY_CURSOR % len(proxies)]
        _PROXY_CURSOR += 1
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
        )
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (403, 429, 503):
                continue
            raise
        except urllib.error.URLError as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc
    return urllib.request.urlopen(req, timeout=timeout)
TED_SEARCH_API_URL = "https://api.ted.europa.eu/v3/notices/search"
IE_ETENDERS_SEARCH_URL = "https://www.etenders.gov.ie/epps/quickSearchAction.do?searchType=cftFTS"
UK_FTS_API_BASE = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
UK_FTS_KEEP_TAGS = frozenset({"tender", "tenderUpdate", "tenderAmendment"})
UK_FTS_DROP_TAGS = frozenset({"tenderCancellation"})
AU_AUSTENDER_RSS_URL = "https://www.tenders.gov.au/public_data/rss/rss.xml"
AU_AUSTENDER_ATM_LIST_URL = "https://www.tenders.gov.au/atm"
CA_CANADABUYS_CSV_URL = "https://canadabuys.canada.ca/opendata/pub/openTenderNotice-ouvertAvisAppelOffres.csv"
CPV_CHECK_DIGIT_RE = re.compile(r"^(\d{8})-\d$")
ENGLISH_LANG_CODES = frozenset({"eng", "en"})
IRELAND_COUNTRY_CODES = frozenset({"IRL", "IE"})
INACTIVE_TENDER_STATUSES = frozenset({"cancelled", "unsuccessful", "withdrawn", "complete", "closed", "expired", "awarded"})

IT_KEYWORDS = (
    # Core software & apps
    "software",
    "software development",
    "application development",
    "web application",
    "mobile app",
    "mobile application",
    "saas",
    "api",
    "microservices",
    "digital platform",
    "digital service",
    "digital services",
    "digital transformation",
    "content management system",
    "cms",
    "drupal",
    "wordpress",
    "website design",
    "website development",
    "web development",
    "web portal",
    "ux design",
    "user research",
    "accessibility audit",
    # AI & automation
    "artificial intelligence",
    "machine learning",
    "generative ai",
    "large language model",
    "llm",
    "ai platform",
    "ai solution",
    "intelligent automation",
    "rpa",
    "robotic process automation",
    "computer vision",
    # Cloud & infrastructure
    "cloud",
    "aws",
    "azure",
    "google cloud",
    "kubernetes",
    "vmware",
    "devops",
    "hosting",
    "data centre",
    "data center",
    "colocation",
    "backup and recovery",
    "disaster recovery",
    # Managed IT & licensing
    "managed it",
    "it managed",
    "it services",
    "it support",
    "service desk",
    "helpdesk",
    "help desk",
    "end user compute",
    "microsoft 365",
    "office 365",
    "dynamics 365",
    "servicenow",
    "software licensing",
    "software license",
    "software licences",
    "enterprise licensing",
    # Networking & telecom
    "sd-wan",
    "wan",
    "lan",
    "wi-fi",
    "wifi",
    "wireless network",
    "network infrastructure",
    "network upgrade",
    "firewall",
    "voip",
    "unified communications",
    "contact centre",
    "contact center",
    "telephony",
    "sip trunking",
    # Cybersecurity
    "cybersecurity",
    "cyber security",
    "information security",
    "infosec",
    "soc",
    "siem",
    "mdr",
    "mxdr",
    "penetration testing",
    "vulnerability management",
    "zero trust",
    "identity access",
    "iam",
    "pam",
    "ransomware",
    # Data & analytics
    "data platform",
    "data analytics",
    "data warehouse",
    "data lake",
    "data governance",
    "data management",
    "business intelligence",
    "analytics",
    "database",
    "systems integration",
    "etl",
    # Enterprise platforms (CRM / ERP / sector SaaS)
    "crm",
    "erp",
    "sap",
    "oracle",
    "salesforce",
    "workday",
    "hris",
    "hcm",
    "case management system",
    "document management",
    "edrms",
    "records management system",
    "electronic health record",
    "learning management system",
    "financial management system",
    "asset management system",
    # GIS / IoT / smart tech
    "gis",
    "geospatial",
    "digital twin",
    "scada",
    "telemetry",
    "iot",
    "smart city",
    "anpr",
    "rfid",
    # Hardware & AV
    "server infrastructure",
    "storage servers",
    "laptops",
    "workstations",
    "tablets",
    "chromebooks",
    "audio visual",
    "control room",
    "ict",
    # IT consulting & staffing
    "it consulting",
    "it consultancy",
    "enterprise architecture",
    "solution architect",
    "software architect",
    "programmer analyst",
    "qa testing",
    "quality assurance testing",
    "tbips",
    "sbips",
)

IT_KEYWORD_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(k) for k in IT_KEYWORDS) + r")\b",
    re.IGNORECASE,
)

AU_IT_KEYWORDS = (
    "cyber",
    "ict",
    "digital",
    "software",
    "cloud",
    "data",
    "analytics",
    "network",
    "application",
    "applications",
    "platform",
    "erp",
    "crm",
    "ai",
    "automation",
    "information technology",
    "saas",
    "devops",
    "technology",
    "it support",
    "it security",
    "information security",
    "it system",
    "it systems",
    "information system",
    "information systems",
    "systems integration",
    "managed it",
)

AU_IT_KEYWORD_RE = re.compile(
    r"(?:\b(?:" + "|".join(re.escape(k) for k in AU_IT_KEYWORDS) + r")\b|(?-i:\bIT\b))",
    re.IGNORECASE,
)
AU_TITLE_ATM_ID_RE = re.compile(r"^([A-Z0-9][A-Z0-9._/\-]{1,40}):\s+(.+)$")
AU_LINK_GUID_RE = re.compile(r"/Atm/Show/([^/?#]+)", re.IGNORECASE)
AU_DATE_RE = re.compile(r"\b(\d{1,2})-([A-Za-z]{3})-(\d{4})\b")
IE_ETENDERS_RESOURCE_ID_RE = re.compile(r"prepareViewCfTWS\.do\?[^\"'<>]*\bresourceId=(\d+)", re.IGNORECASE)
IE_ETENDERS_PAGE_NUM_RE = re.compile(r"-p=(\d+)", re.IGNORECASE)
IE_ETENDERS_JAVA_DATE_RE = re.compile(
    r"\b[A-Za-z]{3}\s+([A-Za-z]{3})\s+(\d{1,2})\s+\d{2}:\d{2}:\d{2}\s+[A-Za-z0-9+:-]+\s+(\d{4})\b"
)
IE_ETENDERS_DMY_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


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
    categories_override: list[str] | None = None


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
    if isinstance(raw, str):
        cleaned = raw.strip().replace(",", "")
        for prefix in ("AUD", "CAD", "EUR", "GBP", "USD", "$", "€", "£"):
            if cleaned.upper().startswith(prefix):
                cleaned = cleaned[len(prefix) :].strip()
        if not cleaned:
            return None
        raw = cleaned
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _is_expired_deadline(deadline: str | None, ref_today: datetime.date) -> bool:
    """Return True if deadline is a valid ISO date strictly before ref_today."""
    if not deadline:
        return False
    try:
        return datetime.date.fromisoformat(deadline) < ref_today
    except ValueError:
        return False


def _extract_ocds_classifications(tender: dict[str, Any]) -> list[str]:
    """Collect cleaned classification codes (CPV/UNSPSC) from an OCDS tender object."""
    codes: set[str] = set()
    cls_main = tender.get("classification") or {}
    if isinstance(cls_main, dict):
        cleaned = _clean_cpv_code(cls_main.get("id"))
        if cleaned:
            codes.add(cleaned)
    for add_cls in tender.get("additionalClassifications") or []:
        if isinstance(add_cls, dict):
            cleaned = _clean_cpv_code(add_cls.get("id"))
            if cleaned:
                codes.add(cleaned)
    for item in tender.get("items") or []:
        if not isinstance(item, dict):
            continue
        cls_item = item.get("classification") or {}
        if isinstance(cls_item, dict):
            cleaned = _clean_cpv_code(cls_item.get("id"))
            if cleaned:
                codes.add(cleaned)
        for add_cls in item.get("additionalClassifications") or []:
            if isinstance(add_cls, dict):
                cleaned = _clean_cpv_code(add_cls.get("id"))
                if cleaned:
                    codes.add(cleaned)
    return sorted(codes)


def _iter_decoded_lines(resp: Any) -> Iterator[str]:
    """Stream UTF-8 lines from an HTTP response (stripping any leading BOM)."""
    first = True
    if hasattr(resp, "__iter__"):
        for raw_line in resp:
            text = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else str(raw_line)
            if first:
                text = text.lstrip("\ufeff")
                first = False
            yield text
        return
    raw = resp.read()
    text = raw.decode("utf-8-sig", errors="replace") if isinstance(raw, bytes) else str(raw).lstrip("\ufeff")
    yield from io.StringIO(text)


def _csv_first(row: dict[str, Any], keys: tuple[str, ...]) -> str:
    """Return the first non-empty stripped value from row matching any key in keys."""
    for key in keys:
        val = row.get(key)
        if val is not None:
            text = str(val).strip()
            if text:
                return text
    return ""


def _split_codes(raw: str) -> list[str]:
    """Split comma/semicolon/whitespace-separated taxonomy codes (UNSPSC/GSIN)."""
    if not raw:
        return []
    out: list[str] = []
    for token in re.split(r"[,;\s|]+", raw):
        cleaned = token.strip().lstrip("*")
        if cleaned:
            out.append(cleaned)
    return out


def _truncate_words(text: str, max_len: int = 1200) -> str:
    """Truncate text cleanly at a word boundary without chopping mid-word."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[: max_len - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-") + "…"


def _clean_cpv_code(raw: Any) -> str | None:
    if raw is None:
        return None
    code = str(raw).strip()
    if not code:
        return None
    match = CPV_CHECK_DIGIT_RE.match(code)
    if match:
        return match.group(1)
    return code


def _parse_retry_after(header_value: str | None, default_wait: float) -> float:
    if not header_value:
        return default_wait
    try:
        return min(max(float(header_value.strip()), 0.0), 30.0)
    except (TypeError, ValueError):
        return default_wait


def _fetch_json_with_retry(
    url: str,
    timeout: int = 25,
    max_retries: int = 3,
    base_backoff: float = 1.0,
) -> dict[str, Any]:
    """GET JSON from an official API with polite Retry-After / exponential backoff on 429/503."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    attempt = 0
    while True:
        try:
            with _urlopen_resilient(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt < max_retries:
                retry_header = exc.headers.get("Retry-After") if exc.headers else None
                wait = _parse_retry_after(retry_header, min(base_backoff * (2**attempt), 30.0))
                if wait > 0:
                    time.sleep(wait)
                attempt += 1
                continue
            raise


def _post_json_with_retry(
    url: str,
    payload: dict[str, Any],
    timeout: int = 25,
    max_retries: int = 3,
    base_backoff: float = 1.0,
) -> dict[str, Any]:
    """POST JSON to an official API with polite Retry-After / exponential backoff on 429/503."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    attempt = 0
    while True:
        try:
            with _urlopen_resilient(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt < max_retries:
                retry_header = exc.headers.get("Retry-After") if exc.headers else None
                wait = _parse_retry_after(retry_header, min(base_backoff * (2**attempt), 30.0))
                if wait > 0:
                    time.sleep(wait)
                attempt += 1
                continue
            raise


def _parse_release_timestamp(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc).isoformat()
    except ValueError:
        return text


def _extract_fts_notice_url(rel: dict[str, Any], tender: dict[str, Any], ocid: str) -> str:
    fallback_doc_url: str | None = None
    for doc in tender.get("documents") or []:
        if not isinstance(doc, dict):
            continue
        raw_url = str(doc.get("url") or "").strip()
        if not raw_url.startswith(("http://", "https://")):
            continue
        if "find-tender.service.gov.uk/Notice/" in raw_url:
            return raw_url
        if fallback_doc_url is None:
            fallback_doc_url = raw_url
    if fallback_doc_url:
        return fallback_doc_url
    notice_id = str(tender.get("id") or rel.get("id") or ocid).strip()
    return f"https://www.find-tender.service.gov.uk/Notice/{urllib.parse.quote(notice_id)}"


def _extract_fts_buyer_name(rel: dict[str, Any]) -> str:
    buyer = (rel.get("buyer") or {}).get("name")
    if buyer and str(buyer).strip():
        return str(buyer).strip()
    for party in rel.get("parties") or []:
        if not isinstance(party, dict):
            continue
        roles = party.get("roles") or []
        if "buyer" in roles and party.get("name") and str(party["name"]).strip():
            return str(party["name"]).strip()
    return "UK Public Buyer"


def _extract_ted_notice_languages(item: dict[str, Any]) -> set[str]:
    """Extract normalized lowercase notice-level language codes if present in a TED item."""
    langs: set[str] = set()
    for field in ("notice-language", "official-language", "language"):
        raw = item.get(field)
        if isinstance(raw, list):
            for val in raw:
                if val:
                    langs.add(str(val).strip().lower())
        elif raw:
            langs.add(str(raw).strip().lower())
    return langs


def fetch_eu_ted(
    days_back: int = 60,
    limit: int = 120,
    timeout: int = 25,
    max_pages: int = 4,
    page_cooldown: float = 0.35,
    today: datetime.date | None = None,
    buyer_country: str | None = None,
) -> list[TenderNotice]:
    """Fetch open English-language EU & Ireland IT/Software notices from official TED Search API v3.

    Uses TED v3 ITERATION cursor pagination (`paginationMode: "ITERATION"`, up to `max_pages`
    pages of 250 notices each) with polite cooldown and 429/503 retry.
    Phase 1 lock: keeps only notices with an English title/notice language (eng/en)
    or Ireland (IE/IRL) notices with English text; skips non-English-only notices.
    """
    ref_today = today or datetime.date.today()
    since_str = (ref_today - datetime.timedelta(days=days_back)).strftime("%Y%m%d")
    query = (
        f"(classification-cpv=72* OR classification-cpv=48*) "
        f"AND publication-date>={since_str} AND notice-type=cn-standard "
        f"AND official-language=ENG"
    )
    if buyer_country and buyer_country.strip():
        query += f" AND buyer-country={buyer_country.strip().upper()}"

    base_payload: dict[str, Any] = {
        "query": query,
        "fields": [
            "publication-number",
            "notice-title",
            "title-proc",
            "official-language",
            "buyer-name",
            "buyer-country",
            "publication-date",
            "deadline-receipt-tender-date-lot",
            "estimated-value-glo",
            "estimated-value-cur-glo",
            "classification-cpv",
            "description-glo",
        ],
        "limit": 250,
        "scope": "ACTIVE",
        "paginationMode": "ITERATION",
    }

    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()
    seen_tokens: set[str] = set()
    next_token: str | None = None

    for page_num in range(1, max(max_pages, 1) + 1):
        if len(notices) >= limit:
            break
        payload = dict(base_payload)
        if page_num > 1:
            if not next_token or next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            payload["iterationNextToken"] = next_token

        try:
            data = _post_json_with_retry(TED_SEARCH_API_URL, payload, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if page_num > 1 and exc.code in (429, 503):
                break
            raise

        page_items = data.get("notices") or []
        if not page_items:
            break

        for item in page_items:
            pub_num = str(item.get("publication-number") or "").strip()
            if not pub_num or pub_num in seen_ids:
                continue
            countries = item.get("buyer-country") or []
            country = str(countries[0]) if isinstance(countries, list) and countries else str(countries or "EU")
            country_upper = country.strip().upper()
            is_ireland = country_upper in IRELAND_COUNTRY_CODES

            notice_langs = _extract_ted_notice_languages(item)
            if notice_langs and not (notice_langs & ENGLISH_LANG_CODES):
                continue

            if "title-proc" in item and item.get("title-proc"):
                proc_title, proc_lang = _pick_multilang(item.get("title-proc"), ("eng", "en"))
                proc_lang_norm = proc_lang.strip().lower()
                if proc_lang_norm not in ENGLISH_LANG_CODES and not (is_ireland and proc_lang_norm == "und"):
                    continue
                title, title_lang = proc_title, proc_lang
            else:
                title, title_lang = _pick_multilang(item.get("notice-title"))

            title_lang_norm = title_lang.strip().lower()
            has_english_title = title_lang_norm in ENGLISH_LANG_CODES
            has_english_notice_lang = bool(notice_langs & ENGLISH_LANG_CODES)
            is_ireland_english = is_ireland and bool(title) and (
                has_english_title or has_english_notice_lang or title_lang_norm == "und"
            )

            # Phase 1 English-only enforcement: skip non-English-only notices
            if not (has_english_title or (title_lang_norm == "und" and has_english_notice_lang) or is_ireland_english):
                continue

            deadline = _normalize_iso_date(item.get("deadline-receipt-tender-date-lot"))
            if _is_expired_deadline(deadline, ref_today):
                continue

            buyer, _ = _pick_multilang(item.get("buyer-name"))
            desc, desc_lang = _pick_multilang(item.get("description-glo"))
            desc_lang_norm = desc_lang.strip().lower()
            if desc_lang_norm not in ENGLISH_LANG_CODES and not (is_ireland and desc_lang_norm == "und"):
                desc = ""

            cpvs_raw = item.get("classification-cpv") or []
            cpvs = sorted({str(c) for c in (cpvs_raw if isinstance(cpvs_raw, list) else [cpvs_raw]) if c})
            pub_date = _normalize_iso_date(item.get("publication-date")) or ref_today.isoformat()
            est_val = _parse_float(item.get("estimated-value-glo"))
            cur_raw = item.get("estimated-value-cur-glo")
            currency = str(cur_raw[0]) if isinstance(cur_raw, list) and cur_raw else (str(cur_raw) if cur_raw else None)

            seen_ids.add(pub_num)
            notices.append(
                TenderNotice(
                    source="EU_TED",
                    external_id=pub_num,
                    title=title or f"EU Tender {pub_num}",
                    buyer_name=buyer or ("Irish Public Buyer" if is_ireland else "EU Public Buyer"),
                    country=country,
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=est_val,
                    currency=currency or ("EUR" if est_val is not None else None),
                    cpv_codes=cpvs,
                    summary=_truncate_words(desc or title, max_len=1200),
                    source_url=f"https://ted.europa.eu/en/notice/-/detail/{pub_num}",
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break

        if len(notices) >= limit:
            break

        next_token = str(data.get("iterationNextToken") or "").strip() or None
        if not next_token:
            break
        if page_num < max_pages and page_cooldown > 0:
            time.sleep(page_cooldown)

    return notices


def fetch_ie_ted(
    days_back: int = 90,
    limit: int = 120,
    timeout: int = 25,
    max_pages: int = 4,
    page_cooldown: float = 0.35,
    today: datetime.date | None = None,
) -> list[TenderNotice]:
    """Fetch open English-language Irish IT/Software notices from official TED Search API v3."""
    return fetch_eu_ted(
        days_back=max(days_back, 90),
        limit=limit,
        timeout=timeout,
        max_pages=max_pages,
        page_cooldown=page_cooldown,
        today=today,
        buyer_country="IRL",
    )


def _parse_etenders_ie_date(raw: str | None) -> str | None:
    """Parse eTenders Ireland date strings (e.g. 'Fri Dec 11 15:37:52 GMT 2026' or 'DD/MM/YYYY') to ISO."""
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None

    java_match = IE_ETENDERS_JAVA_DATE_RE.search(text)
    if java_match:
        mon, day, year = java_match.groups()
        try:
            return datetime.datetime.strptime(f"{day}-{mon}-{year}", "%d-%b-%Y").date().isoformat()
        except ValueError:
            pass

    dmy_match = IE_ETENDERS_DMY_DATE_RE.search(text)
    if dmy_match:
        day_s, mon_s, year_s = dmy_match.groups()
        try:
            return datetime.date(int(year_s), int(mon_s), int(day_s)).isoformat()
        except ValueError:
            pass

    return _parse_austender_date(text)


class _ETendersIEHTMLParser(HTMLParser):
    """Stdlib HTML parser for eTenders Ireland quickSearchAction.do results tables & pagination."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._table_depth = 0
        self._in_tr = False
        self._in_cell_tag: str | None = None
        self._current_headers: list[str] = []
        self._row_headers: list[str] = []
        self._row_cells: list[dict[str, Any]] = []
        self._cell_text_parts: list[str] = []
        self._cell_links: list[tuple[str, str]] = []
        self._in_a = False
        self._a_href = ""
        self._a_text_parts: list[str] = []

        self.rows: list[tuple[list[str], list[dict[str, Any]]]] = []
        self.pagination_links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag_l == "table":
            self._table_depth += 1
            if self._table_depth == 1:
                self._current_headers = []
        elif tag_l == "tr" and self._table_depth >= 1:
            self._in_tr = True
            self._row_headers = []
            self._row_cells = []
        elif tag_l in ("th", "td") and self._in_tr:
            self._in_cell_tag = tag_l
            self._cell_text_parts = []
            self._cell_links = []
        elif tag_l == "a":
            href = attr_map.get("href", "").strip()
            self._in_a = True
            self._a_href = href
            self._a_text_parts = []
            if href and "-p=" in href.lower() and (
                "quicksearchaction.do" in href.lower()
                or "searchtype=cftfts" in href.lower()
                or href.startswith("?")
            ):
                self.pagination_links.append(href)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "a" and self._in_a:
            link_text = re.sub(r"\s+", " ", "".join(self._a_text_parts)).strip()
            if self._in_cell_tag == "td" and self._a_href:
                self._cell_links.append((self._a_href, link_text))
            self._in_a = False
            self._a_href = ""
            self._a_text_parts = []
        elif tag_l in ("th", "td") and self._in_cell_tag == tag_l:
            cell_text = re.sub(r"\s+", " ", "".join(self._cell_text_parts)).strip()
            if tag_l == "th":
                self._row_headers.append(cell_text)
            else:
                self._row_cells.append({"text": cell_text, "links": list(self._cell_links)})
            self._in_cell_tag = None
            self._cell_text_parts = []
            self._cell_links = []
        elif tag_l == "tr" and self._in_tr:
            if self._row_headers and not self._row_cells:
                self._current_headers = list(self._row_headers)
            elif self._row_cells:
                self.rows.append((list(self._current_headers), list(self._row_cells)))
            self._in_tr = False
            self._row_headers = []
            self._row_cells = []
        elif tag_l == "table" and self._table_depth > 0:
            self._table_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_cell_tag is not None:
            self._cell_text_parts.append(data)
        if self._in_a:
            self._a_text_parts.append(data)


def _parse_etenders_ie_html(html_text: str) -> dict[str, Any]:
    """Parse eTenders Ireland search HTML into tender candidate dicts and pagination URLs."""
    parser = _ETendersIEHTMLParser()
    parser.feed(html_text)
    parser.close()

    items: list[dict[str, Any]] = []
    seen_row_ids: set[str] = set()

    for headers, cells in parser.rows:
        resource_id = ""
        title = ""
        source_url = ""
        title_col_idx: int | None = None

        for idx, cell in enumerate(cells):
            for href, link_text in cell["links"]:
                match = IE_ETENDERS_RESOURCE_ID_RE.search(href)
                if match:
                    resource_id = match.group(1)
                    source_url = urllib.parse.urljoin(IE_ETENDERS_SEARCH_URL, href)
                    title = link_text or cell["text"]
                    title_col_idx = idx
                    break
            if resource_id:
                break

        if not resource_id or resource_id in seen_row_ids:
            continue

        buyer_name = ""
        published_date: str | None = None
        deadline_date: str | None = None
        status = ""
        summary = ""

        # Map columns by header names when table headers are available.
        for idx, cell in enumerate(cells):
            if idx == title_col_idx:
                continue
            header = headers[idx].strip().lower() if idx < len(headers) else ""
            val = cell["text"]
            if not val:
                continue
            if any(k in header for k in ("authority", "buyer", "organisation", "organization")) or header == "ca":
                buyer_name = val
            elif any(k in header for k in ("published", "publication")):
                published_date = _parse_etenders_ie_date(val)
            elif any(k in header for k in ("deadline", "submission", "closing")):
                deadline_date = _parse_etenders_ie_date(val)
            elif "status" in header:
                status = val
            elif any(k in header for k in ("description", "summary")):
                summary = val

        # Positional fallback if headers were missing or used non-standard labels.
        if not buyer_name or published_date is None or deadline_date is None:
            parsed_dates: list[str] = []
            for idx, cell in enumerate(cells):
                if idx == title_col_idx:
                    continue
                val = cell["text"]
                if not val or val == resource_id:
                    continue
                maybe_date = _parse_etenders_ie_date(val)
                if maybe_date:
                    parsed_dates.append(maybe_date)
                elif not buyer_name and not val.isdigit():
                    buyer_name = val
            if published_date is None and parsed_dates:
                published_date = parsed_dates[0]
            if deadline_date is None and len(parsed_dates) >= 2:
                deadline_date = parsed_dates[1]

        seen_row_ids.add(resource_id)
        items.append(
            {
                "resource_id": resource_id,
                "title": title or f"Ireland eTenders {resource_id}",
                "buyer_name": buyer_name or "Irish Public Buyer",
                "published_date": published_date,
                "deadline_date": deadline_date,
                "status": status,
                "summary": summary,
                "source_url": source_url,
            }
        )

    # Deduplicate and sort pagination URLs by page number (-p=N).
    pages_by_num: dict[int, str] = {}
    for href in parser.pagination_links:
        page_match = IE_ETENDERS_PAGE_NUM_RE.search(href)
        if not page_match:
            continue
        page_num = int(page_match.group(1))
        if page_num <= 1 or page_num in pages_by_num:
            continue
        pages_by_num[page_num] = urllib.parse.urljoin(IE_ETENDERS_SEARCH_URL, href)

    next_pages = [pages_by_num[p] for p in sorted(pages_by_num)]
    return {"items": items, "next_pages": next_pages}


def fetch_ie_etenders(
    days_back: int = 60,
    limit: int = 120,
    timeout: int = 25,
    max_pages: int = 35,
    page_cooldown: float = 0.20,
    today: datetime.date | None = None,
) -> list[TenderNotice]:
    """Fetch open Irish IT/Software tenders from eTenders Ireland public search portal."""
    ref_today = today or datetime.date.today()
    min_pub_date = ref_today - datetime.timedelta(days=days_back)

    pending_urls: list[str] = [IE_ETENDERS_SEARCH_URL]
    visited_urls: set[str] = set()
    seen_ids: set[str] = set()
    notices: list[TenderNotice] = []
    pages_fetched = 0

    while pending_urls and pages_fetched < max(max_pages, 1) and len(notices) < limit:
        url = pending_urls.pop(0)
        if url in visited_urls:
            continue
        visited_urls.add(url)
        pages_fetched += 1

        req = urllib.request.Request(
            url,
            headers={
                "Accept": "text/html, application/xhtml+xml, */*;q=0.8",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with _urlopen_resilient(req, timeout=timeout) as resp:
                html_text = resp.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            if pages_fetched > 1:
                break
            raise

        parsed = _parse_etenders_ie_html(html_text)
        for next_url in parsed["next_pages"]:
            if next_url not in visited_urls and next_url not in pending_urls:
                pending_urls.append(next_url)

        for item in parsed["items"]:
            resource_id = item["resource_id"]
            if resource_id in seen_ids:
                continue

            status = str(item.get("status") or "").strip().lower()
            if status and status in INACTIVE_TENDER_STATUSES:
                continue

            deadline = item["deadline_date"]
            if _is_expired_deadline(deadline, ref_today):
                continue

            pub_date = item["published_date"]
            if pub_date:
                try:
                    if datetime.date.fromisoformat(pub_date) < min_pub_date:
                        continue
                except ValueError:
                    pass
            else:
                pub_date = ref_today.isoformat()

            title = item["title"]
            summary = item.get("summary") or ""
            haystack = f"{title} {summary}"
            if not (IT_KEYWORD_RE.search(haystack) or AU_IT_KEYWORD_RE.search(haystack)):
                continue

            seen_ids.add(resource_id)
            notices.append(
                TenderNotice(
                    source="IE_ETENDERS",
                    external_id=f"IE-ETENDERS-{resource_id}",
                    title=title,
                    buyer_name=item["buyer_name"] or "Irish Public Buyer",
                    country="IRL",
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=None,
                    currency=None,
                    cpv_codes=[],
                    summary=_truncate_words(summary or title, max_len=1200),
                    source_url=item["source_url"],
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break

        if pages_fetched < max_pages and pending_urls and len(notices) < limit and page_cooldown > 0:
            time.sleep(page_cooldown)

    return notices


def fetch_uk_contracts_finder(
    days_back: int = 60,
    limit: int = 120,
    timeout: int = 25,
    max_pages: int = 15,
    page_cooldown: float = 0.20,
    today: datetime.date | None = None,
) -> list[TenderNotice]:
    """Fetch open UK digital/IT tenders from Contracts Finder OCDS API."""
    ref_today = today or datetime.date.today()
    published_from = (ref_today - datetime.timedelta(days=days_back)).isoformat() + "T00:00:00Z"
    params = urllib.parse.urlencode(
        {
            "stages": "tender",
            "publishedFrom": published_from,
            "size": 100,
        }
    )
    next_url: str | None = f"https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?{params}"
    visited_urls: set[str] = set()
    seen_ids: set[str] = set()
    notices: list[TenderNotice] = []

    for page_num in range(1, max(max_pages, 1) + 1):
        if not next_url or next_url in visited_urls or len(notices) >= limit:
            break
        visited_urls.add(next_url)
        try:
            data = _fetch_json_with_retry(next_url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if page_num > 1 and exc.code in (429, 503):
                break
            raise

        for rel in data.get("releases") or []:
            if not isinstance(rel, dict):
                continue
            tender = rel.get("tender") or {}
            ocid = str(rel.get("ocid") or tender.get("id") or "").strip()
            if not ocid or ocid in seen_ids:
                continue

            status = str(tender.get("status") or "").strip().lower()
            if status in INACTIVE_TENDER_STATUSES:
                continue

            deadline = _normalize_iso_date((tender.get("tenderPeriod") or {}).get("endDate"))
            if _is_expired_deadline(deadline, ref_today):
                continue

            title = str(tender.get("title") or "").strip()
            desc = str(tender.get("description") or "").strip()
            cpvs = _extract_ocds_classifications(tender)

            haystack = f"{title} {desc}"
            is_it_cpv = any(c.startswith(("72", "48")) for c in cpvs)
            is_it_kw = bool(IT_KEYWORD_RE.search(haystack))
            if not (is_it_cpv or is_it_kw):
                continue

            buyer = (rel.get("buyer") or {}).get("name") or "UK Public Buyer"
            pub_date = _normalize_iso_date(rel.get("date")) or ref_today.isoformat()
            val_obj = tender.get("value") or {}
            est_val = _parse_float(val_obj.get("amount"))
            currency = str(val_obj.get("currency") or "GBP") if est_val is not None else None
            notice_id = str(tender.get("id") or ocid)
            source_url = f"https://www.contractsfinder.service.gov.uk/Notice/{urllib.parse.quote(notice_id)}"

            seen_ids.add(ocid)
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
                    summary=_truncate_words(desc or title, max_len=1200),
                    source_url=source_url,
                    raw_language="eng",
                )
            )
            if len(notices) >= limit:
                break

        if len(notices) >= limit:
            break
        links = data.get("links") or {}
        next_url = str(links.get("next") or "").strip() or None
        if next_url and page_num < max_pages and page_cooldown > 0:
            time.sleep(page_cooldown)

    return notices


def fetch_uk_find_a_tender(
    days_back: int = 60,
    limit: int = 120,
    timeout: int = 25,
    max_pages: int = 45,
    page_cooldown: float = 0.25,
    today: datetime.date | None = None,
) -> list[TenderNotice]:
    """Fetch open UK high-value IT/Software tenders from GOV.UK Find a Tender OCDS API.

    Note: Intentionally omits the server-side `stages=tender` parameter because FTS
    silently drops ~94% of Procurement Act 2023 notices and omits `links.next` when
    `stages` is set. Instead paginates via `links.next` and filters locally on OCDS tags.
    """
    ref_today = today or datetime.date.today()
    updated_from = (ref_today - datetime.timedelta(days=days_back)).isoformat() + "T00:00:00"
    params = urllib.parse.urlencode(
        {
            "updatedFrom": updated_from,
            "limit": 100,
        }
    )
    next_url: str | None = f"{UK_FTS_API_BASE}?{params}"
    visited_urls: set[str] = set()
    raw_releases: list[dict[str, Any]] = []

    for page_num in range(1, max(max_pages, 1) + 1):
        if not next_url or next_url in visited_urls:
            break
        visited_urls.add(next_url)
        try:
            data = _fetch_json_with_retry(next_url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if page_num > 1 and exc.code in (429, 503):
                break
            raise

        page_releases = data.get("releases") or []
        if isinstance(page_releases, list):
            raw_releases.extend(r for r in page_releases if isinstance(r, dict))

        links = data.get("links") or {}
        next_url = str(links.get("next") or "").strip() or None
        if next_url and page_num < max_pages and page_cooldown > 0:
            time.sleep(page_cooldown)

    # Deduplicate multiple releases per OCID keeping the chronologically latest release,
    # and track any OCIDs that have received a tenderCancellation notice.
    latest_by_ocid: dict[str, tuple[tuple[str, int], dict[str, Any]]] = {}
    cancelled_ocids: set[str] = set()

    for idx, rel in enumerate(raw_releases):
        tender = rel.get("tender") or {}
        ocid = str(rel.get("ocid") or rel.get("id") or tender.get("id") or "").strip()
        if not ocid:
            continue
        tags = {str(t).strip() for t in (rel.get("tag") or []) if t}
        if tags & UK_FTS_DROP_TAGS:
            cancelled_ocids.add(ocid)

        sort_key = (_parse_release_timestamp(rel.get("date")), idx)
        prev = latest_by_ocid.get(ocid)
        if prev is None or sort_key >= prev[0]:
            latest_by_ocid[ocid] = (sort_key, rel)

    ordered_releases = sorted(latest_by_ocid.items(), key=lambda kv: kv[1][0], reverse=True)

    notices: list[TenderNotice] = []
    for ocid, (_, rel) in ordered_releases:
        if ocid in cancelled_ocids:
            continue

        tags = {str(t).strip() for t in (rel.get("tag") or []) if t}
        if not (tags & UK_FTS_KEEP_TAGS) or (tags & UK_FTS_DROP_TAGS):
            continue

        tender = rel.get("tender") or {}
        if str(tender.get("status") or "").strip().lower() in ("cancelled", "unsuccessful", "withdrawn"):
            continue

        deadline = _normalize_iso_date((tender.get("tenderPeriod") or {}).get("endDate"))
        if _is_expired_deadline(deadline, ref_today):
            continue

        cpv_set: set[str] = set()
        cls_main = tender.get("classification") or {}
        cleaned = _clean_cpv_code(cls_main.get("id"))
        if cleaned:
            cpv_set.add(cleaned)
        for add_cls in tender.get("additionalClassifications") or []:
            if isinstance(add_cls, dict):
                cleaned = _clean_cpv_code(add_cls.get("id"))
                if cleaned:
                    cpv_set.add(cleaned)
        for item in tender.get("items") or []:
            if not isinstance(item, dict):
                continue
            cls_item = item.get("classification") or {}
            cleaned = _clean_cpv_code(cls_item.get("id"))
            if cleaned:
                cpv_set.add(cleaned)
            for add_cls in item.get("additionalClassifications") or []:
                if isinstance(add_cls, dict):
                    cleaned = _clean_cpv_code(add_cls.get("id"))
                    if cleaned:
                        cpv_set.add(cleaned)
        cpvs = sorted(cpv_set)

        title = str(tender.get("title") or "").strip()
        desc = str(tender.get("description") or "").strip()
        haystack = f"{title} {desc}"
        is_it_cpv = any(c.startswith(("72", "48")) for c in cpvs)
        is_it_kw = bool(IT_KEYWORD_RE.search(haystack))
        if not (is_it_cpv or is_it_kw):
            continue

        buyer_name = _extract_fts_buyer_name(rel)
        pub_date = _normalize_iso_date(rel.get("date")) or ref_today.isoformat()
        val_obj = tender.get("value") or tender.get("minValue") or {}
        est_val = _parse_float(val_obj.get("amount"))
        currency = str(val_obj.get("currency") or "GBP").upper() if est_val is not None else None
        source_url = _extract_fts_notice_url(rel, tender, ocid)

        notices.append(
            TenderNotice(
                source="UK_FTS",
                external_id=ocid,
                title=title or f"UK FTS Tender {ocid}",
                buyer_name=buyer_name,
                country="GBR",
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=est_val,
                currency=currency,
                cpv_codes=cpvs,
                summary=_truncate_words(desc or title, max_len=1200),
                source_url=source_url,
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break

    return notices


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _parse_austender_date(raw: str | None) -> str | None:
    """Parse AusTender date strings like '30-Jan-2027 2:00 pm (ACT Local Time)' or ISO dates."""
    if not raw:
        return None
    text = str(raw).strip()
    match = AU_DATE_RE.search(text)
    if match:
        day, mon, year = match.groups()
        try:
            return datetime.datetime.strptime(f"{day}-{mon}-{year}", "%d-%b-%Y").date().isoformat()
        except ValueError:
            pass
    return _normalize_iso_date(text)


def _parse_austender_rss(xml_text: str) -> list[dict[str, Any]]:
    """Parse AusTender public RSS XML into candidate opportunity dicts."""
    root = ET.fromstring(xml_text)
    items: list[dict[str, Any]] = []
    for item_el in root.findall(".//item"):
        raw_title = _strip_html(item_el.findtext("title"))
        link = (item_el.findtext("link") or "").strip()
        guid = (item_el.findtext("guid") or "").strip()
        desc = _strip_html(item_el.findtext("description"))
        pub_raw = (item_el.findtext("pubDate") or "").strip()

        pub_date: str | None = None
        if pub_raw:
            try:
                dt = email.utils.parsedate_to_datetime(pub_raw)
                if dt.tzinfo is not None:
                    dt = dt.astimezone(datetime.timezone.utc)
                pub_date = dt.date().isoformat()
            except (TypeError, ValueError, OverflowError):
                pub_date = _normalize_iso_date(pub_raw)

        ext_id = ""
        title = raw_title
        title_match = AU_TITLE_ATM_ID_RE.match(raw_title)
        if title_match:
            ext_id = title_match.group(1).strip()
            title = title_match.group(2).strip()
        else:
            link_match = AU_LINK_GUID_RE.search(link)
            if link_match:
                ext_id = link_match.group(1).strip()
            elif guid:
                guid_match = AU_LINK_GUID_RE.search(guid)
                ext_id = guid_match.group(1).strip() if guid_match else guid

        if not ext_id:
            continue

        items.append(
            {
                "external_id": ext_id,
                "title": title or raw_title or f"AusTender {ext_id}",
                "link": link,
                "description": desc,
                "published_date": pub_date,
            }
        )
    return items


def _extract_austender_html_field(html_text: str, label_pattern: str) -> str:
    """Extract a field value following a label from an AusTender ATM detail HTML page."""
    pattern = re.compile(
        rf"<(?:dt|th|span|div|label|strong|p)[^>]*>\s*(?:<[^>]+>\s*)*"
        rf"(?:{label_pattern})\s*:?\s*"
        rf"(?:</[^>]+>\s*)*</(?:dt|th|span|div|label|strong|p)>\s*"
        rf"<(?:dd|td|div|span|p)[^>]*>(.*?)</(?:dd|td|div|span|p)>",
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(html_text)
    if not match:
        return ""
    return _strip_html(match.group(1))


def _parse_austender_detail_html(html_text: str) -> dict[str, Any]:
    """Parse Agency, Category (UNSPSC), Close Date & Time, and Description from AusTender HTML."""
    buyer_name = _extract_austender_html_field(html_text, r"Agency")
    category_raw = _extract_austender_html_field(html_text, r"Category")
    close_raw = _extract_austender_html_field(
        html_text, r"Close\s+Date(?:\s*(?:&amp;|&)\s*Time)?"
    )
    description = _extract_austender_html_field(html_text, r"Description")

    unspsc_codes = sorted(set(re.findall(r"\b(\d{8})\b", category_raw)))
    deadline_date = _parse_austender_date(close_raw)

    return {
        "buyer_name": buyer_name or None,
        "cpv_codes": unspsc_codes,
        "deadline_date": deadline_date,
        "description": description or None,
    }


_GENERIC_AU_LINK_TEXTS = frozenset({"full details", "details", "view", "view details", "more details", "open"})


class _AusTenderListHTMLParser(HTMLParser):
    """Stdlib HTML parser for AusTender Current ATM List pages (https://www.tenders.gov.au/atm?page=N)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._depth = 0
        self._card_depth: int | None = None
        self._card: dict[str, Any] | None = None

        self._in_a = False
        self._a_href = ""
        self._a_text: list[str] = []

        self._in_heading_depth: int | None = None
        self._heading_text: list[str] = []

        self._in_list_desc_depth: int | None = None
        self._in_label_depth: int | None = None
        self._label_text: list[str] = []
        self._current_label = ""
        self._in_value_depth: int | None = None
        self._value_text: list[str] = []

        self.cards: list[dict[str, Any]] = []

    @staticmethod
    def _is_card_start(tag_l: str, cls_tokens: set[str]) -> bool:
        if tag_l in ("article", "tr"):
            return True
        if tag_l == "div" and (
            "box" in cls_tokens
            or "atm-item" in cls_tokens
            or "atm-row" in cls_tokens
            or "result-item" in cls_tokens
        ):
            return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls_tokens = {c.strip().lower() for c in attr_map.get("class", "").split() if c.strip()}

        self._depth += 1

        if self._card_depth is None and self._is_card_start(tag_l, cls_tokens):
            self._card_depth = self._depth
            self._card = {"links": [], "headings": [], "fields": {}}
            return

        if self._card is None:
            return

        if tag_l == "a":
            href = attr_map.get("href", "").strip()
            self._in_a = True
            self._a_href = href
            self._a_text = []

        if self._in_heading_depth is None and (
            tag_l in ("h1", "h2", "h3", "h4") or (tag_l == "p" and "lead" in cls_tokens)
        ):
            self._in_heading_depth = self._depth
            self._heading_text = []

        if self._in_list_desc_depth is None and tag_l == "div" and "list-desc" in cls_tokens:
            self._in_list_desc_depth = self._depth
            self._current_label = ""
        elif self._in_list_desc_depth is not None:
            if self._in_label_depth is None and self._in_value_depth is None and tag_l in ("span", "label", "strong"):
                self._in_label_depth = self._depth
                self._label_text = []
            elif self._in_value_depth is None and tag_l == "div" and "list-desc-inner" in cls_tokens:
                self._in_value_depth = self._depth
                self._value_text = []
        elif tag_l == "dt" and self._in_label_depth is None:
            self._in_label_depth = self._depth
            self._label_text = []
            self._current_label = ""
        elif tag_l == "dd" and self._in_value_depth is None and self._current_label:
            self._in_value_depth = self._depth
            self._value_text = []

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()

        if self._card is not None:
            if tag_l == "a" and self._in_a:
                link_text = re.sub(r"\s+", " ", "".join(self._a_text)).strip()
                if self._a_href and AU_LINK_GUID_RE.search(self._a_href):
                    self._card["links"].append((self._a_href, link_text))
                self._in_a = False
                self._a_href = ""
                self._a_text = []

            if self._in_heading_depth == self._depth:
                heading = re.sub(r"\s+", " ", "".join(self._heading_text)).strip()
                if heading:
                    self._card["headings"].append(heading)
                self._in_heading_depth = None
                self._heading_text = []

            if self._in_label_depth == self._depth:
                lbl = re.sub(r"\s+", " ", "".join(self._label_text)).strip().rstrip(":").strip().lower()
                if lbl:
                    self._current_label = lbl
                self._in_label_depth = None
                self._label_text = []

            if self._in_value_depth == self._depth:
                val = re.sub(r"\s+", " ", "".join(self._value_text)).strip()
                if self._current_label and val:
                    self._card["fields"][self._current_label] = val
                self._in_value_depth = None
                self._value_text = []

            if self._in_list_desc_depth == self._depth:
                self._in_list_desc_depth = None
                self._current_label = ""

            if self._card_depth == self._depth:
                if self._card["links"]:
                    self.cards.append(self._card)
                self._card_depth = None
                self._card = None

        if self._depth > 0:
            self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._card is None:
            return
        if self._in_a:
            self._a_text.append(data)
        if self._in_heading_depth is not None:
            self._heading_text.append(data)
        if self._in_label_depth is not None:
            self._label_text.append(data)
        if self._in_value_depth is not None:
            self._value_text.append(data)


def _parse_austender_list_html(html_text: str) -> list[dict[str, Any]]:
    """Parse an AusTender Current ATM List HTML page into candidate opportunity dicts."""
    parser = _AusTenderListHTMLParser()
    parser.feed(html_text)
    parser.close()

    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for card in parser.cards:
        primary_href = ""
        descriptive_link_text = ""
        for href, link_text in card["links"]:
            if not primary_href:
                primary_href = href
            if link_text and link_text.strip().lower() not in _GENERIC_AU_LINK_TEXTS and not descriptive_link_text:
                descriptive_link_text = link_text.strip()
                primary_href = href

        if not primary_href:
            continue

        link = urllib.parse.urljoin("https://www.tenders.gov.au", primary_href)
        guid_match = AU_LINK_GUID_RE.search(link)
        guid = guid_match.group(1).strip() if guid_match else ""

        fields = card["fields"]
        atm_id_raw = fields.get("atm id", "").strip()
        raw_title = (
            descriptive_link_text
            or (card["headings"][0] if card["headings"] else "")
            or fields.get("title", "").strip()
        )

        ext_id = atm_id_raw
        title = raw_title
        title_match = AU_TITLE_ATM_ID_RE.match(raw_title)
        if title_match:
            if not ext_id:
                ext_id = title_match.group(1).strip()
            title = title_match.group(2).strip()
        if not ext_id:
            ext_id = guid
        if not ext_id:
            continue

        dedup_key = (guid or ext_id).lower()
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        close_raw = fields.get("close date & time") or fields.get("close date") or ""
        pub_raw = fields.get("publish date") or fields.get("published date") or ""
        category_raw = fields.get("category") or ""
        desc = fields.get("description") or ""
        buyer_name = fields.get("agency") or ""

        items.append(
            {
                "external_id": ext_id,
                "title": title or raw_title or f"AusTender {ext_id}",
                "link": link,
                "description": desc,
                "published_date": _parse_austender_date(pub_raw),
                "deadline_date": _parse_austender_date(close_raw),
                "buyer_name": buyer_name or None,
                "cpv_codes": sorted(set(re.findall(r"\b(\d{8})\b", category_raw))),
            }
        )

    return items


def _austender_candidate_key(item: dict[str, Any]) -> str:
    """Return a canonical deduplication key for an AusTender candidate (GUID if available, else external_id)."""
    link = str(item.get("link") or "")
    guid_match = AU_LINK_GUID_RE.search(link)
    if guid_match:
        return guid_match.group(1).strip().lower()
    return str(item.get("external_id") or "").strip().lower()


def fetch_au_austender(
    days_back: int = 60,
    limit: int = 120,
    timeout: int = 25,
    today: datetime.date | None = None,
    enrich_details: bool = True,
    detail_cooldown: float = 0.25,
    max_atm_pages: int = 9,
    max_detail_fetches: int = 40,
    page_cooldown: float = 0.25,
) -> list[TenderNotice]:
    """Fetch open Australian Government IT/Software ATMs from AusTender's RSS feed + Current ATM List."""
    ref_today = today or datetime.date.today()
    min_pub_date = ref_today - datetime.timedelta(days=days_back)

    merged: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    by_ext_id: dict[str, dict[str, Any]] = {}

    def _merge_candidate(item: dict[str, Any]) -> None:
        key = _austender_candidate_key(item)
        ext_key = str(item.get("external_id") or "").strip().lower()
        existing = by_key.get(key) or (by_ext_id.get(ext_key) if ext_key else None)
        if existing is not None:
            # Fill missing metadata from the secondary source (e.g. ATM list close date / buyer).
            for field in ("published_date", "deadline_date", "buyer_name", "description", "link"):
                if not existing.get(field) and item.get(field):
                    existing[field] = item[field]
            if not existing.get("cpv_codes") and item.get("cpv_codes"):
                existing["cpv_codes"] = list(item["cpv_codes"])
            if (
                existing.get("external_id", "").lower() == key
                and item.get("external_id")
                and item["external_id"].lower() != key
            ):
                existing["external_id"] = item["external_id"]
                by_ext_id[item["external_id"].lower()] = existing
            return
        entry = dict(item)
        merged.append(entry)
        if key:
            by_key[key] = entry
        if ext_key:
            by_ext_id[ext_key] = entry

    rss_error: Exception | None = None
    try:
        rss_req = urllib.request.Request(
            AU_AUSTENDER_RSS_URL,
            headers={
                "Accept": "application/rss+xml, application/xml, text/xml, */*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "User-Agent": BROWSER_USER_AGENT,
            },
        )
        with _urlopen_resilient(rss_req, timeout=timeout) as resp:
            rss_xml = resp.read().decode("utf-8", errors="replace")
        for item in _parse_austender_rss(rss_xml):
            _merge_candidate(item)
    except Exception as exc:  # noqa: BLE001
        rss_error = exc

    atm_pages_succeeded = 0
    for page_num in range(1, max(max_atm_pages, 0) + 1):
        if page_num > 1 and page_cooldown > 0:
            time.sleep(page_cooldown)
        page_url = f"{AU_AUSTENDER_ATM_LIST_URL}?page={page_num}"
        try:
            list_req = urllib.request.Request(
                page_url,
                headers={
                    "Accept": "text/html, */*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                    "User-Agent": BROWSER_USER_AGENT,
                },
            )
            with _urlopen_resilient(list_req, timeout=timeout) as resp:
                list_html = resp.read().decode("utf-8", errors="replace")
            page_items = _parse_austender_list_html(list_html)
            atm_pages_succeeded += 1
            if not page_items:
                break
            for item in page_items:
                _merge_candidate(item)
        except Exception:  # noqa: BLE001
            # Fail-soft per ATM list page so RSS and other pages still succeed.
            continue

    if rss_error is not None and atm_pages_succeeded == 0:
        raise rss_error

    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()
    detail_requests = 0

    for item in merged:
        ext_id = item["external_id"]
        if ext_id in seen_ids:
            continue

        pub_date = item.get("published_date")
        if pub_date:
            try:
                if datetime.date.fromisoformat(pub_date) < min_pub_date:
                    continue
            except ValueError:
                pass
        else:
            pub_date = ref_today.isoformat()

        deadline: str | None = item.get("deadline_date")
        if _is_expired_deadline(deadline, ref_today):
            continue

        title = item["title"]
        rss_desc = item.get("description") or ""
        haystack = f"{title} {rss_desc}"
        if not (IT_KEYWORD_RE.search(haystack) or AU_IT_KEYWORD_RE.search(haystack)):
            continue

        link = item.get("link") or ""
        buyer_name = item.get("buyer_name") or "Australian Government Agency"
        cpv_codes: list[str] = list(item.get("cpv_codes") or [])
        full_desc = rss_desc

        if (
            enrich_details
            and detail_requests < max(max_detail_fetches, 0)
            and link.startswith(("http://", "https://"))
        ):
            if detail_requests > 0 and detail_cooldown > 0:
                time.sleep(detail_cooldown)
            detail_requests += 1
            try:
                detail_req = urllib.request.Request(
                    link,
                    headers={
                        "Accept": "text/html, */*;q=0.8",
                        "Accept-Language": "en-US,en;q=0.9",
                        "User-Agent": BROWSER_USER_AGENT,
                    },
                )
                with _urlopen_resilient(detail_req, timeout=timeout) as detail_resp:
                    detail_html = detail_resp.read().decode("utf-8", errors="replace")
                parsed = _parse_austender_detail_html(detail_html)
                if parsed["buyer_name"]:
                    buyer_name = parsed["buyer_name"]
                if parsed["cpv_codes"]:
                    cpv_codes = parsed["cpv_codes"]
                if parsed["deadline_date"]:
                    deadline = parsed["deadline_date"]
                if parsed["description"]:
                    full_desc = parsed["description"]
            except Exception:  # noqa: BLE001
                # Fail-soft to RSS/list fields on any HTTP/timeout/parse error.
                pass

        if _is_expired_deadline(deadline, ref_today):
            continue

        source_url = link or f"https://www.tenders.gov.au/Atm/Show/{urllib.parse.quote(ext_id)}"
        seen_ids.add(ext_id)
        notices.append(
            TenderNotice(
                source="AU_AUSTENDER",
                external_id=ext_id,
                title=title or f"AusTender {ext_id}",
                buyer_name=buyer_name,
                country="AUS",
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=None,
                currency=None,
                cpv_codes=cpv_codes,
                summary=_truncate_words(full_desc or title, max_len=1200),
                source_url=source_url,
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break

    return notices


def fetch_ca_canadabuys(
    days_back: int = 60,
    limit: int = 120,
    timeout: int = 30,
    today: datetime.date | None = None,
) -> list[TenderNotice]:
    """Fetch open English Canadian IT/Software tenders from the official CanadaBuys open CSV feed."""
    ref_today = today or datetime.date.today()
    min_pub_date = ref_today - datetime.timedelta(days=max(days_back, 90))
    req = urllib.request.Request(
        CA_CANADABUYS_CSV_URL,
        headers={
            "Accept": "text/csv, */*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "User-Agent": BROWSER_USER_AGENT,
        },
    )

    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()
    with _urlopen_resilient(req, timeout=timeout) as resp:
        reader = csv.DictReader(_iter_decoded_lines(resp))
        for row in reader:
            if not isinstance(row, dict):
                continue
            ext_id = _csv_first(
                row,
                (
                    "referenceNumber-numeroReference",
                    "solicitationNumber-numeroSollicitation",
                    "referenceNumber",
                    "id",
                ),
            )
            if not ext_id or ext_id in seen_ids:
                continue

            title = _csv_first(row, ("title-titre-eng", "title-eng", "title"))
            if not title:
                continue

            status = _csv_first(
                row,
                ("tenderStatus-statutAppelOffres-eng", "tenderStatus-eng", "status"),
            ).lower()
            if status and status in INACTIVE_TENDER_STATUSES:
                continue

            deadline = _normalize_iso_date(
                _csv_first(
                    row,
                    (
                        "tenderClosingDate-appelOffresDateCloture",
                        "closingDate",
                        "deadline",
                    ),
                )
            )
            if _is_expired_deadline(deadline, ref_today):
                continue

            pub_date = _normalize_iso_date(
                _csv_first(
                    row,
                    ("publicationDate-datePublication", "publishedDate", "publicationDate"),
                )
            )
            if pub_date:
                try:
                    if datetime.date.fromisoformat(pub_date) < min_pub_date:
                        continue
                except ValueError:
                    pass
            else:
                pub_date = ref_today.isoformat()

            desc = _csv_first(
                row,
                (
                    "tenderDescription-descriptionAppelOffres-eng",
                    "description-eng",
                    "description",
                ),
            )
            unspsc_codes = _split_codes(_csv_first(row, ("unspsc", "unspsc-code", "UNSPSC")))
            gsin_codes = _split_codes(_csv_first(row, ("gsin-nibs", "gsin", "GSIN")))
            all_codes = sorted(set(unspsc_codes + gsin_codes))

            haystack = f"{title} {desc}"
            is_it_unspsc = any(c.startswith(("4320", "4321", "4322", "4323", "8111", "8116")) for c in unspsc_codes)
            is_it_gsin = any(c.upper().startswith(("D3", "N70")) for c in gsin_codes)
            is_it_kw = bool(IT_KEYWORD_RE.search(haystack))
            if not (is_it_unspsc or is_it_gsin or is_it_kw):
                continue

            buyer_name = (
                _csv_first(
                    row,
                    (
                        "procurementEntityName-nomEntiteAchats-eng",
                        "contractingEntityName-nomEntitContractante-eng",
                        "buyerName-eng",
                        "buyer",
                    ),
                )
                or "Government of Canada"
            )
            est_val = _parse_float(
                _csv_first(
                    row,
                    (
                        "estimatedValue-valeurEstimee",
                        "contractValue-valeurContrat",
                        "estimatedValue",
                        "value",
                    ),
                )
            )
            currency = (
                (_csv_first(row, ("currency-devise", "currency")).upper() or "CAD")
                if est_val is not None
                else None
            )
            source_url = (
                _csv_first(row, ("noticeURL-URLavis-eng", "noticeURL-eng", "url"))
                or f"https://canadabuys.canada.ca/en/tender-opportunities/tender-notice/{urllib.parse.quote(ext_id)}"
            )

            seen_ids.add(ext_id)
            notices.append(
                TenderNotice(
                    source="CA_CANADABUYS",
                    external_id=ext_id,
                    title=title,
                    buyer_name=buyer_name,
                    country="CAN",
                    published_date=pub_date,
                    deadline_date=deadline,
                    estimated_value=est_val,
                    currency=currency,
                    cpv_codes=all_codes,
                    summary=_truncate_words(desc or title, max_len=1200),
                    source_url=source_url,
                    raw_language="eng",
                )
            )

    # Prefer newest open IT tenders first, breaking ties by soonest valid deadline.
    notices.sort(key=lambda n: n.deadline_date or "9999-12-31")
    notices.sort(key=lambda n: n.published_date or "", reverse=True)
    return notices[:limit]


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
    with _urlopen_resilient(req, timeout=timeout) as resp:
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
