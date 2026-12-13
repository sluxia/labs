"""Unit tests for UK Find a Tender Service (FTS) OCDS 1.1.5 connector and UnifiedTenderV1 normalization."""

from __future__ import annotations

import datetime
import inspect
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from email.message import Message
from pathlib import Path
from unittest import mock

VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(VENTURE_ROOT))

from sniper.connectors import UK_FTS_API_BASE, fetch_uk_contracts_finder, fetch_uk_find_a_tender
from sniper.engine import fetch_top_tenders, score_tender, upsert_tenders
from sniper.normalize import FX_TO_EUR, normalize_notice

SCHEMA_PATH = VENTURE_ROOT / "schema" / "tender.v1.schema.json"
REF_TODAY = datetime.date(2026, 12, 13)


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _make_ocds_release(
    *,
    ocid: str,
    release_id: str,
    date: str,
    tag: list[str],
    title: str,
    description: str,
    buyer_name: str = "NHS England",
    value_amount: float | None = 450000.0,
    value_currency: str = "GBP",
    end_date: str | None = "2027-01-20T12:00:00Z",
    items: list[dict] | None = None,
    documents: list[dict] | None = None,
    tender_id: str | None = None,
    tender_status: str = "active",
) -> dict:
    tender: dict = {
        "id": tender_id or release_id,
        "title": title,
        "description": description,
        "status": tender_status,
    }
    if value_amount is not None:
        tender["value"] = {"amount": value_amount, "currency": value_currency}
    if end_date is not None:
        tender["tenderPeriod"] = {"endDate": end_date}
    if items is not None:
        tender["items"] = items
    if documents is not None:
        tender["documents"] = documents

    return {
        "ocid": ocid,
        "id": release_id,
        "date": date,
        "tag": tag,
        "initiationType": "tender",
        "buyer": {"id": "GB-COH-0001", "name": buyer_name},
        "tender": tender,
    }


def _make_package(releases: list[dict], next_url: str | None = None) -> dict:
    pkg: dict = {
        "version": "1.1",
        "uri": "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages",
        "publishedDate": "2026-12-13T06:00:00Z",
        "publisher": {"name": "Cabinet Office"},
        "releases": releases,
    }
    if next_url:
        pkg["links"] = {"next": next_url}
    return pkg


