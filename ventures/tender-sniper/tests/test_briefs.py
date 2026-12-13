"""Unit tests for deterministic 1-page Go/No-Go Brief generator (Phase 1 markets)."""

from __future__ import annotations

import datetime
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(VENTURE_ROOT))

import cli
from sniper.briefs import export_briefs, generate_gonogo_brief, render_brief_markdown
from sniper.connectors import TenderNotice
from sniper.engine import score_tender, upsert_tenders
from sniper.normalize import normalize_notice

REF_TODAY = datetime.date(2026, 12, 13)


def _make_tender(
    *,
    source: str = "UK_FTS",
    external_id: str = "fts-001",
    title: str = "AI Cloud Platform & Cybersecurity Portal Modernization",
    buyer_name: str = "Cabinet Office Digital",
    country: str = "GBR",
    published_date: str = "2026-12-01",
    deadline_date: str | None = "2027-01-05",
    estimated_value: float | None = 250_000.0,
    currency: str | None = "GBP",
    cpv_codes: list[str] | None = None,
    summary: str = "Build a cloud SaaS analytics platform with machine learning automation and API integration.",
    source_url: str = "https://www.find-tender.service.gov.uk/Notice/fts-001",
    raw_language: str = "en",
) -> dict:
    notice = TenderNotice(
        source=source,
        external_id=external_id,
        title=title,
        buyer_name=buyer_name,
        country=country,
        published_date=published_date,
        deadline_date=deadline_date,
        estimated_value=estimated_value,
        currency=currency,
        cpv_codes=cpv_codes or ["72200000"],
        summary=summary,
        source_url=source_url,
        raw_language=raw_language,
    )
    fit_score, reasons = score_tender(notice, today=REF_TODAY)
    return normalize_notice(
        notice,
        fit_score=fit_score,
        score_reasons=reasons,
        today=REF_TODAY,
        now_iso="2026-12-13T12:00:00+00:00",
    )


