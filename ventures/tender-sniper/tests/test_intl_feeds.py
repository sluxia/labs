"""Unit tests for Phase 1 international English feeds: EU TED (EN + IE), AusTender (AU RSS), and CanadaBuys (CA)."""

from __future__ import annotations

import datetime
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(VENTURE_ROOT))

import cli
from sniper.connectors import (
    AU_AUSTENDER_RSS_URL,
    CA_CANADABUYS_CSV_URL,
    _parse_austender_detail_html,
    _parse_austender_rss,
    fetch_au_austender,
    fetch_ca_canadabuys,
    fetch_eu_ted,
    fetch_ie_ted,
)
from sniper.engine import export_json_db, score_tender, upsert_tenders
from sniper.normalize import FX_TO_EUR, normalize_notice

SCHEMA_PATH = VENTURE_ROOT / "schema" / "tender.v1.schema.json"
REF_TODAY = datetime.date(2026, 12, 13)


class _FakeBytesResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeBytesResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class _FakeJSONResponse(_FakeBytesResponse):
    def __init__(self, payload: dict) -> None:
        super().__init__(json.dumps(payload).encode("utf-8"))


class _FakeTextResponse(_FakeBytesResponse):
    def __init__(self, text: str) -> None:
        super().__init__(text.encode("utf-8"))


class _FakeCSVStreamResponse:
    """Simulates a streaming HTTPResponse yielding UTF-8 encoded lines."""

    def __init__(self, csv_text: str) -> None:
        self._lines = [line.encode("utf-8") for line in csv_text.splitlines(keepends=True)]

    def __iter__(self):
        return iter(self._lines)

    def __enter__(self) -> _FakeCSVStreamResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _validate_against_schema(record: dict) -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    for req_key in schema["required"]:
        if req_key not in record:
            raise AssertionError(f"Missing required schema key: {req_key}")
    props = schema["properties"]
    if record["source"] not in props["source"]["enum"]:
        raise AssertionError(f"Invalid source {record['source']!r}")
    if record["region"] not in props["region"]["enum"]:
        raise AssertionError(f"Invalid region {record['region']!r}")
    if record["status"] not in props["status"]["enum"]:
        raise AssertionError(f"Invalid status {record['status']!r}")
    if record["verdict"] not in props["verdict"]["enum"]:
        raise AssertionError(f"Invalid verdict {record['verdict']!r}")


