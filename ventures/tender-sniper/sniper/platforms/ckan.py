"""Shared CKAN API v3 helper for government open-data procurement portals.

Used by Open Canada (open.canada.ca), City of Toronto Open Data,
Données Québec (SEAO), and Ireland Open Data (data.gov.ie).
"""

from __future__ import annotations

import csv
import io
import urllib.parse
from typing import Any

from sniper.http_client import get_json, get_text


def discover_ckan_resources(
    ckan_api_base: str,
    *,
    package_id: str | None = None,
    search_query: str | None = None,
    formats: tuple[str, ...] = ("CSV", "JSON"),
    timeout: int = 25,
) -> list[dict[str, Any]]:
    """Return matching resource dicts ({url, format, name, last_modified}) from a CKAN v3 API."""
    base = ckan_api_base.rstrip("/")
    allowed = {f.upper() for f in formats}
    packages: list[dict[str, Any]] = []

    if package_id:
        url = f"{base}/package_show?{urllib.parse.urlencode({'id': package_id})}"
        data = get_json(url, timeout=timeout, min_interval=0.2)
        if isinstance(data, dict) and data.get("success") and isinstance(data.get("result"), dict):
            packages.append(data["result"])
    elif search_query:
        url = f"{base}/package_search?{urllib.parse.urlencode({'q': search_query, 'rows': 10})}"
        data = get_json(url, timeout=timeout, min_interval=0.2)
        results = ((data or {}).get("result") or {}).get("results") or []
        packages.extend(p for p in results if isinstance(p, dict))

    resources: list[dict[str, Any]] = []
    for pkg in packages:
        for res in pkg.get("resources") or []:
            if not isinstance(res, dict):
                continue
            fmt = str(res.get("format") or "").strip().upper()
            res_url = str(res.get("url") or "").strip()
            if not res_url.startswith(("http://", "https://")):
                continue
            if allowed and fmt and fmt not in allowed:
                continue
            resources.append(res)
    return resources


def fetch_csv_rows(url: str, *, referer: str | None = None, timeout: int = 30) -> list[dict[str, str]]:
    """Download and parse a UTF-8 CSV resource via the standardized HTTP client."""
    text = get_text(url, accept="text/csv, text/plain, */*;q=0.8", referer=referer, timeout=timeout)
    cleaned = text.lstrip("\ufeff")
    return [row for row in csv.DictReader(io.StringIO(cleaned)) if isinstance(row, dict)]
