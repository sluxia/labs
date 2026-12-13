"""Unit tests for company-core governance gates and tender-sniper scoring/rendering."""

from __future__ import annotations

import datetime
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "company-core" / "governance"))
sys.path.insert(0, str(REPO_ROOT / "ventures" / "tender-sniper"))

import ledger  # noqa: E402
from sniper.connectors import TenderNotice  # noqa: E402
from sniper.engine import fetch_top_tenders, render_html_digest, render_markdown_digest, score_tender, upsert_tenders  # noqa: E402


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

            # Over approved cap must still block
            with self.assertRaises(PermissionError):
                ledger.record_expense(
                    venture="tender-sniper",
                    amount_usd=20.0,
                    description="Over cap",
                    approval_id=req["id"],
                    db_path=db,
                )

            # Within approved cap succeeds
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


class TenderSniperTests(unittest.TestCase):
    def test_scoring_and_digest_generation(self) -> None:
        today = datetime.date(2026, 12, 13)
        good_notice = TenderNotice(
            source="EU_TED",
            external_id="999999-2026",
            title="AI Cloud Data Platform Modernization",
            buyer_name="City Digital Office",
            country="CZE",
            published_date="2026-12-10",
            deadline_date="2027-01-10",
            estimated_value=180_000.0,
            currency="EUR",
            cpv_codes=["72000000"],
            summary="Build an API-driven cloud analytics and automation portal.",
            source_url="https://ted.europa.eu/en/notice/-/detail/999999-2026",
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

        score, _ = score_tender(good_notice, today=today)
        self.assertGreaterEqual(score, 85)
        exp_score, _ = score_tender(expired_notice, today=today)
        self.assertEqual(exp_score, 0)

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tenders.sqlite3"
            stats = upsert_tenders([good_notice, expired_notice], db_path=db, today=today)
            self.assertEqual(stats["stored"], 1)
            self.assertEqual(stats["skipped_expired"], 1)

            top = fetch_top_tenders(db_path=db, limit=10)
            self.assertEqual(len(top), 1)
            md = render_markdown_digest(top, generated_date="2026-12-13")
            html_out = render_html_digest(top, generated_date="2026-12-13")
            self.assertIn("AI Cloud Data Platform Modernization", md)
            self.assertIn("https://ted.europa.eu/en/notice/-/detail/999999-2026", md)
            self.assertIn("Tender Sniper", html_out)


if __name__ == "__main__":
    unittest.main()
