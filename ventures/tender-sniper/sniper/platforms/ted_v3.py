"""Shared EU TED Search API v3 extractor for English-language notices & country/type filters."""

from __future__ import annotations

import datetime
import time
import urllib.error
from typing import Any

from sniper.connectors import (
    ENGLISH_LANG_CODES,
    IRELAND_COUNTRY_CODES,
    TED_SEARCH_API_URL,
    TenderNotice,
    _extract_ted_notice_languages,
    _is_expired_deadline,
    _normalize_iso_date,
    _parse_float,
    _pick_multilang,
    _truncate_words,
)
from sniper.http_client import post_json


def fetch_ted_v3_query(
    *,
    source: str,
    cpv_expr: str = "(classification-cpv=72* OR classification-cpv=48*)",
    notice_type_expr: str = "notice-type=cn-standard",
    buyer_country: str | None = None,
    days_back: int = 60,
    limit: int = 120,
    timeout: int = 25,
    max_pages: int = 4,
    page_cooldown: float = 0.35,
    today: datetime.date | None = None,
) -> list[TenderNotice]:
    """Query EU TED Search API v3 with standardized HTTP retries and Phase 1 English enforcement."""
    ref_today = today or datetime.date.today()
    since_str = (ref_today - datetime.timedelta(days=days_back)).strftime("%Y%m%d")
    query = f"{cpv_expr} AND publication-date>={since_str} AND {notice_type_expr} AND official-language=ENG"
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
            data = post_json(TED_SEARCH_API_URL, payload, timeout=timeout, min_interval=page_cooldown)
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
                    source=source,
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

        next_token = str(data.get("iterationNextToken") or "").strip() or None
        if not next_token:
            break
        if page_num < max_pages and page_cooldown > 0:
            time.sleep(page_cooldown)

    return notices