class TestUKFindATenderConnector(unittest.TestCase):
    def test_request_url_omits_stages_and_uses_expected_params(self) -> None:
        requested_urls: list[str] = []

        def fake_urlopen(req, timeout=25):
            requested_urls.append(req.full_url)
            return _FakeHTTPResponse(_make_package([]))

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notices = fetch_uk_find_a_tender(
                days_back=14,
                limit=25,
                page_cooldown=0,
                today=REF_TODAY,
            )

        self.assertEqual(notices, [])
        self.assertEqual(len(requested_urls), 1)
        parsed = urllib.parse.urlparse(requested_urls[0])
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(f"{parsed.scheme}://{parsed.netloc}{parsed.path}", UK_FTS_API_BASE)
        self.assertNotIn("stages", qs, "Must NEVER pass stages= parameter to FTS API")
        self.assertNotIn("stages=", requested_urls[0])
        self.assertEqual(qs.get("limit"), ["100"])
        self.assertEqual(qs.get("updatedFrom"), ["2026-11-29T00:00:00"])

    def test_tag_filtering_keeps_tender_variants_and_drops_non_open_tags(self) -> None:
        releases = [
            _make_ocds_release(
                ocid="ocds-h6vhtk-0001",
                release_id="001001-2026",
                date="2026-12-10T09:00:00Z",
                tag=["tender"],
                title="Cloud Data Platform Modernisation",
                description="Managed cloud infrastructure and analytics delivery.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72222300"}}],
            ),
            _make_ocds_release(
                ocid="ocds-h6vhtk-0002",
                release_id="001002-2026",
                date="2026-12-11T09:00:00Z",
                tag=["tenderUpdate"],
                title="AI Solution for Clinical Triage",
                description="Machine learning platform for patient routing.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72212000"}}],
            ),
            _make_ocds_release(
                ocid="ocds-h6vhtk-0003",
                release_id="001003-2026",
                date="2026-12-12T09:00:00Z",
                tag=["tenderAmendment"],
                title="Enterprise Cybersecurity SOC Operations",
                description="24/7 cybersecurity monitoring and incident response.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72000000"}}],
            ),
            _make_ocds_release(
                ocid="ocds-h6vhtk-0004",
                release_id="001004-2026",
                date="2026-12-12T10:00:00Z",
                tag=["award"],
                title="Awarded Software Development Contract",
                description="Already awarded software contract.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72200000"}}],
            ),
            _make_ocds_release(
                ocid="ocds-h6vhtk-0005",
                release_id="001005-2026",
                date="2026-12-12T11:00:00Z",
                tag=["planning"],
                title="Preliminary Market Engagement for Cloud Platform",
                description="Early market engagement only.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72200000"}}],
            ),
            _make_ocds_release(
                ocid="ocds-h6vhtk-0006",
                release_id="001006-2026",
                date="2026-12-12T12:00:00Z",
                tag=["tender", "tenderCancellation"],
                title="Cancelled Cloud Migration Tender",
                description="This cloud tender has been cancelled.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72200000"}}],
            ),
        ]

        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(_make_package(releases))):
            notices = fetch_uk_find_a_tender(days_back=14, limit=25, page_cooldown=0, today=REF_TODAY)

        kept_ids = {n.external_id for n in notices}
        self.assertEqual(kept_ids, {"ocds-h6vhtk-0001", "ocds-h6vhtk-0002", "ocds-h6vhtk-0003"})

    def test_drops_expired_deadlines_and_keeps_future_and_today(self) -> None:
        releases = [
            _make_ocds_release(
                ocid="ocds-h6vhtk-expired",
                release_id="002001-2026",
                date="2026-12-01T09:00:00Z",
                tag=["tender"],
                title="Expired Cloud Software Procurement",
                description="Software development services.",
                end_date="2026-12-12T17:00:00Z",
            ),
            _make_ocds_release(
                ocid="ocds-h6vhtk-today",
                release_id="002002-2026",
                date="2026-12-05T09:00:00Z",
                tag=["tender"],
                title="Closing Today SaaS Portal",
                description="SaaS web application delivery.",
                end_date="2026-12-13T17:00:00Z",
            ),
            _make_ocds_release(
                ocid="ocds-h6vhtk-open",
                release_id="002003-2026",
                date="2026-12-10T09:00:00Z",
                tag=["tender"],
                title="Future Deadline API Platform",
                description="Open API integration layer.",
                end_date="2027-01-30T12:00:00Z",
            ),
        ]

        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(_make_package(releases))):
            notices = fetch_uk_find_a_tender(days_back=14, limit=25, page_cooldown=0, today=REF_TODAY)

        self.assertEqual({n.external_id for n in notices}, {"ocds-h6vhtk-today", "ocds-h6vhtk-open"})

    def test_word_boundary_it_filtering_and_cpv_matching(self) -> None:
        releases = [
            # False-positive trap: "rapid" contains "api", "capital" contains "api", non-IT CPV
            _make_ocds_release(
                ocid="ocds-h6vhtk-trap-non-it",
                release_id="003001-2026",
                date="2026-12-10T09:00:00Z",
                tag=["tender"],
                title="Rapid Capital Road Resurfacing Works",
                description="Civil engineering and asphalt maintenance for local highways.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "45233140"}}],
            ),
            # Matches via CPV 48* in additionalClassifications even without IT keywords in text
            _make_ocds_release(
                ocid="ocds-h6vhtk-cpv48",
                release_id="003002-2026",
                date="2026-12-10T10:00:00Z",
                tag=["tender"],
                title="Departmental Licensing Renewal Framework",
                description="Annual renewal of licences for regional offices.",
                items=[
                    {
                        "id": "1",
                        "classification": {"scheme": "CPV", "id": "79000000"},
                        "additionalClassifications": [
                            {"scheme": "CPV", "id": "48218000-9"},
                        ],
                    }
                ],
            ),
            # Matches via CPV 72* in items[].classification
            _make_ocds_release(
                ocid="ocds-h6vhtk-cpv72",
                release_id="003003-2026",
                date="2026-12-10T11:00:00Z",
                tag=["tender"],
                title="Digital Transformation Partner",
                description="Delivery partner for public service modernisation.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72262000-9"}}],
            ),
            # Matches via word-boundary IT keyword ("API") with non-IT CPV
            _make_ocds_release(
                ocid="ocds-h6vhtk-kw-api",
                release_id="003004-2026",
                date="2026-12-10T12:00:00Z",
                tag=["tender"],
                title="National Register API Integration",
                description="Build resilient REST API endpoints for external partners.",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "79410000"}}],
            ),
        ]

        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(_make_package(releases))):
            notices = fetch_uk_find_a_tender(days_back=14, limit=25, page_cooldown=0, today=REF_TODAY)

        by_id = {n.external_id: n for n in notices}
        self.assertNotIn("ocds-h6vhtk-trap-non-it", by_id)
        self.assertEqual(set(by_id.keys()), {"ocds-h6vhtk-cpv48", "ocds-h6vhtk-cpv72", "ocds-h6vhtk-kw-api"})
        # Check digit stripped cleanly from 48218000-9 -> 48218000 and 72262000-9 -> 72262000
        self.assertIn("48218000", by_id["ocds-h6vhtk-cpv48"].cpv_codes)
        self.assertIn("72262000", by_id["ocds-h6vhtk-cpv72"].cpv_codes)

    def test_deduplication_keeps_latest_release_and_honors_later_cancellation(self) -> None:
        page1 = _make_package(
            [
                # Newer amendment appears on page 1
                _make_ocds_release(
                    ocid="ocds-h6vhtk-dup",
                    release_id="004002-2026",
                    date="2026-12-12T15:00:00Z",
                    tag=["tenderAmendment"],
                    title="Cloud AI Analytics Platform (Amended)",
                    description="Updated scope and extended deadline.",
                    value_amount=750000.0,
                    end_date="2027-02-15T12:00:00Z",
                    documents=[{"url": "https://www.find-tender.service.gov.uk/Notice/004002-2026"}],
                ),
                # Earlier tender that gets cancelled on page 2
                _make_ocds_release(
                    ocid="ocds-h6vhtk-later-cancelled",
                    release_id="004010-2026",
                    date="2026-12-08T09:00:00Z",
                    tag=["tender"],
                    title="Legacy ERP Replacement",
                    description="Enterprise ERP software migration.",
                ),
            ],
            next_url=f"{UK_FTS_API_BASE}?cursor=page2&limit=100",
        )
        page2 = _make_package(
            [
                # Older release for same ocid appears on page 2 -> must NOT overwrite newer amendment
                _make_ocds_release(
                    ocid="ocds-h6vhtk-dup",
                    release_id="004001-2026",
                    date="2026-12-09T10:00:00Z",
                    tag=["tender"],
                    title="Cloud AI Analytics Platform (Original)",
                    description="Initial scope.",
                    value_amount=500000.0,
                    end_date="2027-01-15T12:00:00Z",
                ),
                # Later cancellation for ocds-h6vhtk-later-cancelled
                _make_ocds_release(
                    ocid="ocds-h6vhtk-later-cancelled",
                    release_id="004011-2026",
                    date="2026-12-12T16:00:00Z",
                    tag=["tenderCancellation"],
                    title="Legacy ERP Replacement",
                    description="Tender cancelled by contracting authority.",
                ),
            ]
        )

        responses = [_FakeHTTPResponse(page1), _FakeHTTPResponse(page2)]
        with mock.patch("urllib.request.urlopen", side_effect=responses):
            notices = fetch_uk_find_a_tender(days_back=14, limit=25, max_pages=4, page_cooldown=0, today=REF_TODAY)

        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].external_id, "ocds-h6vhtk-dup")
        self.assertEqual(notices[0].title, "Cloud AI Analytics Platform (Amended)")
        self.assertEqual(notices[0].estimated_value, 750000.0)
        self.assertEqual(notices[0].deadline_date, "2027-02-15")
        self.assertEqual(notices[0].source_url, "https://www.find-tender.service.gov.uk/Notice/004002-2026")

    def test_pagination_cap_and_429_retry_after_handling(self) -> None:
        calls: list[str] = []

        def fake_urlopen(req, timeout=25):
            calls.append(req.full_url)
            # Simulate 429 with Retry-After on the very first attempt
            if len(calls) == 1:
                hdrs = Message()
                hdrs["Retry-After"] = "0.01"
                raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", hdrs, io.BytesIO(b""))
            page_idx = len(calls) - 1
            return _FakeHTTPResponse(
                _make_package(
                    [
                        _make_ocds_release(
                            ocid=f"ocds-h6vhtk-page-{page_idx}",
                            release_id=f"00500{page_idx}-2026",
                            date=f"2026-12-1{min(page_idx, 2)}T10:00:00Z",
                            tag=["tender"],
                            title=f"Cloud Software Service Page {page_idx}",
                            description="Cloud software engineering.",
                        )
                    ],
                    next_url=f"{UK_FTS_API_BASE}?cursor=p{page_idx + 1}&limit=100",
                )
            )

        with (
            mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
            mock.patch("sniper.connectors.time.sleep") as mock_sleep,
        ):
            notices = fetch_uk_find_a_tender(days_back=14, limit=25, max_pages=4, page_cooldown=0.25, today=REF_TODAY)

        # 1 failed 429 attempt + 4 successful pages = 5 urlopen calls (capped at max_pages=4)
        self.assertEqual(len(calls), 5)
        self.assertEqual(len(notices), 4)
        # Verify Retry-After (0.01) + 3 inter-page cooldowns (0.25) were respected
        sleep_args = [c.args[0] for c in mock_sleep.call_args_list]
        self.assertIn(0.01, sleep_args)
        self.assertEqual(sleep_args.count(0.25), 3)

    def test_normalization_to_unified_tender_v1_and_schema_compliance(self) -> None:
        long_desc = " ".join(["Enterprise cloud platform and artificial intelligence automation"] * 30)
        rel = _make_ocds_release(
            ocid="ocds-h6vhtk-04f9a1",
            release_id="012345-2026",
            tender_id="012345-2026",
            date="2026-12-11T08:30:00Z",
            tag=["tender"],
            title="AI & Cloud Data Platform Delivery",
            description=long_desc,
            buyer_name="Department for Science, Innovation and Technology",
            value_amount=500000.0,
            value_currency="GBP",
            end_date="2027-01-15T12:00:00Z",
            items=[
                {
                    "id": "1",
                    "classification": {"scheme": "CPV", "id": "72212000-4"},
                    "additionalClassifications": [{"scheme": "CPV", "id": "48000000"}],
                }
            ],
            documents=[],
        )

        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(_make_package([rel]))):
            notices = fetch_uk_find_a_tender(days_back=14, limit=10, page_cooldown=0, today=REF_TODAY)

        self.assertEqual(len(notices), 1)
        notice = notices[0]
        self.assertEqual(notice.source, "UK_FTS")
        self.assertEqual(notice.source_url, "https://www.find-tender.service.gov.uk/Notice/012345-2026")
        # Clean word-boundary truncation (ends with ellipsis, no mid-word cut)
        self.assertLessEqual(len(notice.summary), 1200)
        self.assertTrue(notice.summary.endswith("…"))

        fit_score, reasons = score_tender(notice, today=REF_TODAY)
        self.assertGreaterEqual(fit_score, 75)

        record = normalize_notice(notice, fit_score=fit_score, score_reasons=reasons, today=REF_TODAY)
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

        self.assertIn("uk_fts", schema["properties"]["source"]["enum"])
        for req_key in schema["required"]:
            self.assertIn(req_key, record, f"Missing required UnifiedTenderV1 key: {req_key}")

        self.assertEqual(record["source"], "uk_fts")
        self.assertEqual(record["uid"], "uk_fts:ocds-h6vhtk-04f9a1")
        self.assertEqual(record["region"], "UK")
        self.assertEqual(record["country_code"], "GB")
        self.assertEqual(record["country_name"], "United Kingdom")
        self.assertEqual(record["language"], "en")
        self.assertEqual(record["budget"]["currency"], "GBP")
        self.assertEqual(record["budget"]["amount"], 500000.0)
        self.assertEqual(record["budget"]["amount_eur"], round(500000.0 * FX_TO_EUR["GBP"], 2))
        self.assertEqual(record["budget"]["band"], "mid")
        self.assertEqual(record["taxonomy"]["cpv_codes"], ["48000000", "72212000"])
        self.assertIn("ai-ml", record["taxonomy"]["categories"])
        self.assertIn("cloud-infra", record["taxonomy"]["categories"])

        # Verify SQLite upsert & query integration
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "tenders.sqlite3"
            stats = upsert_tenders(notices, db_path=db_path, today=REF_TODAY)
            self.assertEqual(stats["stored"], 1)
            top = fetch_top_tenders(db_path=db_path, limit=10, min_score=35)
            self.assertEqual(len(top), 1)
            self.assertEqual(top[0]["source"], "uk_fts")
            self.assertEqual(top[0]["uid"], "uk_fts:ocds-h6vhtk-04f9a1")

    def test_default_parameters_and_45_page_pagination_cap(self) -> None:
        sig = inspect.signature(fetch_uk_find_a_tender)
        self.assertEqual(sig.parameters["days_back"].default, 60)
        self.assertEqual(sig.parameters["limit"].default, 120)
        self.assertEqual(sig.parameters["max_pages"].default, 45)
        self.assertEqual(sig.parameters["page_cooldown"].default, 0.25)

        calls: list[str] = []

        def fake_urlopen(req, timeout=25):
            calls.append(req.full_url)
            page_idx = len(calls)
            # 3 IT notices per page -> 45 pages * 3 = 135 releases -> capped at default limit=120
            releases = [
                _make_ocds_release(
                    ocid=f"ocds-h6vhtk-p{page_idx}-i{i}",
                    release_id=f"{page_idx:03d}{i:03d}-2026",
                    date="2026-12-12T10:00:00Z",
                    tag=["tender"],
                    title=f"Cloud Software Platform P{page_idx}-{i}",
                    description="Cloud software engineering services.",
                    items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72200000"}}],
                )
                for i in range(3)
            ]
            return _FakeHTTPResponse(
                _make_package(
                    releases,
                    next_url=f"{UK_FTS_API_BASE}?cursor=p{page_idx + 1}&limit=100",
                )
            )

        with (
            mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
            mock.patch("sniper.connectors.time.sleep") as mock_sleep,
        ):
            notices = fetch_uk_find_a_tender(today=REF_TODAY)

        # Default max_pages=45, default limit=120, default days_back=60, default page_cooldown=0.25
        self.assertEqual(len(calls), 45)
        self.assertEqual(len(notices), 120)
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(calls[0]).query)
        self.assertEqual(qs.get("updatedFrom"), ["2026-10-14T00:00:00"])
        sleep_args = [c.args[0] for c in mock_sleep.call_args_list]
        self.assertEqual(sleep_args, [0.25] * 44)