class TestEuAndIeTedFeeds(unittest.TestCase):
    def test_wildcard_cpv_query_keeps_english_and_drops_non_english_only(self) -> None:
        captured_payloads: list[dict] = []
        payload = {
            "notices": [
                {
                    "publication-number": "100001-2026",
                    "notice-title": {"eng": "Cloud Data Platform Modernization", "deu": "Cloud-Datenplattform"},
                    "buyer-name": {"eng": "European Medicines Agency"},
                    "buyer-country": ["NLD"],
                    "publication-date": "2026-12-10",
                    "deadline-receipt-tender-date-lot": "2027-01-20",
                    "estimated-value-glo": 350000,
                    "estimated-value-cur-glo": ["EUR"],
                    "classification-cpv": ["72222300"],
                    "description-glo": {"eng": "Delivery of managed cloud analytics and API services."},
                },
                {
                    "publication-number": "100002-2026",
                    "notice-title": "HSE Digital Patient Portal Development",
                    "buyer-name": "Health Service Executive Ireland",
                    "buyer-country": ["IRL"],
                    "publication-date": "2026-12-11",
                    "deadline-receipt-tender-date-lot": "2027-01-25",
                    "estimated-value-glo": 220000,
                    "estimated-value-cur-glo": "EUR",
                    "classification-cpv": ["72212000"],
                    "description-glo": "Custom web application and cloud hosting for clinical workflows.",
                },
                {
                    "publication-number": "100003-2026",
                    "notice-title": {"ron": "Servicii de dezvoltare software pentru administratie"},
                    "buyer-name": {"ron": "Primaria Cluj"},
                    "buyer-country": ["ROU"],
                    "publication-date": "2026-12-10",
                    "deadline-receipt-tender-date-lot": "2027-01-22",
                    "estimated-value-glo": 180000,
                    "estimated-value-cur-glo": ["RON"],
                    "classification-cpv": ["72000000"],
                    "description-glo": {"ron": "Dezvoltare aplicatie web."},
                },
                {
                    "publication-number": "100004-2026",
                    "notice-title": {"deu": "Einfuehrung einer Cloud-Plattform"},
                    "buyer-name": {"deu": "Stadt Muenchen"},
                    "buyer-country": ["DEU"],
                    "publication-date": "2026-12-10",
                    "deadline-receipt-tender-date-lot": "2027-01-28",
                    "estimated-value-glo": 500000,
                    "estimated-value-cur-glo": ["EUR"],
                    "classification-cpv": ["72000000"],
                    "description-glo": {"deu": "Betrieb und Wartung."},
                },
                {
                    "publication-number": "100005-2026",
                    "notice-title": {"eng": "Expired English IT Notice"},
                    "buyer-name": {"eng": "Dublin City Council"},
                    "buyer-country": ["IRL"],
                    "publication-date": "2026-11-20",
                    "deadline-receipt-tender-date-lot": "2026-12-12",
                    "estimated-value-glo": 120000,
                    "estimated-value-cur-glo": ["EUR"],
                    "classification-cpv": ["72000000"],
                    "description-glo": {"eng": "Expired software tender."},
                },
            ]
        }

        def fake_urlopen(req, timeout=25):
            captured_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeJSONResponse(payload)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notices = fetch_eu_ted(days_back=30, limit=40, today=REF_TODAY)

        self.assertEqual(len(captured_payloads), 1)
        sent_query = captured_payloads[0]["query"]
        self.assertIn("(classification-cpv=72* OR classification-cpv=48*)", sent_query)
        self.assertIn("publication-date>=20261113", sent_query)
        self.assertNotIn("buyer-country=", sent_query)
        self.assertEqual(captured_payloads[0]["limit"], 200)

        ids = [n.external_id for n in notices]
        self.assertEqual(ids, ["100001-2026", "100002-2026"])
        for n in notices:
            self.assertEqual(n.raw_language, "eng")
            fit_score, reasons = score_tender(n, today=REF_TODAY)
            rec = normalize_notice(n, fit_score=fit_score, score_reasons=reasons, today=REF_TODAY)
            self.assertEqual(rec["language"], "en")
            self.assertEqual(rec["source"], "eu_ted")
            _validate_against_schema(rec)

        ie_rec = normalize_notice(notices[1], fit_score=80, score_reasons=["test"], today=REF_TODAY)
        self.assertEqual(ie_rec["country_code"], "IE")
        self.assertEqual(ie_rec["region"], "EU")

    def test_fetch_ie_ted_filters_buyer_country_irl_with_45_day_floor(self) -> None:
        captured_payloads: list[dict] = []
        payload = {
            "notices": [
                {
                    "publication-number": "200001-2026",
                    "notice-title": {"eng": "Irish Revenue Cloud Analytics Platform"},
                    "buyer-name": {"eng": "Office of the Revenue Commissioners"},
                    "buyer-country": ["IRL"],
                    "publication-date": "2026-11-15",
                    "deadline-receipt-tender-date-lot": "2027-01-30",
                    "estimated-value-glo": 420000,
                    "estimated-value-cur-glo": ["EUR"],
                    "classification-cpv": ["72262000"],
                    "description-glo": {"eng": "Cloud data platform and software engineering services."},
                }
            ]
        }

        def fake_urlopen(req, timeout=25):
            captured_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeJSONResponse(payload)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notices = fetch_ie_ted(days_back=14, limit=30, today=REF_TODAY)

        self.assertEqual(len(captured_payloads), 1)
        sent_query = captured_payloads[0]["query"]
        self.assertIn("(classification-cpv=72* OR classification-cpv=48*)", sent_query)
        self.assertIn("AND buyer-country=IRL", sent_query)
        # 45-day floor from 2026-12-13 -> 2026-10-29
        self.assertIn("publication-date>=20261029", sent_query)
        self.assertEqual(captured_payloads[0]["limit"], 150)
        self.assertEqual([n.external_id for n in notices], ["200001-2026"])
        self.assertEqual(notices[0].country, "IRL")

    def test_non_english_description_falls_back_to_english_title(self) -> None:
        long_title = "Enterprise Cloud Security Platform " + "word " * 300
        payload = {
            "notices": [
                {
                    "publication-number": "100009-2026",
                    "notice-title": {"eng": long_title},
                    "buyer-name": {"eng": "EU Agency"},
                    "buyer-country": ["BEL"],
                    "publication-date": "2026-12-12",
                    "deadline-receipt-tender-date-lot": "2027-02-01",
                    "classification-cpv": ["72000000"],
                    "description-glo": {"deu": "Nur deutsche Beschreibung"},
                }
            ]
        }
        with mock.patch("urllib.request.urlopen", return_value=_FakeJSONResponse(payload)):
            notices = fetch_eu_ted(days_back=14, limit=10, today=REF_TODAY)

        self.assertEqual(len(notices), 1)
        self.assertNotIn("deutsche", notices[0].summary)
        self.assertLessEqual(len(notices[0].summary), 1200)
        self.assertTrue(notices[0].summary.endswith("…"))


