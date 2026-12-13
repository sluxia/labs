"""Unit tests for Preference-Driven Tender Briefs and MatchProfile evaluator (Phase 1 markets)."""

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
from sniper.briefs import (
    MatchProfile,
    evaluate_match_profile,
    export_briefs,
    generate_brief,
    render_brief_markdown,
)
from sniper.connectors import TenderNotice
from sniper.engine import score_tender, upsert_tenders
from sniper.normalize import normalize_notice

REF_TODAY = datetime.date(2026, 12, 13)

FORBIDDEN_VERDICT_TERMS = (
    "Go/No-Go",
    "go/no-go",
    "STRONG_GO",
    "STRONG GO",
    "Verdict:",
    '"verdict"',
    "PASS",
    "REVIEW",
)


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


class TestNeutralTenderBriefMarkets(unittest.TestCase):
    def _assert_no_prescriptive_verdict(self, brief: dict, md: str) -> None:
        self.assertNotIn("verdict", brief)
        serialized = json.dumps(brief)
        for forbidden in FORBIDDEN_VERDICT_TERMS:
            self.assertNotIn(forbidden, md, f"Unexpected prescriptive term {forbidden!r} in Markdown")
            self.assertNotIn(forbidden, serialized, f"Unexpected prescriptive term {forbidden!r} in JSON")

    def test_uk_market_brief_and_checklist(self) -> None:
        tender = _make_tender(
            source="UK_FTS",
            external_id="uk-100",
            country="GBR",
            currency="GBP",
            estimated_value=200_000.0,
            deadline_date="2027-01-02",  # 20 days -> STANDARD_30D
        )
        brief = generate_brief(tender, today=REF_TODAY)
        md = render_brief_markdown(brief)
        self._assert_no_prescriptive_verdict(brief, md)

        self.assertEqual(brief["brief_type"], "tender_brief")
        self.assertEqual(brief["uid"], "uk_fts:uk-100")
        self.assertEqual(brief["buyer"], "Cabinet Office Digital")
        self.assertEqual(brief["market"], "🇬🇧 United Kingdom (UK)")
        self.assertFalse(brief["criteria_match"]["configured"])
        self.assertEqual(
            brief["criteria_match"]["summary"],
            "No preferences set — showing full objective brief",
        )
        self.assertIsNone(brief["criteria_match"]["match_ratio"])
        self.assertEqual(brief["objective_facts"]["deadline_urgency"], "STANDARD_30D")
        self.assertEqual(brief["objective_facts"]["days_remaining"], 20)
        self.assertEqual(brief["budget_summary"]["currency"], "GBP")
        self.assertEqual(brief["budget_summary"]["original"], "GBP 200,000")
        self.assertEqual(brief["budget_summary"]["amount_eur"], 236_000.0)
        self.assertEqual(brief["budget_summary"]["band"], "sme")
        self.assertIn("ai-ml", brief["objective_facts"]["categories"])
        self.assertIn("cloud-infra", brief["objective_facts"]["categories"])
        self.assertIn("ai", brief["objective_facts"]["keywords"])

        checklist_text = " ".join(c["item"] + " " + c["detail"] for c in brief["eligibility_checklist"])
        self.assertIn("G-Cloud", checklist_text)
        self.assertIn("Cyber Essentials", checklist_text)
        self.assertIn("Submission language", checklist_text)
        self.assertIn("Submission timeline", checklist_text)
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
        brief = generate_brief(tender, today=REF_TODAY)
        self._assert_no_prescriptive_verdict(brief, render_brief_markdown(brief))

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
        brief = generate_brief(tender, today=REF_TODAY)
        self._assert_no_prescriptive_verdict(brief, render_brief_markdown(brief))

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
        brief = generate_brief(tender, today=REF_TODAY)
        self._assert_no_prescriptive_verdict(brief, render_brief_markdown(brief))

        self.assertEqual(brief["market"], "🇦🇺 Australia (AU)")
        self.assertEqual(brief["deadline_urgency"], "URGENT_7D")
        self.assertEqual(brief["days_remaining"], 5)
        self.assertEqual(brief["budget_summary"]["currency"], "AUD")
        self.assertIn("€244,000", brief["budget_summary"]["display"])
        self.assertTrue(any("Short turnaround (5 day(s) remaining)" in n for n in brief["notable_considerations"]))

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
        brief = generate_brief(tender, today=REF_TODAY)
        self._assert_no_prescriptive_verdict(brief, render_brief_markdown(brief))

        self.assertEqual(brief["market"], "🇨🇦 Canada (CA)")
        self.assertEqual(brief["deadline_urgency"], "UNKNOWN")
        self.assertIsNone(brief["days_remaining"])
        self.assertEqual(brief["budget_summary"]["original"], "Undisclosed")
        self.assertEqual(brief["budget_summary"]["band"], "undisclosed")
        self.assertIn("Estimated value not disclosed in notice.", brief["notable_considerations"])

        checklist_text = " ".join(c["item"] + " " + c["detail"] for c in brief["eligibility_checklist"])
        self.assertIn("CanadaBuys", checklist_text)
        self.assertIn("PWGSC", checklist_text)
        self.assertIn("security clearance", checklist_text.lower())
        self.assertIn("bilingual", checklist_text.lower())


