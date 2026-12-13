"""Unit tests for company-core governance gates and tender-sniper v1 normalization/export."""

from __future__ import annotations

import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "company-core" / "governance"))
sys.path.insert(0, str(REPO_ROOT / "ventures" / "tender-sniper"))

import ledger  # noqa: E402
from sniper.connectors import TenderNotice  # noqa: E402
from sniper.engine import (  # noqa: E402
    export_json_db,
    fetch_top_tenders,
    render_html_digest,
    render_markdown_digest,
    score_tender,
    upsert_tenders,
)


class GovernanceGateTests(unittest.TestCase):
    def test_unapproved_spend_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "ledger.sqlite3"
            with self.assertRaises(PermissionError):
                ledger.record_expense(
                    venture="tender-sniper",
                    amount_usd=12.0,
                    description="Unauthorized domain purchase",
                    db_path=db,
                )

    def test_approved_spend_within_cap_succeeds_and_over_cap_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "ledger.sqlite3"
            req = ledger.create_approval_request(
                gate_type="PAYMENT",
                venture="tender-sniper",
                agent="orchestrator",
                title="Register domain",
                amount_usd=15.0,
                vendor_or_role="Cloudflare Registrar",
                kill_rule="Cancel if <30 signups in 14d",
                rationale="Needed for public digest URL",
                db_path=db,
            )
            self.assertEqual(req["status"], "PENDING")
            ledger.decide_request(req["id"], "APPROVED", db_path=db)

            with self.assertRaises(PermissionError):
                ledger.record_expense(
                    venture="tender-sniper",
                    amount_usd=20.0,
                    description="Over cap",
                    approval_id=req["id"],
                    db_path=db,
                )

            entry = ledger.record_expense(
                venture="tender-sniper",
                amount_usd=12.0,
                description="Domain registered",
                approval_id=req["id"],
                db_path=db,
            )
            self.assertEqual(entry["amount_usd"], 12.0)
            status = ledger.get_status(db_path=db)
            self.assertEqual(status["total_cost_usd"], 12.0)
            self.assertEqual(status["net_pnl_usd"], -12.0)


class TenderSniperV1Tests(unittest.TestCase):
    def test_cross_source_normalization_and_json_db_export(self) -> None:
        today = datetime.date(2026, 12, 13)
        eu_notice = TenderNotice(
            source="EU_TED",
            external_id="999999-2026",
            title="Italy &#8211; AI Cloud Data Platform &amp; Portal",
            buyer_name="City Digital Office",
            country="CZE",
            published_date="2026-12-10",
            deadline_date="2027-01-10",
            estimated_value=180_000.0,
            currency="EUR",
            cpv_codes=["72000000"],
            summary="Build an API-driven cloud analytics\r\nand automation portal.",
            source_url="https://ted.europa.eu/en/notice/-/detail/999999-2026",
            raw_language="eng",
        )
        uk_notice = TenderNotice(
            source="UK_CF",
            external_id="ocds-uk-1",
            title="CRM Platform Modernization",
            buyer_name="Bedford College",
            country="GBR",
            published_date="2026-12-11",
            deadline_date="2027-01-15",
            estimated_value=500_000.0,
            currency="GBP",
            cpv_codes=["48000000"],
            summary="Replace legacy CRM with cloud SaaS platform.",
            source_url="https://www.contractsfinder.service.gov.uk/Notice/ocds-uk-1",
            raw_language="eng",
        )
        us_notice = TenderNotice(
            source="US_SAM",
            external_id="sam-abc-123",
            title="Federal Cybersecurity Analytics Platform",
            buyer_name="General Services Administration",
            country="USA",
            published_date="2026-12-12",
            deadline_date="2027-01-20",
            estimated_value=300_000.0,
            currency="USD",
            cpv_codes=["541511"],
            summary="Cloud cybersecurity analytics and API integration.",
            source_url="https://sam.gov/opp/sam-abc-123/view",
            raw_language="eng",
        )
        expired_notice = TenderNotice(
            source="EU_TED",
            external_id="111111-2026",
            title="Old Software Maintenance",
            buyer_name="Legacy Office",
            country="DEU",
            published_date="2026-11-01",
            deadline_date="2026-12-01",
            estimated_value=50_000.0,
            currency="EUR",
            cpv_codes=["72000000"],
            summary="Expired tender.",
            source_url="https://ted.europa.eu/en/notice/-/detail/111111-2026",
            raw_language="eng",
        )

        self.assertGreaterEqual(score_tender(eu_notice, today=today)[0], 85)
        self.assertEqual(score_tender(expired_notice, today=today)[0], 0)

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tenders.sqlite3"
            data_dir = Path(tmp) / "data"
            stats = upsert_tenders([eu_notice, uk_notice, us_notice, expired_notice], db_path=db, today=today)
            self.assertEqual(stats["stored"], 3)
            self.assertEqual(stats["skipped_expired"], 1)

            # Verify amendment tracking when title changes on re-ingest
            eu_notice.title = "Italy - AI Cloud Data Platform & Portal (Amended)"
            stats2 = upsert_tenders([eu_notice], db_path=db, today=today)
            self.assertEqual(stats2["amended"], 1)

            manifest = export_json_db(db_path=db, data_dir=data_dir)
            self.assertEqual(manifest["schema_version"], "1.0")
            self.assertEqual(manifest["total_active"], 3)
            self.assertEqual(manifest["counts_by_region"], {"eu": 1, "uk": 1, "au": 0, "ca": 0, "us": 1})

            active = json.loads((data_dir / "v1" / "active.json").read_text(encoding="utf-8"))
            by_uid = {r["uid"]: r for r in active}

            # EU TED normalization assertions
            eu = by_uid["eu_ted:999999-2026"]
            self.assertEqual(eu["country_code"], "CZ")
            self.assertEqual(eu["country_name"], "Czechia")
            self.assertEqual(eu["language"], "en")
            self.assertNotIn("&#8211;", eu["title"])
            self.assertNotIn("\r\n", eu["summary"])
            self.assertEqual(eu["taxonomy"]["cpv_codes"], ["72000000"])
            self.assertIn("ai-ml", eu["taxonomy"]["categories"])

            # UK CF GBP -> EUR normalization assertions
            uk = by_uid["uk_cf:ocds-uk-1"]
            self.assertEqual(uk["country_code"], "GB")
            self.assertEqual(uk["region"], "UK")
            self.assertEqual(uk["budget"]["currency"], "GBP")
            self.assertEqual(uk["budget"]["amount_eur"], 590_000.0)
            self.assertEqual(uk["budget"]["band"], "mid")
            self.assertIn("crm-erp", uk["taxonomy"]["categories"])

            # US SAM NAICS + USD -> EUR normalization assertions
            us = by_uid["us_sam:sam-abc-123"]
            self.assertEqual(us["country_code"], "US")
            self.assertEqual(us["region"], "US")
            self.assertEqual(us["taxonomy"]["naics_codes"], ["541511"])
            self.assertEqual(us["taxonomy"]["cpv_codes"], [])
            self.assertIn("cybersecurity", us["taxonomy"]["categories"])

            top = fetch_top_tenders(db_path=db, limit=10)
            md = render_markdown_digest(top, generated_date="2026-12-13")
            html_out = render_html_digest(top, generated_date="2026-12-13")
            self.assertIn("Bedford College", md)
            self.assertIn("Tender Sniper", html_out)


if __name__ == "__main__":
    unittest.main()
