"""Unit tests for Phase 1 international English feeds: EU TED (EN + IE), AusTender (AU), and CanadaBuys (CA)."""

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
    AU_AUSTENDER_API_BASE,
    CA_CANADABUYS_CSV_URL,
    fetch_au_austender,
    fetch_ca_canadabuys,
    fetch_eu_ted,
)
from sniper.engine import export_json_db, score_tender, upsert_tenders
from sniper.normalize import FX_TO_EUR, normalize_notice

SCHEMA_PATH = VENTURE_ROOT / "schema" / "tender.v1.schema.json"
REF_TODAY = datetime.date(2026, 12, 13)


class _FakeJSONResponse:
    def __init__(self, payload: dict) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeJSONResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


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


class TestEuTedEnglishOnlyFilter(unittest.TestCase):
    def test_keeps_english_and_ireland_and_drops_non_english_only(self) -> None:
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

        with mock.patch("urllib.request.urlopen", return_value=_FakeJSONResponse(payload)):
            notices = fetch_eu_ted(days_back=14, limit=25, today=REF_TODAY)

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
    def test_request_url_filtering_and_aud_normalization(self) -> None:
        requested_urls: list[str] = []
        payload = {
            "releases": [
                {
                    "ocid": "ocds-958237-ATM-001",
                    "id": "ATM-001",
                    "date": "2026-12-10T02:00:00Z",
                    "tag": ["tender"],
                    "buyer": {"name": "Digital Transformation Agency"},
                    "tender": {
                        "id": "ATM-001",
                        "title": "National Cloud & AI Analytics Platform",
                        "description": "Design and build a secure SaaS data platform for government reporting.",
                        "status": "active",
                        "value": {"amount": 500000, "currency": "AUD"},
                        "tenderPeriod": {"endDate": "2027-01-30T17:00:00Z"},
                        "items": [{"id": "1", "classification": {"scheme": "UNSPSC", "id": "43230000"}}],
                        "documents": [{"url": "https://www.tenders.gov.au/Atm/Show/ATM-001"}],
                    },
                },
                {
                    "ocid": "ocds-958237-ATM-002",
                    "id": "ATM-002",
                    "date": "2026-12-11T02:00:00Z",
                    "tag": ["tender"],
                    "parties": [{"name": "Australian Taxation Office", "roles": ["procuringEntity"]}],
                    "tender": {
                        "id": "ATM-002",
                        "title": "Managed Systems Integration",
                        "description": "Specialist consulting for legacy systems.",
                        "status": "active",
                        "value": {"amount": 200000, "currency": "AUD"},
                        "tenderPeriod": {"endDate": "2027-02-10T17:00:00Z"},
                        "items": [{"id": "1", "classification": {"scheme": "UNSPSC", "id": "81111500"}}],
                    },
                },
                {
                    # Word-boundary test: "capital" contains "api" and "strict" contains "ict" — MUST be dropped!
                    "ocid": "ocds-958237-ATM-003",
                    "id": "ATM-003",
                    "date": "2026-12-11T02:00:00Z",
                    "tag": ["tender"],
                    "buyer": {"name": "Department of Infrastructure"},
                    "tender": {
                        "id": "ATM-003",
                        "title": "Capital Works Road Paving",
                        "description": "Strict compliance required for rural asphalt resurfacing and therapist access.",
                        "status": "active",
                        "value": {"amount": 900000, "currency": "AUD"},
                        "tenderPeriod": {"endDate": "2027-02-15T17:00:00Z"},
                        "items": [{"id": "1", "classification": {"scheme": "UNSPSC", "id": "72141000"}}],
                    },
                },
                {
                    # Expired deadline — MUST be dropped!
                    "ocid": "ocds-958237-ATM-004",
                    "id": "ATM-004",
                    "date": "2026-12-01T02:00:00Z",
                    "tag": ["tender"],
                    "buyer": {"name": "Services Australia"},
                    "tender": {
                        "id": "ATM-004",
                        "title": "Expired Cloud Software Tender",
                        "description": "Cloud software development.",
                        "status": "active",
                        "value": {"amount": 100000, "currency": "AUD"},
                        "tenderPeriod": {"endDate": "2026-12-12T17:00:00Z"},
                        "items": [{"id": "1", "classification": {"scheme": "UNSPSC", "id": "43230000"}}],
                    },
                },
                {
                    # Cancelled status — MUST be dropped!
                    "ocid": "ocds-958237-ATM-005",
                    "id": "ATM-005",
                    "date": "2026-12-12T02:00:00Z",
                    "tag": ["tender"],
                    "buyer": {"name": "Services Australia"},
                    "tender": {
                        "id": "ATM-005",
                        "title": "Cancelled Cybersecurity SOC",
                        "description": "Cybersecurity operations.",
                        "status": "cancelled",
                        "tenderPeriod": {"endDate": "2027-02-01T17:00:00Z"},
                    },
                },
            ]
        }

        def fake_urlopen(req, timeout=25):
            requested_urls.append(req.full_url)
            return _FakeJSONResponse(payload)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notices = fetch_au_austender(days_back=14, limit=25, today=REF_TODAY)

        self.assertEqual(
            requested_urls,
            [f"{AU_AUSTENDER_API_BASE}/2026-11-29T00:00:00Z/2026-12-13T23:59:59Z"],
        )
        self.assertEqual([n.external_id for n in notices], ["ocds-958237-ATM-001", "ocds-958237-ATM-002"])
        self.assertEqual(notices[1].buyer_name, "Australian Taxation Office")

        fit_score, reasons = score_tender(notices[0], today=REF_TODAY)
        rec = normalize_notice(notices[0], fit_score=fit_score, score_reasons=reasons, today=REF_TODAY)
        self.assertEqual(rec["source"], "au_austender")
        self.assertEqual(rec["region"], "AU")
        self.assertEqual(rec["country_code"], "AU")
        self.assertEqual(rec["country_name"], "Australia")
        self.assertEqual(rec["language"], "en")
        self.assertEqual(rec["budget"]["currency"], "AUD")
        self.assertEqual(rec["budget"]["amount"], 500000.0)
        self.assertEqual(rec["budget"]["amount_eur"], round(500000.0 * FX_TO_EUR["AUD"], 2))
        self.assertEqual(rec["budget"]["amount_eur"], 305000.0)
        self.assertEqual(rec["budget"]["band"], "mid")
        _validate_against_schema(rec)