class TestUrgencyAndNotableConsiderations(unittest.TestCase):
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
                brief = generate_brief(tender, today=REF_TODAY)
                self.assertEqual(brief["days_remaining"], expected_days)
                self.assertEqual(brief["deadline_urgency"], expected_urgency)

    def test_non_english_language_triggers_verify_check_and_note(self) -> None:
        tender = _make_tender(country="DEU", raw_language="deu", source="EU_TED")
        brief = generate_brief(tender, today=REF_TODAY)
        lang_checks = [c for c in brief["eligibility_checklist"] if c["item"] == "Submission language"]
        self.assertEqual(len(lang_checks), 1)
        self.assertEqual(lang_checks[0]["status"], "VERIFY")
        self.assertIn("`de`", lang_checks[0]["detail"])
        self.assertTrue(any("`de`" in n for n in brief["notable_considerations"]))


class TestMatchProfileEvaluation(unittest.TestCase):
    def test_from_dict_handles_empty_and_populated_profiles(self) -> None:
        empty = MatchProfile.from_dict({})
        self.assertFalse(empty.is_configured())
        self.assertEqual(empty, MatchProfile.from_dict(None))

        profile = MatchProfile.from_dict(
            {
                "markets": ["UK", "IE"],
                "categories": ["cloud-infra", "ai-ml"],
                "min_value_eur": 100000,
                "max_value_eur": 500000,
                "min_days_remaining": 10,
                "must_have_keywords": ["cloud", "ai"],
                "exclude_keywords": ["sap", "mainframe"],
            }
        )
        self.assertTrue(profile.is_configured())
        self.assertEqual(profile.markets, ("UK", "IE"))
        self.assertEqual(profile.min_value_eur, 100000.0)
        self.assertEqual(profile.max_value_eur, 500000.0)
        self.assertEqual(profile.min_days_remaining, 10)

    def test_all_criteria_matched(self) -> None:
        tender = _make_tender(
            country="GBR",
            currency="GBP",
            estimated_value=200_000.0,  # €236,000
            deadline_date="2027-01-05",  # 23 days remaining
            title="AI Cloud Platform Modernization",
            summary="Build a cloud SaaS analytics platform with machine learning APIs.",
        )
        profile = MatchProfile(
            markets=("UK", "IE"),
            categories=("cloud-infra", "ai-ml"),
            min_value_eur=100_000,
            max_value_eur=500_000,
            min_days_remaining=14,
            must_have_keywords=("cloud", "ai"),
            exclude_keywords=("sap", "mainframe"),
        )
        result = evaluate_match_profile(tender, profile=profile, days_remaining=23)

        self.assertTrue(result["configured"])
        self.assertEqual(result["total_criteria"], 7)
        self.assertEqual(result["matched_count"], 7)
        self.assertEqual(result["match_ratio"], 1.0)
        self.assertEqual(result["summary"], "Matches 7 of 7 criteria")
        self.assertTrue(all(c["matched"] is True for c in result["checks"]))

    def test_undisclosed_budget_and_deadline_marked_none_not_false(self) -> None:
        tender = _make_tender(
            country="CAN",
            currency="CAD",
            estimated_value=None,
            deadline_date=None,
        )
        profile = MatchProfile(
            markets=("CA",),
            min_value_eur=50_000,
            max_value_eur=500_000,
            min_days_remaining=10,
        )
        result = evaluate_match_profile(tender, profile=profile, days_remaining=None)
        by_criterion = {c["criterion"]: c for c in result["checks"]}

        self.assertIs(by_criterion["markets"]["matched"], True)
        self.assertIsNone(by_criterion["min_value_eur"]["matched"])
        self.assertEqual(by_criterion["min_value_eur"]["detail"], "Budget undisclosed — verify in notice")
        self.assertIsNone(by_criterion["max_value_eur"]["matched"])
        self.assertEqual(by_criterion["max_value_eur"]["detail"], "Budget undisclosed — verify in notice")
        self.assertIsNone(by_criterion["min_days_remaining"]["matched"])
        self.assertEqual(result["matched_count"], 1)
        self.assertEqual(result["total_criteria"], 4)
        self.assertIn("Matches 1 of 4 criteria", result["summary"])

    def test_mismatched_market_budget_lead_time_and_word_boundary_keywords(self) -> None:
        # "email" and "maintenance" contain "ai" as substring, "asap" contains "sap" as substring,
        # "javascript" contains "java" as substring. Word-boundary regex must NOT falsely match them!
        tender = _make_tender(
            country="AUS",
            currency="AUD",
            estimated_value=50_000.0,  # €30,500
            deadline_date="2026-12-18",  # 5 days remaining
            title="Email Maintenance and JavaScript Portal",
            summary="Deliver ASAP web support for an internal portal.",
        )
        profile = MatchProfile(
            markets=("UK", "IE"),
            categories=("ai-ml",),
            min_value_eur=100_000,
            max_value_eur=20_000,
            min_days_remaining=14,
            must_have_keywords=("ai", "java"),
            exclude_keywords=("sap",),
        )
        result = evaluate_match_profile(tender, profile=profile, days_remaining=5)
        by_criterion = {c["criterion"]: c for c in result["checks"]}

        self.assertIs(by_criterion["markets"]["matched"], False)
        self.assertIs(by_criterion["categories"]["matched"], False)
        self.assertIs(by_criterion["min_value_eur"]["matched"], False)
        self.assertIs(by_criterion["max_value_eur"]["matched"], False)
        self.assertIs(by_criterion["min_days_remaining"]["matched"], False)
        # Word-boundary must reject "ai" inside "email"/"maintenance" and "java" inside "javascript"
        self.assertIs(by_criterion["must_have_keywords"]["matched"], False)
        # Word-boundary must NOT trigger "sap" inside "ASAP"
        self.assertIs(by_criterion["exclude_keywords"]["matched"], True)
        self.assertEqual(result["matched_count"], 1)
        self.assertEqual(result["total_criteria"], 7)

    def test_exclude_keywords_triggers_on_exact_word_match(self) -> None:
        tender = _make_tender(
            title="Legacy SAP ERP Migration",
            summary="Migrate on-premise SAP modules to cloud.",
        )
        profile = MatchProfile(exclude_keywords=("sap",))
        result = evaluate_match_profile(tender, profile=profile, days_remaining=20)
        self.assertIs(result["checks"][0]["matched"], False)
        self.assertIn("sap", result["checks"][0]["detail"].lower())

    def test_ireland_matches_both_ie_and_eu_market_preferences(self) -> None:
        tender = _make_tender(country="IRL", source="EU_TED", currency="EUR", estimated_value=150_000.0)
        ie_res = evaluate_match_profile(tender, profile=MatchProfile(markets=("IE",)), days_remaining=20)
        eu_res = evaluate_match_profile(tender, profile=MatchProfile(markets=("EU",)), days_remaining=20)
        uk_res = evaluate_match_profile(tender, profile=MatchProfile(markets=("UK",)), days_remaining=20)

        self.assertIs(ie_res["checks"][0]["matched"], True)
        self.assertIs(eu_res["checks"][0]["matched"], True)
        self.assertIs(uk_res["checks"][0]["matched"], False)