class TestGoNoGoBriefMarkets(unittest.TestCase):
    def test_uk_market_brief_and_checklist(self) -> None:
        tender = _make_tender(
            source="UK_FTS",
            external_id="uk-100",
            country="GBR",
            currency="GBP",
            estimated_value=200_000.0,
            deadline_date="2027-01-02",  # 20 days -> STANDARD_30D
        )
        brief = generate_gonogo_brief(tender, today=REF_TODAY)

        self.assertEqual(brief["uid"], "uk_fts:uk-100")
        self.assertEqual(brief["buyer"], "Cabinet Office Digital")
        self.assertEqual(brief["market"], "🇬🇧 United Kingdom (UK)")
        self.assertEqual(brief["verdict"], "STRONG_GO")
        self.assertGreaterEqual(brief["fit_score"], 75)
        self.assertEqual(brief["deadline_urgency"], "STANDARD_30D")
        self.assertEqual(brief["days_remaining"], 20)
        self.assertEqual(brief["budget_summary"]["currency"], "GBP")
        self.assertEqual(brief["budget_summary"]["original"], "GBP 200,000")
        self.assertEqual(brief["budget_summary"]["amount_eur"], 236_000.0)
        self.assertEqual(brief["budget_summary"]["band"], "sme")
        self.assertIn("ai-ml", brief["capability_matches"]["categories"])
        self.assertIn("cloud-infra", brief["capability_matches"]["categories"])
        self.assertIn("ai", brief["capability_matches"]["keywords"])

        checklist_text = " ".join(c["item"] + " " + c["detail"] for c in brief["eligibility_checklist"])
        self.assertIn("G-Cloud", checklist_text)
        self.assertIn("Cyber Essentials", checklist_text)
        self.assertIn("Submission language", checklist_text)
        self.assertIn("Deadline feasibility", checklist_text)
        self.assertEqual(brief["portal_url"], "https://www.find-tender.service.gov.uk/Notice/fts-001")

    def test_ireland_market_brief_and_checklist(self) -> None:
        tender = _make_tender(
            source="EU_TED",
            external_id="ie-200",
            country="IRL",
            buyer_name="Office of the Government Chief Information Officer",
            currency="EUR",
            estimated_value=180_000.0,
            deadline_date="2026-12-25",  # 12 days -> NEAR_14D
            source_url="https://ted.europa.eu/en/notice/-/detail/ie-200",
        )
        brief = generate_gonogo_brief(tender, today=REF_TODAY)

        self.assertEqual(brief["market"], "🇮🇪 Ireland (EU)")
        self.assertEqual(brief["deadline_urgency"], "NEAR_14D")
        self.assertEqual(brief["days_remaining"], 12)
        self.assertEqual(brief["budget_summary"]["display"], "EUR 180,000 [sme]")

        checklist_text = " ".join(c["item"] + " " + c["detail"] for c in brief["eligibility_checklist"])
        self.assertIn("eTenders Ireland", checklist_text)
        self.assertIn("ESPD", checklist_text)
        self.assertIn("eTax Clearance", checklist_text)

    def test_eu_english_market_brief_and_checklist(self) -> None:
        tender = _make_tender(
            source="EU_TED",
            external_id="eu-300",
            country="EU",
            buyer_name="European Commission DG DIGIT",
            currency="EUR",
            estimated_value=650_000.0,
            deadline_date="2027-01-25",  # 43 days -> LONG_30D_PLUS
            source_url="https://ted.europa.eu/en/notice/-/detail/eu-300",
        )
        brief = generate_gonogo_brief(tender, today=REF_TODAY)

        self.assertEqual(brief["market"], "🇪🇺 European Union (EU)")
        self.assertEqual(brief["deadline_urgency"], "LONG_30D_PLUS")
        self.assertEqual(brief["days_remaining"], 43)
        self.assertEqual(brief["budget_summary"]["band"], "mid")

        checklist_text = " ".join(c["item"] + " " + c["detail"] for c in brief["eligibility_checklist"])
        self.assertIn("ESPD", checklist_text)
        self.assertIn("EU TED", checklist_text)
        self.assertIn("GDPR", checklist_text)

    def test_australia_market_brief_and_checklist(self) -> None:
        tender = _make_tender(
            source="AU_AUSTENDER",
            external_id="au-400",
            country="AUS",
            buyer_name="Digital Transformation Agency",
            currency="AUD",
            estimated_value=400_000.0,
            deadline_date="2026-12-18",  # 5 days -> URGENT_7D
            source_url="https://www.tenders.gov.au/Atm/Show/au-400",
        )
        brief = generate_gonogo_brief(tender, today=REF_TODAY)

        self.assertEqual(brief["market"], "🇦🇺 Australia (AU)")
        self.assertEqual(brief["deadline_urgency"], "URGENT_7D")
        self.assertEqual(brief["days_remaining"], 5)
        self.assertEqual(brief["budget_summary"]["currency"], "AUD")
        self.assertIn("€244,000", brief["budget_summary"]["display"])

        checklist_text = " ".join(c["item"] + " " + c["detail"] for c in brief["eligibility_checklist"])
        self.assertIn("AusTender", checklist_text)
        self.assertIn("DTA", checklist_text)
        self.assertIn("IRAP", checklist_text)
        self.assertIn("ISM", checklist_text)

    def test_canada_market_brief_and_checklist(self) -> None:
        tender = _make_tender(
            source="CA_CANADABUYS",
            external_id="ca-500",
            country="CAN",
            buyer_name="Shared Services Canada",
            currency="CAD",
            estimated_value=None,
            deadline_date=None,  # UNKNOWN
            source_url="https://canadabuys.canada.ca/en/tender-opportunities/ca-500",
        )
        brief = generate_gonogo_brief(tender, today=REF_TODAY)

        self.assertEqual(brief["market"], "🇨🇦 Canada (CA)")
        self.assertEqual(brief["deadline_urgency"], "UNKNOWN")
        self.assertIsNone(brief["days_remaining"])
        self.assertEqual(brief["budget_summary"]["original"], "Undisclosed")
        self.assertEqual(brief["budget_summary"]["band"], "undisclosed")

        checklist_text = " ".join(c["item"] + " " + c["detail"] for c in brief["eligibility_checklist"])
        self.assertIn("CanadaBuys", checklist_text)
        self.assertIn("PWGSC", checklist_text)
        self.assertIn("security clearance", checklist_text.lower())
        self.assertIn("bilingual", checklist_text.lower())


