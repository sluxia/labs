"""Standardized resilient HTTP client for all Tender Sniper portal extractors.

Provides:
- Rotating realistic browser User-Agent pool & full standard header sets
- Transparent gzip/deflate decompression across JSON, HTML, XML/RSS, and CSV
- Optional per-host CookieJar session warmup
- Unified retry + Retry-After / exponential backoff on 403/429/5xx and transient network errors
- Proxy pool rotation via TENDER_SNIPER_PROXIES (comma/newline/semicolon separated URLs)
- Polite per-host request spacing
"""

from __future__ import annotations

import gzip
import http.cookiejar
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Any

USER_AGENT_POOL: tuple[str, ...] = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7_1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.7; rv:132.0) Gecko/20100101 Firefox/132.0",
)

RETRYABLE_HTTP_CODES = frozenset({403, 429, 500, 502, 503, 504})

_UA_CURSOR = 0
_PROXY_CURSOR = 0
_HOST_LAST_REQUEST: dict[str, float] = {}
_HOST_COOKIE_JARS: dict[str, http.cookiejar.CookieJar] = {}


@dataclass(slots=True)
class HttpResponse:
    status: int
    url: str
    headers: dict[str, str]
    body: bytes

    def text(self, encoding: str = "utf-8") -> str:
        return self.body.decode(encoding, errors="replace")

    def json(self) -> Any:
        return json.loads(self.text("utf-8"))


def next_user_agent() -> str:
    """Return the next browser User-Agent from the rotation pool."""
    global _UA_CURSOR
    ua = USER_AGENT_POOL[_UA_CURSOR % len(USER_AGENT_POOL)]
    _UA_CURSOR += 1
    return ua


def get_proxy_pool() -> list[str]:
    """Return optional proxy URLs configured in TENDER_SNIPER_PROXIES."""
    raw = os.environ.get("TENDER_SNIPER_PROXIES", "").strip()
    if not raw:
        return []
    return [p.strip() for p in re.split(r"[\s,;]+", raw) if p.strip()]


def build_headers(
    accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    *,
    referer: str | None = None,
    user_agent: str | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Build a complete, realistic browser HTTP header dictionary."""
    headers = {
        "User-Agent": user_agent or next_user_agent(),
        "Accept": accept,
        "Accept-Language": "en-GB,en-US;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }
    if referer:
        headers["Referer"] = referer
    if extra:
        headers.update(extra)
    return headers


def _parse_retry_after(header_value: str | None, default_wait: float) -> float:
    if not header_value:
        return default_wait
    try:
        return min(max(float(header_value.strip()), 0.0), 30.0)
    except (TypeError, ValueError):
        return default_wait


def _decompress_bytes(raw: bytes, content_encoding: str | None) -> bytes:
    enc = (content_encoding or "").strip().lower()
    if not raw:
        return raw
    if "gzip" in enc or raw[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    if "deflate" in enc:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                return raw
    return raw


def _respect_host_cooldown(url: str, min_interval: float) -> None:
    if min_interval <= 0:
        return
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if not host:
        return
    now = time.monotonic()
    last = _HOST_LAST_REQUEST.get(host)
    if last is not None:
        wait = min_interval - (now - last)
        if wait > 0:
            time.sleep(wait)
    _HOST_LAST_REQUEST[host] = time.monotonic()


def _cookie_jar_for(url: str) -> http.cookiejar.CookieJar:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    jar = _HOST_COOKIE_JARS.get(host)
    if jar is None:
        jar = http.cookiejar.CookieJar()
        _HOST_COOKIE_JARS[host] = jar
    return jar


def _build_opener(url: str, proxy_url: str | None, use_cookies: bool) -> urllib.request.OpenerDirector:
    handlers: list[Any] = []
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    if use_cookies:
        handlers.append(urllib.request.HTTPCookieProcessor(_cookie_jar_for(url)))
    return urllib.request.build_opener(*handlers)


def request_raw(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    referer: str | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 25,
    max_retries: int = 3,
    base_backoff: float = 0.8,
    min_interval: float = 0.0,
    use_cookies: bool = False,
) -> HttpResponse:
    """Execute a standardized HTTP request with UA/proxy rotation, decompression, and retry."""
    global _PROXY_CURSOR
    proxies = get_proxy_pool()
    attempt = 0

    while True:
        _respect_host_cooldown(url, min_interval)
        headers = build_headers(accept=accept, referer=referer, extra=extra_headers)
        req = urllib.request.Request(url, data=data, headers=headers, method=method)

        proxy_url: str | None = None
        if proxies:
            proxy_url = proxies[_PROXY_CURSOR % len(proxies)]
            _PROXY_CURSOR += 1

        try:
            if proxy_url or use_cookies:
                opener = _build_opener(url, proxy_url, use_cookies)
                ctx = opener.open(req, timeout=timeout)
            else:
                ctx = urllib.request.urlopen(req, timeout=timeout)
            with ctx as resp:
                raw_bytes = resp.read()
                resp_headers = {k.lower(): v for k, v in (resp.headers.items() if resp.headers else [])}
                body = _decompress_bytes(raw_bytes, resp_headers.get("content-encoding"))
                return HttpResponse(
                    status=getattr(resp, "status", 200),
                    url=getattr(resp, "url", url),
                    headers=resp_headers,
                    body=body,
                )
        except urllib.error.HTTPError as exc:
            if exc.code in RETRYABLE_HTTP_CODES and attempt < max_retries:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                wait = _parse_retry_after(retry_after, min(base_backoff * (2**attempt), 20.0))
                # If 403 on first attempt without proxies, retry once with a fresh UA + cookies
                if exc.code == 403 and not proxies and attempt >= 1:
                    raise
                if wait > 0:
                    time.sleep(wait)
                attempt += 1
                use_cookies = True
                continue
            raise
        except urllib.error.URLError:
            if attempt < max_retries:
                wait = min(base_backoff * (2**attempt), 15.0)
                if wait > 0:
                    time.sleep(wait)
                attempt += 1
                continue
            raise


def get_text(
    url: str,
    *,
    accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    referer: str | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 25,
    max_retries: int = 2,
    min_interval: float = 0.0,
    use_cookies: bool = False,
) -> str:
    return request_raw(
        url,
        method="GET",
        accept=accept,
        referer=referer,
        extra_headers=extra_headers,
        timeout=timeout,
        max_retries=max_retries,
        min_interval=min_interval,
        use_cookies=use_cookies,
    ).text("utf-8")


def get_json(
    url: str,
    *,
    referer: str | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 25,
    max_retries: int = 3,
    min_interval: float = 0.0,
    use_cookies: bool = False,
) -> Any:
    return request_raw(
        url,
        method="GET",
        accept="application/json, text/plain, */*",
        referer=referer,
        extra_headers=extra_headers,
        timeout=timeout,
        max_retries=max_retries,
        min_interval=min_interval,
        use_cookies=use_cookies,
    ).json()


def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    referer: str | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 25,
    max_retries: int = 3,
    min_interval: float = 0.0,
    use_cookies: bool = False,
) -> Any:
    hdrs = {"Content-Type": "application/json"}
    if extra_headers:
        hdrs.update(extra_headers)
    return request_raw(
        url,
        method="POST",
        data=json.dumps(payload).encode("utf-8"),
        accept="application/json, text/plain, */*",
        referer=referer,
        extra_headers=hdrs,
        timeout=timeout,
        max_retries=max_retries,
        min_interval=min_interval,
        use_cookies=use_cookies,
    ).json()
