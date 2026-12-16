import unittest
from sniper.dispatch_daily import build_webhook_payload, is_safe_webhook_url


class TestDispatchDailyWebhooks(unittest.TestCase):
    def test_ssrf_guard(self):
        self.assertTrue(is_safe_webhook_url("https://hooks.airtable.com/workflows/v1/genericWebhook/app123/wfl456/wtr789"))
        self.assertFalse(is_safe_webhook_url("http://hooks.airtable.com/workflows/v1/genericWebhook"))
        self.assertFalse(is_safe_webhook_url("https://127.0.0.1/hook"))
        self.assertFalse(is_safe_webhook_url("https://169.254.169.254/latest/meta-data"))
        self.assertFalse(is_safe_webhook_url("https://10.0.0.5/hook"))
        self.assertFalse(is_safe_webhook_url("https://localhost:8080/hook"))

    def test_webhook_payload_schema_and_opsec(self):
        raw_tender = {
            "uid": "uk_fts:OCDS-12345",
            "slug": "uk-nhs-cloud-platform-12345",
            "title": "Cloud & AI Platform Modernization Services",
            "buyer": {"name": "NHS England"},
            "region": "UK",
            "country_name": "United Kingdom",
            "budget": {"currency": "GBP", "amount": 250000, "amount_eur": 295000},
            "deadline_at": "2027-01-20T17:00:00Z",
            "taxonomy": {"categories": ["cloud-infra", "ai-ml"]},
            "_meta": {"portal": "uk_fts"},
        }
        payload = build_webhook_payload(
            event="tenders.new",
            sent_at="2026-12-16T06:00:00Z",
            company="Sluxia Labs",
            tenders=[raw_tender],
            api_base="https://openittenders.com",
        )
        self.assertEqual(payload["event"], "tenders.new")
        self.assertEqual(payload["company"], "Sluxia Labs")
        self.assertEqual(payload["count"], 1)
        item = payload["tenders"][0]
        self.assertEqual(payload["latest_tender"], item)
        self.assertNotIn("uid", item)
        self.assertNotIn("_meta", item)
        self.assertEqual(
            set(item.keys()),
            {
                "slug",
                "title",
                "buyer",
                "region",
                "country",
                "budget_text",
                "budget_eur",
                "deadline_at",
                "categories",
                "categories_text",
                "url",
            },
        )
        self.assertEqual(item["budget_text"], "GBP 250,000 (~EUR 295,000)")
        self.assertEqual(item["budget_eur"], 295000)
        self.assertEqual(item["deadline_at"], "2027-01-20")
        self.assertEqual(item["categories"], ["Cloud & Infrastructure", "AI & Machine Learning"])
        self.assertEqual(item["categories_text"], "Cloud & Infrastructure, AI & Machine Learning")
        self.assertEqual(item["url"], "https://openittenders.com/tender/uk-nhs-cloud-platform-12345/")


if __name__ == "__main__":
    unittest.main()