class TestUrgencyAndVerdicts(unittest.TestCase):
    def test_all_five_urgency_tiers(self) -> None:
        cases = [
            ("2026-12-16", 3, "URGENT_7D"),
            ("2026-12-20", 7, "URGENT_7D"),
            ("2026-12-21", 8, "NEAR_14D"),
            ("2026-12-27", 14, "NEAR_14D"),
            ("2026-12-28", 15, "STANDARD_30D"),
            ("2027-01-12", 30, "STANDARD_30D"),
            ("2027-01-13", 31, "LONG_30D_PLUS"),
            (None, None, "UNKNOWN"),
        ]
        for deadline, expected_days, expected_urgency in cases:
            with self.subTest(deadline=deadline):
                tender = _make_tender(deadline_date=deadline)
                brief = generate_gonogo_brief(tender, today=REF_TODAY)
                self.assertEqual(brief["days_remaining"], expected_days)
                self.assertEqual(brief["deadline_urgency"], expected_urgency)

    def test_verdict_mapping_strong_go_review_pass(self) -> None:
        base = _make_tender(deadline_date="2027-01-05")

        base["fit_score"] = 85
        self.assertEqual(generate_gonogo_brief(base, today=REF_TODAY)["verdict"], "STRONG_GO")

        base["fit_score"] = 60
        self.assertEqual(generate_gonogo_brief(base, today=REF_TODAY)["verdict"], "REVIEW")

        base["fit_score"] = 40
        self.assertEqual(generate_gonogo_brief(base, today=REF_TODAY)["verdict"], "PASS")

        # Expired deadline must force PASS even with high fit_score
        expired = dict(base)
        expired["fit_score"] = 90
        expired["deadline_at"] = "2026-12-01"
        self.assertEqual(generate_gonogo_brief(expired, today=REF_TODAY)["verdict"], "PASS")

    def test_non_english_language_triggers_verify_check(self) -> None:
        tender = _make_tender(country="DEU", raw_language="deu", source="EU_TED")
        brief = generate_gonogo_brief(tender, today=REF_TODAY)
        lang_checks = [c for c in brief["eligibility_checklist"] if c["item"] == "Submission language"]
        self.assertEqual(len(lang_checks), 1)
        self.assertEqual(lang_checks[0]["status"], "VERIFY")
        self.assertIn("`de`", lang_checks[0]["detail"])


class TestMarkdownRenderingAndDeterminism(unittest.TestCase):
    def test_render_brief_markdown_contains_all_sections_and_is_deterministic(self) -> None:
        tender = _make_tender()
        brief1 = generate_gonogo_brief(tender, today=REF_TODAY)
        brief2 = generate_gonogo_brief(tender, today=REF_TODAY)
        self.assertEqual(brief1, brief2)

        md1 = render_brief_markdown(brief1)
        md2 = render_brief_markdown(brief2)
        self.assertEqual(md1, md2)

        for expected in (
            "# Go/No-Go Brief:",
            "**Verdict:** `STRONG_GO`",
            "## Opportunity Snapshot",
            "## Executive Rationale",
            "## Capability Matches",
            "## Eligibility & Readiness Checklist",
            "🇬🇧 United Kingdom (UK)",
            "GBP 250,000",
            "https://www.find-tender.service.gov.uk/Notice/fts-001",
            "- [x] **[OK] Submission language:**",
            "- [ ] **[REQUIRED]",
        ):
            self.assertIn(expected, md1)