class TestAuAusTenderConnector(unittest.TestCase):
    SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>AusTender Current ATM Feed</title>
    <item>
      <title>DTA-2026-001: National Cloud &amp; AI Analytics Platform</title>
      <link>https://www.tenders.gov.au/Atm/Show/11111111-1111-1111-1111-111111111111</link>
      <description>Design and build a secure SaaS data platform for government reporting.</description>
      <pubDate>Thu, 10 Dec 2026 02:00:00 +0000</pubDate>
    </item>
    <item>
      <title>Cybersecurity Operations &amp; Network Monitoring</title>
      <link>https://www.tenders.gov.au/Atm/Show/22222222-2222-2222-2222-222222222222</link>
      <description>Managed cyber defense and ICT monitoring services.</description>
      <pubDate>Fri, 11 Dec 2026 04:00:00 +0000</pubDate>
    </item>
    <item>
      <title>INFRA-2026-003: Capital Works Road Paving</title>
      <link>https://www.tenders.gov.au/Atm/Show/33333333-3333-3333-3333-333333333333</link>
      <description>Strict compliance required for rural asphalt resurfacing; paint it properly.</description>
      <pubDate>Fri, 11 Dec 2026 05:00:00 +0000</pubDate>
    </item>
    <item>
      <title>SA-2026-004: Expired Cloud Software Tender</title>
      <link>https://www.tenders.gov.au/Atm/Show/44444444-4444-4444-4444-444444444444</link>
      <description>Cloud software development for legacy migration.</description>
      <pubDate>Tue, 01 Dec 2026 02:00:00 +0000</pubDate>
    </item>
    <item>
      <title>OLD-2026-005: Very Old Software Tender</title>
      <link>https://www.tenders.gov.au/Atm/Show/55555555-5555-5555-5555-555555555555</link>
      <description>Software platform outside days_back window.</description>
      <pubDate>Mon, 01 Sep 2026 02:00:00 +0000</pubDate>
    </item>
  </channel>
</rss>
"""

    DETAIL_HTML_ACTIVE = """
<html><body>
  <div class="list-desc"><span>Agency:</span><div class="list-desc-inner">Digital Transformation Agency</div></div>
  <div class="list-desc"><span>Category:</span><div class="list-desc-inner">43230000 - Software; 81111500 - Software or hardware engineering</div></div>
  <div class="list-desc"><span>Close Date &amp; Time:</span><div class="list-desc-inner">30-Jan-2027 2:00 pm (ACT Local Time)</div></div>
  <div class="list-desc"><span>Description:</span><div class="list-desc-inner"><p>Full multi-year cloud and AI analytics modernization program for federal agencies.</p></div></div>
</body></html>
"""

    DETAIL_HTML_EXPIRED = """
