"""EU English Portal 4/5: OECD Paris Calls for Tenders (oecd.org)."""

from __future__ import annotations

import datetime
import html
import re
import urllib.parse

from sniper.connectors import (
    AU_IT_KEYWORD_RE,
    IT_KEYWORD_RE,
    TenderNotice,
    _is_expired_deadline,
    _truncate_words,
)
from sniper.http_client import get_text

SOURCE_ID = "EU_OECD"
MARKET = "eu_en"
DOMAIN = "www.oecd.org"
ENABLED = True

OECD_URL = "https://www.oecd.org/en/about/calls-for-tenders.html"
CFT_LINK_RE = re.compile(
    r'href="([^"]*call-for-tenders[^"]*CFT[^"]*\.pdf)"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
DMY_DOT_RE = re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b")
TAG_RE = re.compile(r"<[^>]+>")


def fetch(*, days_back: int = 60, limit: int = 30) -> list[TenderNotice]:
    ref_today = datetime.date.today()
    html_text = get_text(OECD_URL, referer="https://www.oecd.org/", timeout=20)
    notices: list[TenderNotice] = []
    seen_ids: set[str] = set()

    for m in CFT_LINK_RE.finditer(html_text):
        href, raw_title = m.groups()
        title = re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", raw_title or ""))).strip()
        if not title:
            continue
        window = html_text[max(0, m.start() - 300) : min(len(html_text), m.end() + 400)]
        win_plain = re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", window))).strip()
        if not (IT_KEYWORD_RE.search(win_plain) or AU_IT_KEYWORD_RE.search(win_plain)):
            continue

        dates = []
        for dm in DMY_DOT_RE.finditer(win_plain):
            d, mo, y = dm.groups()
            try:
                dates.append(datetime.date(int(y), int(mo), int(d)).isoformat())
            except ValueError:
                pass
        pub_date = dates[0] if dates else ref_today.isoformat()
        deadline = dates[-1] if len(dates) >= 2 else None
        if _is_expired_deadline(deadline, ref_today):
            continue

        num_m = re.search(r"CFT[\s%20_-]*(\d{3,6})", href, re.I)
        ext_id = f"OECD-CFT-{num_m.group(1)}" if num_m else f"OECD-{abs(hash(href)) % 100000}"
        if ext_id in seen_ids:
            continue
        seen_ids.add(ext_id)
        notices.append(
            TenderNotice(
                source=SOURCE_ID,
                external_id=ext_id,
                title=title,
                buyer_name="Organisation for Economic Co-operation and Development (OECD)",
                country="FRA",
                published_date=pub_date,
                deadline_date=deadline,
                estimated_value=None,
                currency=None,
                cpv_codes=[],
                summary=_truncate_words(title, max_len=1200),
                source_url=urllib.parse.urljoin("https://www.oecd.org", href),
                raw_language="eng",
            )
        )
        if len(notices) >= limit:
            break
    return notices
