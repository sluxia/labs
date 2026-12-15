"""Unit tests for Partner Gatekeeper Lead Finder & Email/Domain filters."""

from __future__ import annotations

import unittest

from sniper.partner_lead_finder import (
    extract_best_email,
    extract_page_title,
    is_candidate_domain_allowed,
    is_valid_outreach_email,
)


class TestPartnerLeadFinder(unittest.TestCase):
    def test_domain_filter_blocks_aggregators_and_allows_consultancies(self) -> None:
        self.assertFalse(is_candidate_domain_allowed("https://www.linkedin.com/in/someone"))
        self.assertFalse(is_candidate_domain_allowed("https://clutch.co/uk/it-services"))
        self.assertFalse(is_candidate_domain_allowed("https://www.gov.uk/guidance/test"))
        self.assertTrue(is_candidate_domain_allowed("https://www.cybersafe-uk.co.uk/contact"))
        self.assertTrue(is_candidate_domain_allowed("https://bidcraft.ie/"))

    def test_email_validation_blocks_junk_and_prefers_personal_domain_email(self) -> None:
        self.assertFalse(is_valid_outreach_email("noreply@cybersafe.co.uk"))
        self.assertFalse(is_valid_outreach_email("hero@2x.png"))
        self.assertFalse(is_valid_outreach_email("user@sentry.io"))
        self.assertTrue(is_valid_outreach_email("jane.mercer@cybersafe.co.uk"))

        html_sample = """
        <p>Contact info@cybersafe.co.uk or reach jane.mercer@cybersafe.co.uk directly.
        Ignored: noreply@cybersafe.co.uk and test@example.com.</p>
        """
        best = extract_best_email(html_sample, "cybersafe.co.uk")
        self.assertEqual(best, "jane.mercer@cybersafe.co.uk")

    def test_extract_page_title_trims_separators(self) -> None:
        self.assertEqual(
            extract_page_title("<html><head><title>BidCraft Advisory | Public Sector Tender Writing</title></head></html>"),
            "BidCraft Advisory",
        )


if __name__ == "__main__":
    unittest.main()