class TestCaCanadaBuysConnector(unittest.TestCase):
    def test_csv_streaming_filtering_and_cad_normalization(self) -> None:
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
            notices = fetch_ca_canadabuys(days_back=14, limit=25, today=REF_TODAY)

        self.assertEqual(requested_urls, [CA_CANADABUYS_CSV_URL])
        self.assertEqual([n.external_id for n in notices], ["PW-26-001", "PW-26-002"])

        fit_score, reasons = score_tender(notices[0], today=REF_TODAY)
        rec = normalize_notice(notices[0], fit_score=fit_score, score_reasons=reasons, today=REF_TODAY)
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
    def test_cli_phase_1_connectors_exclude_us_sam_and_handle_errors_gracefully(self) -> None:
        connector_names = [name for name, _ in cli.PHASE_1_CONNECTORS]
        self.assertEqual(
            connector_names,
            ["EU_TED", "UK_FTS", "UK_CF", "AU_AUSTENDER", "CA_CANADABUYS"],
        )
        self.assertNotIn("US_SAM", connector_names)

        def failing_connector(days_back: int = 14, limit: int = 25):
            raise urllib.error.URLError("network egress blocked")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            patched = tuple((name, failing_connector) for name, _ in cli.PHASE_1_CONNECTORS)
            with mock.patch.object(cli, "PHASE_1_CONNECTORS", patched):
                res = cli.run_pipeline(
                    days_back=14,
                    limit=10,
                    db_path=tmp / "tenders.sqlite3",
                    out_dir=tmp / "output",
                )

            self.assertEqual(res["fetched"], 0)
            self.assertEqual(len(res["errors"]), 5)
            self.assertIn("au", res["counts_by_region"])
            self.assertIn("ca", res["counts_by_region"])
            self.assertTrue((tmp / "output" / "data" / "v1" / "by-region" / "au.json").exists())
            self.assertTrue((tmp / "output" / "data" / "v1" / "by-region" / "ca.json").exists())

    def test_sqlite_and_json_db_export_for_au_and_ca(self) -> None:
        au_payload = {
            "releases": [
                {
                    "ocid": "ocds-au-900",
                    "id": "ATM-900",
                    "date": "2026-12-11T00:00:00Z",
                    "tag": ["tender"],
                    "buyer": {"name": "Australian Digital Health Agency"},
                    "tender": {
                        "id": "ATM-900",
                        "title": "Cloud API Gateway Platform",
                        "description": "Managed cloud API gateway.",
                        "status": "active",
                        "value": {"amount": 300000, "currency": "AUD"},
                        "tenderPeriod": {"endDate": "2027-01-20T00:00:00Z"},
                    },
                }
            ]
        }
        with mock.patch("urllib.request.urlopen", return_value=_FakeJSONResponse(au_payload)):
            au_notices = fetch_au_austender(days_back=14, limit=10, today=REF_TODAY)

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


if __name__ == "__main__":
    unittest.main()