class TestUKContractsFinderConnector(unittest.TestCase):
    def test_defaults_and_expired_deadline_filtering(self) -> None:
        sig = inspect.signature(fetch_uk_contracts_finder)
        self.assertEqual(sig.parameters["days_back"].default, 60)
        self.assertEqual(sig.parameters["limit"].default, 120)
        self.assertEqual(sig.parameters["max_pages"].default, 15)
        self.assertEqual(sig.parameters["page_cooldown"].default, 0.20)

        requested_urls: list[str] = []
        releases = [
            _make_ocds_release(
                ocid="ocds-b5fd17-expired",
                release_id="cf-001",
                date="2026-11-20T09:00:00Z",
                tag=["tender"],
                title="Expired Cloud Software Portal",
                description="Cloud software delivery.",
                end_date="2026-12-12T17:00:00Z",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72200000"}}],
            ),
            _make_ocds_release(
                ocid="ocds-b5fd17-today",
                release_id="cf-002",
                date="2026-12-01T09:00:00Z",
                tag=["tender"],
                title="Closing Today SaaS Analytics",
                description="SaaS data analytics platform.",
                end_date="2026-12-13T17:00:00Z",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72212000-4"}}],
            ),
            _make_ocds_release(
                ocid="ocds-b5fd17-open",
                release_id="cf-003",
                date="2026-12-10T09:00:00Z",
                tag=["tender"],
                title="Future Deadline Cybersecurity Platform",
                description="Managed cybersecurity monitoring.",
                end_date="2027-01-25T12:00:00Z",
                items=[{"id": "1", "classification": {"scheme": "CPV", "id": "48000000"}}],
            ),
        ]

        def fake_urlopen(req, timeout=25):
            requested_urls.append(req.full_url)
            return _FakeHTTPResponse({"releases": releases})

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notices = fetch_uk_contracts_finder(page_cooldown=0, today=REF_TODAY)

        self.assertEqual(len(requested_urls), 1)
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(requested_urls[0]).query)
        self.assertEqual(qs.get("size"), ["100"])
        self.assertEqual(qs.get("publishedFrom"), ["2026-10-14T00:00:00Z"])
        self.assertEqual({n.external_id for n in notices}, {"ocds-b5fd17-today", "ocds-b5fd17-open"})

    def test_links_next_pagination_caps_at_max_pages_and_deduplicates(self) -> None:
        cf_base = "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search"
        calls: list[str] = []

        def fake_urlopen(req, timeout=25):
            calls.append(req.full_url)
            page_idx = len(calls)
            releases = [
                _make_ocds_release(
                    ocid=f"ocds-b5fd17-p{page_idx}",
                    release_id=f"cf-p{page_idx}",
                    date="2026-12-10T10:00:00Z",
                    tag=["tender"],
                    title=f"UK Cloud Service Page {page_idx}",
                    description="Cloud software development.",
                    end_date="2027-01-20T12:00:00Z",
                    items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72200000"}}],
                ),
                # Duplicate OCID repeated across pages should only be kept once
                _make_ocds_release(
                    ocid="ocds-b5fd17-shared",
                    release_id="cf-shared",
                    date="2026-12-10T10:00:00Z",
                    tag=["tender"],
                    title="Shared DevOps Platform",
                    description="DevOps platform engineering.",
                    end_date="2027-01-22T12:00:00Z",
                    items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72000000"}}],
                ),
            ]
            return _FakeHTTPResponse(
                {
                    "releases": releases,
                    "links": {"next": f"{cf_base}?cursor=page{page_idx + 1}&size=100"},
                }
            )

        with (
            mock.patch("urllib.request.urlopen", side_effect=fake_urlopen),
            mock.patch("sniper.connectors.time.sleep") as mock_sleep,
        ):
            notices = fetch_uk_contracts_finder(limit=40, max_pages=3, page_cooldown=0.2, today=REF_TODAY)

        self.assertEqual(len(calls), 3)
        # 3 unique page notices + 1 deduplicated shared notice = 4
        self.assertEqual(len(notices), 4)
        self.assertEqual(
            {n.external_id for n in notices},
            {"ocds-b5fd17-p1", "ocds-b5fd17-p2", "ocds-b5fd17-p3", "ocds-b5fd17-shared"},
        )
        sleep_args = [c.args[0] for c in mock_sleep.call_args_list]
        self.assertEqual(sleep_args, [0.2, 0.2])

    def test_links_next_stops_early_when_limit_reached(self) -> None:
        cf_base = "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search"
        calls: list[str] = []

        def fake_urlopen(req, timeout=25):
            calls.append(req.full_url)
            releases = [
                _make_ocds_release(
                    ocid=f"ocds-b5fd17-early-{i}",
                    release_id=f"cf-early-{i}",
                    date="2026-12-10T10:00:00Z",
                    tag=["tender"],
                    title=f"AI Software Tender {i}",
                    description="Software development services.",
                    end_date="2027-01-20T12:00:00Z",
                    items=[{"id": "1", "classification": {"scheme": "CPV", "id": "72200000"}}],
                )
                for i in range(3)
            ]
            return _FakeHTTPResponse(
                {
                    "releases": releases,
                    "links": {"next": f"{cf_base}?cursor=page2&size=100"},
                }
            )

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notices = fetch_uk_contracts_finder(limit=2, max_pages=3, page_cooldown=0, today=REF_TODAY)

        self.assertEqual(len(calls), 1)
        self.assertEqual(len(notices), 2)


if __name__ == "__main__":
    unittest.main()