class TestExportBriefsAndIsolation(unittest.TestCase):
    def test_export_briefs_writes_markdown_json_and_index_in_backend_dir(self) -> None:
        notices = [
            TenderNotice(
                source="UK_FTS",
                external_id="uk-1",
                title="AI Cloud Platform Delivery",
                buyer_name="UK Home Office",
                country="GBR",
                published_date="2026-12-10",
                deadline_date="2027-01-10",
                estimated_value=300_000.0,
                currency="GBP",
                cpv_codes=["72200000"],
                summary="Cloud SaaS and AI automation portal.",
                source_url="https://www.find-tender.service.gov.uk/Notice/uk-1",
                raw_language="en",
            ),
            TenderNotice(
                source="AU_AUSTENDER",
                external_id="au-1",
                title="Cybersecurity Analytics Dashboard",
                buyer_name="Australian Taxation Office",
                country="AUS",
                published_date="2026-12-09",
                deadline_date="2026-12-22",
                estimated_value=180_000.0,
                currency="AUD",
                cpv_codes=["72212730"],
                summary="Data analytics and cybersecurity monitoring platform.",
                source_url="https://www.tenders.gov.au/Atm/Show/au-1",
                raw_language="en",
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "data" / "tenders.sqlite3"
            out_dir = tmp_path / "output"

            upsert_tenders(notices, db_path=db_path, today=REF_TODAY)
            briefs = export_briefs(db_path=db_path, out_dir=out_dir, min_score=35, limit=10, today=REF_TODAY)

            self.assertEqual(len(briefs), 2)
            briefs_dir = out_dir / "briefs"
            self.assertTrue(briefs_dir.is_dir())
            self.assertTrue((briefs_dir / "index.json").is_file())

            index_data = json.loads((briefs_dir / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index_data["total_briefs"], 2)
            for item in index_data["briefs"]:
                md_file = briefs_dir / item["markdown_file"]
                json_file = briefs_dir / item["json_file"]
                self.assertTrue(md_file.is_file())
                self.assertTrue(json_file.is_file())
                loaded = json.loads(json_file.read_text(encoding="utf-8"))
                self.assertEqual(loaded["uid"], item["uid"])
                self.assertIn("# Go/No-Go Brief:", md_file.read_text(encoding="utf-8"))

    def test_export_briefs_refuses_web_or_web_public_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "tenders.sqlite3"
            for forbidden in (tmp_path / "web", tmp_path / "web" / "public", tmp_path / "web" / "public" / "data"):
                with self.subTest(forbidden=forbidden):
                    with self.assertRaises(ValueError):
                        export_briefs(db_path=db_path, out_dir=forbidden)
                    self.assertFalse((forbidden / "briefs").exists())

    def test_cli_run_pipeline_and_briefs_subcommand(self) -> None:
        sample_notice = TenderNotice(
            source="CA_CANADABUYS",
            external_id="ca-cli-1",
            title="Cloud Data Portal Software",
            buyer_name="Shared Services Canada",
            country="CAN",
            published_date="2026-12-10",
            deadline_date="2027-01-15",
            estimated_value=220_000.0,
            currency="CAD",
            cpv_codes=["72200000"],
            summary="Cloud software platform with API and analytics.",
            source_url="https://canadabuys.canada.ca/en/tender-opportunities/ca-cli-1",
            raw_language="en",
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "data" / "tenders.sqlite3"
            out_dir = tmp_path / "output"

            fake_connectors = (("CA_CANADABUYS", mock.Mock(return_value=[sample_notice])),)
            with mock.patch.object(cli, "PHASE_1_CONNECTORS", fake_connectors):
                summary = cli.run_pipeline(days_back=14, limit=5, db_path=db_path, out_dir=out_dir)

            self.assertEqual(summary["briefs_exported"], 1)
            self.assertEqual(summary["briefs_dir"], str(out_dir / "briefs"))
            self.assertTrue((out_dir / "briefs" / "index.json").is_file())

            # Test standalone `cli.py briefs` subcommand
            out_dir_2 = tmp_path / "output2"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--db", str(db_path), "briefs", "--out-dir", str(out_dir_2), "--min-score", "35", "--limit", "5"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["briefs_exported"], 1)
            self.assertEqual(payload["uids"], ["ca_canadabuys:ca-cli-1"])
            self.assertTrue((out_dir_2 / "briefs" / "index.json").is_file())


if __name__ == "__main__":
    unittest.main()
