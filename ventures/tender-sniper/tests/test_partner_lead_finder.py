"""Unit tests for 100% Deterministic Partner Directory Scraper & Round-Robin Rotation."""

from __future__ import annotations

import unittest

from sniper.partner_lead_finder import (
    extract_best_email,
    extract_directory_links,
    extract_page_title,
    is_candidate_domain_allowed,
    is_valid_outreach_email,
    select_next_source,
    update_source_cursor,
)


class TestPartnerLeadFinder(unittest.TestCase):
    def test_domain_filter_blocks_aggregators_and_source_domain(self) -> None:
        self.assertFalse(is_candidate_domain_allowed("https://www.linkedin.com/in/someone"))
        self.assertFalse(is_candidate_domain_allowed("https://clutch.co/uk/it-services"))
        self.assertFalse(is_candidate_domain_allowed("https://iasme.co.uk/about", source_domain="iasme.co.uk"))
        self.assertTrue(is_candidate_domain_allowed("https://www.cybersafe-uk.co.uk/contact", source_domain="iasme.co.uk"))

    def test_extract_directory_links_deduplicates_by_domain(self) -> None:
        html_doc = """
        <a href="https://iasme.co.uk/home">Home</a>
        <a href="https://www.firm-a.co.uk/">Firm A</a>
        <a href="https://firm-a.co.uk/contact">Firm A Contact</a>
        <a href="https://linkedin.com/company/firm-a">LI</a>
        <a href="https://firm-b.ie/services">Firm B</a>
        """
        links = extract_directory_links(html_doc, "https://iasme.co.uk/dir/")
        self.assertEqual(links, ["https://www.firm-a.co.uk/", "https://firm-b.ie/services"])

    def test_email_validation_prefers_personal_domain_email(self) -> None:
        self.assertFalse(is_valid_outreach_email("noreply@cybersafe.co.uk"))
        self.assertFalse(is_valid_outreach_email("hero@2x.png"))
        self.assertFalse(is_valid_outreach_email("search-icon@2x.aspx"))
        self.assertFalse(is_valid_outreach_email("infocork@mtu.ac.uk"))
        self.assertFalse(is_candidate_domain_allowed("https://www.protect.airbus.com/"))
        self.assertFalse(is_candidate_domain_allowed("https://www.deloitte.com/ce/"))
        html_sample = '<a href="mailto:jane.mercer@cybersafe.co.uk">Email</a> info@cybersafe.co.uk'
        self.assertEqual(extract_best_email(html_sample, "cybersafe.co.uk"), "jane.mercer@cybersafe.co.uk")

    def test_round_robin_rotation_and_auto_exhaustion(self) -> None:
        state = {
            "sources": [
                {"id": "s1", "country": "UK", "status": "active", "cursor_offset": 0, "last_run_at": "2026-12-15T09:00:00Z"},
                {"id": "s2", "country": "Ireland", "status": "active", "cursor_offset": 0, "last_run_at": ""},
                {"id": "s3", "country": "UK", "status": "exhausted", "cursor_offset": 100, "last_run_at": ""},
            ]
        }
        picked = select_next_source(state, market="all")
        self.assertEqual(picked["id"], "s2")

        update_source_cursor(picked, total_links=20, slice_len=20, net_new_inserted=5, now_iso="2026-12-15T10:00:00Z")
        self.assertEqual(picked["cursor_offset"], 20)
        self.assertEqual(picked["status"], "exhausted")

        # Next pick rotates to s1
        picked2 = select_next_source(state, market="all")
        self.assertEqual(picked2["id"], "s1")

    def test_extract_page_title_trims_separators(self) -> None:
        self.assertEqual(
            extract_page_title("<html><head><title>BidCraft Advisory | Public Sector Tender Writing</title></head></html>"),
            "BidCraft Advisory",
        )


if __name__ == "__main__":
    unittest.main()