<html><body>
  <div class="list-desc"><span>Agency:</span><div class="list-desc-inner">Services Australia</div></div>
  <div class="list-desc"><span>Category:</span><div class="list-desc-inner">43230000 - Software</div></div>
  <div class="list-desc"><span>Close Date &amp; Time:</span><div class="list-desc-inner">12-Dec-2026 5:00 pm (ACT Local Time)</div></div>
  <div class="list-desc"><span>Description:</span><div class="list-desc-inner">Expired cloud software tender.</div></div>
</body></html>
"""

    def test_helpers_parse_rss_and_detail_html(self) -> None:
        items = _parse_austender_rss(self.SAMPLE_RSS)
        self.assertEqual(len(items), 5)
        self.assertEqual(items[0]["external_id"], "DTA-2026-001")
        self.assertEqual(items[0]["title"], "National Cloud & AI Analytics Platform")
        self.assertEqual(items[0]["published_date"], "2026-12-10")
        self.assertEqual(items[1]["external_id"], "22222222-2222-2222-2222-222222222222")

        detail = _parse_austender_detail_html(self.DETAIL_HTML_ACTIVE)
        self.assertEqual(detail["buyer_name"], "Digital Transformation Agency")
        self.assertEqual(detail["cpv_codes"], ["43230000", "81111500"])
        self.assertEqual(detail["deadline_date"], "2027-01-30")
        self.assertIn("Full multi-year cloud and AI analytics", detail["description"])

    def test_rss_enrichment_fail_soft_and_expired_drop(self) -> None:
        requested_urls: list[str] = []

        def fake_urlopen(req, timeout=25):
            url = req.full_url
            requested_urls.append(url)
            if url == AU_AUSTENDER_RSS_URL:
                return _FakeTextResponse(self.SAMPLE_RSS)
            if "11111111" in url:
                return _FakeTextResponse(self.DETAIL_HTML_ACTIVE)
            if "22222222" in url:
                raise urllib.error.URLError("detail page timeout")
            if "44444444" in url:
                return _FakeTextResponse(self.DETAIL_HTML_EXPIRED)
            raise AssertionError(f"Unexpected URL fetched: {url}")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notices = fetch_au_austender(
                days_back=30,
                limit=40,
                today=REF_TODAY,
                enrich_details=True,
                detail_cooldown=0.0,
            )

        # RSS fetched once; detail pages fetched only for IT-matched in-window candidates (not INFRA or OLD)
        self.assertEqual(requested_urls[0], AU_AUSTENDER_RSS_URL)
        self.assertEqual(len(requested_urls), 4)
        self.assertEqual([n.external_id for n in notices], ["DTA-2026-001", "22222222-2222-2222-2222-222222222222"])

        # First notice enriched from detail HTML
        self.assertEqual(notices[0].buyer_name, "Digital Transformation Agency")
        self.assertEqual(notices[0].deadline_date, "2027-01-30")
        self.assertEqual(notices[0].cpv_codes, ["43230000", "81111500"])
        self.assertIn("Full multi-year cloud and AI analytics", notices[0].summary)

        # Second notice failed detail fetch -> clean fail-soft fallback to RSS fields
        self.assertEqual(notices[1].buyer_name, "Australian Government Agency")
        self.assertIsNone(notices[1].deadline_date)
        self.assertEqual(notices[1].published_date, "2026-12-11")
        self.assertIn("Managed cyber defense", notices[1].summary)

        # Normalize & validate against schema
        fit_score, reasons = score_tender(notices[0], today=REF_TODAY)
        rec = normalize_notice(notices[0], fit_score=fit_score, score_reasons=reasons, today=REF_TODAY)
        self.assertEqual(rec["source"], "au_austender")
        self.assertEqual(rec["region"], "AU")
        self.assertEqual(rec["country_code"], "AU")
        self.assertEqual(rec["country_name"], "Australia")
        self.assertEqual(rec["language"], "en")
        _validate_against_schema(rec)


class TestCaCanadaBuysConnector(unittest.TestCase):
    def test_csv_streaming_90_day_window_sorting_and_cad_normalization(self) -> None:
        csv_content = (
            "\ufeff"
            "referenceNumber-numeroReference,title-titre-eng,title-titre-fra,"
            "tenderDescription-descriptionAppelOffres-eng,tenderStatus-statutAppelOffres-eng,"
            "publicationDate-datePublication,tenderClosingDate-appelOffresDateCloture,"
            "unspsc,gsin-nibs,procurementEntityName-nomEntiteAchats-eng,"
            "estimatedValue-valeurEstimee,currency-devise,noticeURL-URLavis-eng\n"
            'PW-26-001,"AI & Cloud Modernization Portal","Portail IA",'
            '"Build a generative AI and cloud SaaS web application.",Open,'
            '2026-12-10,2027-01-25T14:00:00-05:00,*43230000,D302A,'
            '"Shared Services Canada","250,000",CAD,'
            'https://canadabuys.canada.ca/en/tender-opportunities/tender-notice/PW-26-001\n'
            'PW-26-002,"Enterprise Systems Support","Soutien",'
            '"Ongoing maintenance for departmental systems.",Open,'
            '2026-12-11,2027-02-05T14:00:00-05:00,,N7030,'
            '"Treasury Board Secretariat",100000,CAD,\n'
            'PW-26-060,"Long-Running Open Digital Transformation RFP","Transformation",'
            '"Published 60 days ago but still open for cloud software delivery.",Open,'
            '2026-10-14,2027-01-15T14:00:00-05:00,43230000,D302A,'
            '"Innovation Science and Economic Development Canada",400000,CAD,\n'
            'PW-26-100,"Too Old Open Software RFP","Ancien",'
            '"Published 100 days ago outside 90-day open window.",Open,'
            '2026-09-01,2027-01-15T14:00:00-05:00,43230000,D302A,'
            '"Shared Services Canada",200000,CAD,\n'
            'PW-26-003,"","Avis uniquement en francais",'
            '"",Open,2026-12-11,2027-02-05,43230000,D302A,'
            '"Services publics",150000,CAD,\n'
            'PW-26-004,"Capital Building Snow Removal","Deneigement",'
            '"Strict rapid winter clearing at capital offices.",Open,'
            '2026-12-11,2027-02-05,72101500,S218,'
            '"Public Services and Procurement Canada",80000,CAD,\n'
            'PW-26-005,"Expired Cloud Platform","Expire",'
            '"Cloud software delivery.",Open,'
            '2026-12-05,2026-12-12T14:00:00-05:00,43230000,D302A,'
            '"Health Canada",120000,CAD,\n'
            'PW-26-006,"Closed Cybersecurity Audit","Ferme",'
            '"Cybersecurity audit.",Closed,'
            '2026-12-11,2027-02-01,81111500,D307A,'
            '"Health Canada",120000,CAD,\n'
        )
        requested_urls: list[str] = []

        def fake_urlopen(req, timeout=30):
            requested_urls.append(req.full_url)
            return _FakeCSVStreamResponse(csv_content)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notices = fetch_ca_canadabuys(days_back=30, limit=40, today=REF_TODAY)

        self.assertEqual(requested_urls, [CA_CANADABUYS_CSV_URL])
        # Newest first: PW-26-002 (Dec 11), PW-26-001 (Dec 10), PW-26-060 (Oct 14, kept by 90-day floor)
        # Dropped: PW-26-100 (>90d), PW-26-003 (FR-only), PW-26-004 (non-IT), PW-26-005 (expired), PW-26-006 (closed)
        self.assertEqual([n.external_id for n in notices], ["PW-26-002", "PW-26-001", "PW-26-060"])

        pw1 = notices[1]
        fit_score, reasons = score_tender(pw1, today=REF_TODAY)
        rec = normalize_notice(pw1, fit_score=fit_score, score_reasons=reasons, today=REF_TODAY)
        self.assertEqual(rec["source"], "ca_canadabuys")
        self.assertEqual(rec["region"], "CA")
        self.assertEqual(rec["country_code"], "CA")
        self.assertEqual(rec["country_name"], "Canada")
        self.assertEqual(rec["language"], "en")
        self.assertEqual(rec["budget"]["currency"], "CAD")
        self.assertEqual(rec["budget"]["amount"], 250000.0)
        self.assertEqual(rec["budget"]["amount_eur"], round(250000.0 * FX_TO_EUR["CAD"], 2))
        self.assertEqual(rec["budget"]["amount_eur"], 170000.0)
        self.assertEqual(rec["budget"]["band"], "sme")
        self.assertIn("ai-ml", rec["taxonomy"]["categories"])
        _validate_against_schema(rec)


class TestPhase1PipelineWiring(unittest.TestCase):
    def test_cli_phase_1_connectors_include_ie_ted_exclude_us_sam_and_track_source_counts(self) -> None:
        connector_names = [name for name, _ in cli.PHASE_1_CONNECTORS]
        self.assertEqual(
            connector_names,
            ["EU_TED", "IE_TED", "UK_FTS", "UK_CF", "AU_AUSTENDER", "CA_CANADABUYS"],
        )
        self.assertNotIn("US_SAM", connector_names)

        def failing_connector(days_back: int = 30, limit: int = 40):
            raise urllib.error.URLError("network egress blocked")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            patched = tuple((name, failing_connector) for name, _ in cli.PHASE_1_CONNECTORS)
            with mock.patch.object(cli, "PHASE_1_CONNECTORS", patched):
                res = cli.run_pipeline(
                    days_back=30,
                    limit=40,
                    db_path=tmp / "tenders.sqlite3",
                    out_dir=tmp / "output",
                )

            self.assertEqual(res["fetched"], 0)
            self.assertEqual(len(res["errors"]), 6)
            self.assertEqual(
                res["counts_by_source"],
                {
                    "EU_TED": 0,
                    "IE_TED": 0,
                    "UK_FTS": 0,
                    "UK_CF": 0,
                    "AU_AUSTENDER": 0,
                    "CA_CANADABUYS": 0,
                },
            )
            self.assertIn("au", res["counts_by_region"])
            self.assertIn("ca", res["counts_by_region"])
            self.assertTrue((tmp / "output" / "data" / "v1" / "by-region" / "au.json").exists())
            self.assertTrue((tmp / "output" / "data" / "v1" / "by-region" / "ca.json").exists())

    def test_sqlite_and_json_db_export_for_au_rss(self) -> None:
        au_rss = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item>
    <title>ADHA-900: Cloud API Gateway Platform</title>
    <link>https://www.tenders.gov.au/Atm/Show/99999999-9999-9999-9999-999999999999</link>
    <description>Managed cloud API gateway for digital health exchange.</description>
    <pubDate>Fri, 11 Dec 2026 00:00:00 +0000</pubDate>
  </item>
</channel></rss>
"""
        au_detail = """
<html><body>
  <div class="list-desc"><span>Agency:</span><div class="list-desc-inner">Australian Digital Health Agency</div></div>
  <div class="list-desc"><span>Category:</span><div class="list-desc-inner">43230000 - Software</div></div>
  <div class="list-desc"><span>Close Date &amp; Time:</span><div class="list-desc-inner">20-Jan-2027 2:00 pm</div></div>
  <div class="list-desc"><span>Description:</span><div class="list-desc-inner">Managed cloud API gateway and software integration services.</div></div>
</body></html>
"""

        def fake_urlopen(req, timeout=25):
            if req.full_url == AU_AUSTENDER_RSS_URL:
                return _FakeTextResponse(au_rss)
            return _FakeTextResponse(au_detail)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            au_notices = fetch_au_austender(days_back=30, limit=10, today=REF_TODAY, detail_cooldown=0.0)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = tmp / "tenders.sqlite3"
            stats = upsert_tenders(au_notices, db_path=db_path, today=REF_TODAY)
            self.assertEqual(stats["stored"], 1)
            manifest = export_json_db(db_path=db_path, data_dir=tmp / "data", min_score=35)
            self.assertEqual(manifest["counts_by_region"]["au"], 1)
            au_exported = json.loads((tmp / "data" / "v1" / "by-region" / "au.json").read_text(encoding="utf-8"))
            self.assertEqual(len(au_exported), 1)
            self.assertEqual(au_exported[0]["source"], "au_austender")
            self.assertEqual(au_exported[0]["buyer"]["name"], "Australian Digital Health Agency")


if __name__ == "__main__":
    unittest.main()
