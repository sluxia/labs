import unittest
from datetime import datetime, timezone

from social.run_weekly_newsletter import format_newsletter_markdown, select_newsletter_tenders


class WeeklyNewsletterTests(unittest.TestCase):
    def test_select_and_format_clean_newsletter(self) -> None:
        now = datetime(2026, 12, 14, 7, 45, tzinfo=timezone.utc)
        pool = [
            {
                "slug": "uk-fts-gb-cloud-platform-111",
                "region": "UK",
                "country_code": "GB",
                "title": "TRCD3068 - Cloud Migration Platform",
                "buyer_name": "Department for Transport",
                "deadline_at": "2027-01-12",
                "budget_eur": 450000,
                "score": 92,
                "payload": {
                    "budget": {"amount": 380000, "currency": "GBP", "amount_eur": 450000},
                    "summary": "Design and build a managed cloud data platform for regional transport reporting.",
                },
            },
            {
                "slug": "ca-canadabuys-ca-ai-assistant-222",
                "region": "CA",
                "country_code": "CA",
                "title": "AI Regulatory Intelligence Solution",
                "buyer_name": "Treasury Board of Canada",
                "deadline_at": "2027-01-18",
                "budget_eur": 800000,
                "score": 88,
                "payload": {
                    "budget": {"amount": 1200000, "currency": "CAD", "amount_eur": 800000},
                    "summary": "Develop an English-language AI regulatory analysis tool for policy reviewers.",
                },
            },
        ]
        chosen = select_newsletter_tenders(pool, count=2, now=now)
        self.assertEqual(len(chosen), 2)
        self.assertEqual(chosen[0]["slug"], "ca-canadabuys-ca-ai-assistant-222")

        edition = format_newsletter_markdown(chosen, now=now)
        md = edition["markdown"]
        self.assertNotIn("—", md)
        self.assertNotIn("!", md)
        self.assertNotIn("TRCD3068", md)
        self.assertIn("[Open full bid brief and official notice link →](https://openittenders.com/tender/", md)
        self.assertIn("utm_source=devto&utm_medium=syndication", md)
        self.assertIn("/tools/readiness-check/", md)
        self.assertIn("GBP 380k", md)
        self.assertIn("CAD 1.2M", md)


if __name__ == "__main__":
    unittest.main()
