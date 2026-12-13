"""Unit tests for modular 5-per-market portals, standardized HTTP client, 3-tier dedup, and health ledger."""

from __future__ import annotations

import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sniper.connectors import TenderNotice
from sniper.dedup import deduplicate_notices
from sniper.health import PortalRunResult, record_portal_health, summarize_health
from sniper.http_client import USER_AGENT_POOL, _decompress_bytes, build_headers, next_user_agent
from sniper.normalize import SOURCE_MAP
from sniper.platforms.readytech_tenders import parse_readytech_search_html
from sniper.portals import PHASE_1_PORTALS


class TestPortalRegistryAndSchema(unittest.TestCase):
    def test_minimum_five_portals_per_phase_1_market(self) -> None:
        by_market: dict[str, list[str]] = {}
        for p in PHASE_1_PORTALS:
            by_market.setdefault(p.market, []).append(p.source_id)

        for market in ("uk", "ie", "au", "ca", "eu_en"):
            self.assertIn(market, by_market, f"Missing market {market}")
            self.assertGreaterEqual(
                len(by_market[market]),
                5,
                f"Market {market} has only {len(by_market[market])} portals; minimum 5 required.",
            )
        self.assertGreaterEqual(len(PHASE_1_PORTALS), 25)

    def test_all_portal_sources_exist_in_schema_and_source_map(self) -> None:
        schema = json.loads((ROOT / "schema" / "tender.v1.schema.json").read_text(encoding="utf-8"))
        allowed = set(schema["properties"]["source"]["enum"])
        for p in PHASE_1_PORTALS:
            self.assertIn(p.source_id, SOURCE_MAP, f"{p.source_id} missing from SOURCE_MAP")
            norm_source = SOURCE_MAP[p.source_id]
            self.assertIn(norm_source, allowed, f"{norm_source} missing from tender.v1.schema.json enum")


class TestStandardizedHttpClient(unittest.TestCase):
    def test_user_agent_rotates_and_headers_complete(self) -> None:
        uas = [next_user_agent() for _ in range(len(USER_AGENT_POOL))]
        self.assertEqual(len(set(uas)), len(USER_AGENT_POOL))
        hdrs = build_headers(referer="https://example.gov.uk/")
        self.assertIn("User-Agent", hdrs)
        self.assertIn("Accept-Language", hdrs)
        self.assertIn("Accept-Encoding", hdrs)
        self.assertEqual(hdrs["Referer"], "https://example.gov.uk/")

    def test_gzip_decompression(self) -> None:
        raw = b'{"ok": true}'
        compressed = gzip.compress(raw)
        self.assertEqual(_decompress_bytes(compressed, "gzip"), raw)
        self.assertEqual(_decompress_bytes(raw, ""), raw)


class TestCrossPortalDeduplication(unittest.TestCase):
    def test_merges_uk_fts_and_uk_cf_duplicate_preserving_richest_fields(self) -> None:
        fts = TenderNotice(
            source="UK_FTS",
            external_id="ocds-h6vhtk-07cf56",
            title="Customer Relationship Management Platform (CRM)",
            buyer_name="Bedford College",
            country="GBR",
            published_date="2026-12-10",
            deadline_date="2027-01-11",
            estimated_value=None,
            currency=None,
            cpv_codes=["72000000"],
            summary="Short summary.",
            source_url="https://www.find-tender.service.gov.uk/Notice/07cf56",
            raw_language="eng",
        )
        cf = TenderNotice(
            source="UK_CF",
            external_id="ocds-b5fd17-b7092576",
            title="CA18812 - Customer Relationship Management Platform (CRM)",
            buyer_name="Bedford College",
            country="GBR",
            published_date="2026-12-10",
            deadline_date="2027-01-11",
            estimated_value=800000.0,
            currency="GBP",
            cpv_codes=["48445000"],
            summary="Full detailed specification for a cloud CRM platform across all campuses.",
            source_url="https://www.contractsfinder.service.gov.uk/Notice/b7092576",
            raw_language="eng",
        )
        deduped, stats = deduplicate_notices([fts, cf])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(stats.merged_count, 1)
        winner = deduped[0]
        self.assertEqual(winner.source, "UK_FTS")
        self.assertEqual(winner.estimated_value, 800000.0)
        self.assertEqual(winner.currency, "GBP")
        self.assertEqual(winner.cpv_codes, ["48445000", "72000000"])
        self.assertIn("Full detailed specification", winner.summary)

    def test_merges_amended_reissued_notice_keeping_latest_deadline(self) -> None:
        v1 = TenderNotice(
            source="UK_CF",
            external_id="ocds-1",
            title="GB-Middlesbrough: Curriculum Management System",
            buyer_name="Teesside University",
            country="GBR",
            published_date="2026-12-01",
            deadline_date="2027-01-15",
            estimated_value=1000000.0,
            currency="GBP",
            cpv_codes=["48000000"],
            summary="Original notice.",
            source_url="https://www.contractsfinder.service.gov.uk/Notice/1",
            raw_language="eng",
        )
        v2 = TenderNotice(
            source="UK_CF",
            external_id="ocds-2",
            title="GB-Middlesbrough: Curriculum Management System",
            buyer_name="Teesside University",
            country="GBR",
            published_date="2026-12-07",
            deadline_date="2027-01-22",
            estimated_value=1000000.0,
            currency="GBP",
            cpv_codes=["72000000"],
            summary="Updated notice with extended deadline and cloud scope.",
            source_url="https://www.contractsfinder.service.gov.uk/Notice/2",
            raw_language="eng",
        )
        deduped, stats = deduplicate_notices([v1, v2])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(stats.merged_count, 1)
        self.assertEqual(deduped[0].deadline_date, "2027-01-22")


class TestReadyTechAUParserAndHealth(unittest.TestCase):
    def test_readytech_victoria_html_parsing(self) -> None:
        sample = """
        <tr>
          <td><b>RFP2026-ERMS</b><br><span class="tender-row-state">Open</span></td>
          <td>
            <div><a href="/tender/view?id=340974" class="strong tenderRowTitle"> Electronic Record Management System </a></div>
            <div><span class="line-item-detail">Issued by: State Trustees Limited</span></div>
            <div><span class="line-item-detail">UNSPSC: 43232202 - Document management software</span></div>
          </td>
          <td>Closes 25 Jan 2027</td>
        </tr>
        """
        rows = parse_readytech_search_html(sample, "https://www.tenders.vic.gov.au")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "340974")
        self.assertEqual(rows[0]["buyer_name"], "State Trustees Limited")
        self.assertEqual(rows[0]["cpv_codes"], ["43232202"])
        self.assertEqual(rows[0]["deadline_date"], "2027-01-25")

    def test_health_ledger_records_and_flags_failures(self) -> None:
        results = [
            PortalRunResult("AU_VIC", "au", "www.tenders.vic.gov.au", "HEALTHY", 14, 620, 200, None),
            PortalRunResult("AU_AUSTENDER", "au", "www.tenders.gov.au", "FAILED", 0, 410, 403, "HTTP Error 403"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.sqlite3"
            record_portal_health(results, db)
            summary = summarize_health(results)
            self.assertEqual(summary["healthy_portals"], 1)
            self.assertEqual(summary["failed_portals"], 1)
            self.assertEqual(len(summary["flagged"]), 1)
            self.assertEqual(summary["flagged"][0]["source"], "AU_AUSTENDER")


if __name__ == "__main__":
    unittest.main()