class TestMarkdownRenderingAndDeterminism(unittest.TestCase):
    def test_neutral_brief_markdown_sections_and_determinism(self) -> None:
        tender = _make_tender()
        brief1 = generate_brief(tender, today=REF_TODAY)
        brief2 = generate_brief(tender, today=REF_TODAY)
        self.assertEqual(brief1, brief2)

        md1 = render_brief_markdown(brief1)
        md2 = render_brief_markdown(brief2)
        self.assertEqual(md1, md2)

        self.assertNotIn("## Your Criteria Match", md1)
        for forbidden in FORBIDDEN_VERDICT_TERMS:
            self.assertNotIn(forbidden, md1)

        for expected in (
            "# Tender Brief — AI Cloud Platform & Cybersecurity Portal Modernization",
            "## Objective Facts",
            "## Scope Summary",
            "## Market Readiness Checklist",
            "## Notable Considerations",
            "## Official Notice",
            "🇬🇧 United Kingdom (UK)",
            "GBP 250,000",
            "https://www.find-tender.service.gov.uk/Notice/fts-001",
            "- [x] **[OK] Submission language:**",
            "- [ ] **[REQUIRED]",
        ):
            self.assertIn(expected, md1)

    def test_profile_brief_markdown_renders_check_cross_and_question_icons(self) -> None:
        tender = _make_tender(
            country="GBR",
            currency="GBP",
            estimated_value=None,  # triggers '?'
            deadline_date="2026-12-18",  # 5 days -> fails 14-day min -> triggers '✗'
        )
        profile = MatchProfile(
            markets=("UK",),  # triggers '✓'
            min_value_eur=100_000,  # triggers '?'
            min_days_remaining=14,  # triggers '✗'
        )
        brief = generate_brief(tender, today=REF_TODAY, profile=profile)
        md = render_brief_markdown(brief)

        self.assertIn("## Your Criteria Match (1/3 met)", md)
        self.assertIn("- ✓ **Market:**", md)
        self.assertIn("- ? **Budget floor:** Budget undisclosed — verify in notice", md)
        self.assertIn("- ✗ **Lead time:**", md)
        for forbidden in FORBIDDEN_VERDICT_TERMS:
            self.assertNotIn(forbidden, md)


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
            profile = MatchProfile(markets=("UK",), min_days_remaining=10)
            briefs = export_briefs(
                db_path=db_path,
                out_dir=out_dir,
                min_score=35,
                limit=10,
                today=REF_TODAY,
                profile=profile,
            )

            self.assertEqual(len(briefs), 2)
            briefs_dir = out_dir / "briefs"
            self.assertTrue(briefs_dir.is_dir())
            self.assertTrue((briefs_dir / "index.json").is_file())

            index_data = json.loads((briefs_dir / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(index_data["total_briefs"], 2)
            self.assertTrue(index_data["profile_configured"])
            for item in index_data["briefs"]:
                self.assertNotIn("verdict", item)
                md_file = briefs_dir / item["markdown_file"]
                json_file = briefs_dir / item["json_file"]
                self.assertTrue(md_file.is_file())
                self.assertTrue(json_file.is_file())
                loaded = json.loads(json_file.read_text(encoding="utf-8"))
                self.assertEqual(loaded["uid"], item["uid"])
                self.assertEqual(loaded["brief_type"], "tender_brief")
                md_text = md_file.read_text(encoding="utf-8")
                self.assertIn("# Tender Brief —", md_text)
                self.assertIn("## Your Criteria Match", md_text)
                for forbidden in FORBIDDEN_VERDICT_TERMS:
                    self.assertNotIn(forbidden, md_text)

    def test_export_briefs_refuses_web_or_web_public_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "tenders.sqlite3"
            for forbidden in (tmp_path / "web", tmp_path / "web" / "public", tmp_path / "web" / "public" / "data"):
                with self.subTest(forbidden=forbidden):
                    with self.assertRaises(ValueError):
                        export_briefs(db_path=db_path, out_dir=forbidden)
                    self.assertFalse((forbidden / "briefs").exists())

    def test_cli_run_pipeline_and_briefs_subcommand_with_profile(self) -> None:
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

            # Test standalone `cli.py briefs` without profile
            out_dir_2 = tmp_path / "output2"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(["--db", str(db_path), "briefs", "--out-dir", str(out_dir_2), "--min-score", "35", "--limit", "5"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["briefs_exported"], 1)
            self.assertFalse(payload["profile_configured"])
            self.assertEqual(payload["uids"], ["ca_canadabuys:ca-cli-1"])

            # Test standalone `cli.py briefs --profile <profile.json>`
            profile_path = tmp_path / "customer_profile.json"
            profile_path.write_text(
                json.dumps(
                    {
                        "markets": ["CA"],
                        "categories": ["cloud-infra"],
                        "min_value_eur": 100000,
                        "must_have_keywords": ["cloud"],
                        "exclude_keywords": ["sap"],
                    }
                ),
                encoding="utf-8",
            )
            out_dir_3 = tmp_path / "output3"
            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                rc3 = cli.main(
                    [
                        "--db",
                        str(db_path),
                        "briefs",
                        "--out-dir",
                        str(out_dir_3),
                        "--min-score",
                        "35",
                        "--limit",
                        "5",
                        "--profile",
                        str(profile_path),
                    ]
                )
            self.assertEqual(rc3, 0)
            payload3 = json.loads(buf3.getvalue())
            self.assertEqual(payload3["briefs_exported"], 1)
            self.assertTrue(payload3["profile_configured"])

            index3 = json.loads((out_dir_3 / "briefs" / "index.json").read_text(encoding="utf-8"))
            self.assertTrue(index3["profile_configured"])
            brief_json = json.loads((out_dir_3 / "briefs" / index3["briefs"][0]["json_file"]).read_text(encoding="utf-8"))
            brief_md = (out_dir_3 / "briefs" / index3["briefs"][0]["markdown_file"]).read_text(encoding="utf-8")
            self.assertTrue(brief_json["criteria_match"]["configured"])
            self.assertEqual(brief_json["criteria_match"]["matched_count"], 5)
            self.assertEqual(brief_json["criteria_match"]["total_criteria"], 5)
            self.assertIn("## Your Criteria Match (5/5 met)", brief_md)


if __name__ == "__main__":
    unittest.main()
