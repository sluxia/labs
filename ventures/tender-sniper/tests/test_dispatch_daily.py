import io
import json
import unittest
from unittest import mock
from sniper.dispatch_daily import (
    build_webhook_payload,
    is_safe_webhook_url,
    match_since,
    render_email_html,
    sync_tenders_to_d1,
)
from sniper.llm_refiner import is_non_english_notice


class TestDispatchDailyWebhooks(unittest.TestCase):
    def test_ssrf_guard(self):
        self.assertTrue(is_safe_webhook_url("https://hooks.airtable.com/workflows/v1/genericWebhook/app123/wfl456/wtr789"))
        self.assertFalse(is_safe_webhook_url("http://hooks.airtable.com/workflows/v1/genericWebhook"))
        self.assertFalse(is_safe_webhook_url("https://127.0.0.1/hook"))
        self.assertFalse(is_safe_webhook_url("https://169.254.169.254/latest/meta-data"))
        self.assertFalse(is_safe_webhook_url("https://10.0.0.5/hook"))
        self.assertFalse(is_safe_webhook_url("https://localhost:8080/hook"))

    def test_webhook_payload_schema_utms_and_opsec(self):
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
            item["url"],
            "https://openittenders.com/tender/uk-nhs-cloud-platform-12345/?utm_source=subscriber_webhook&utm_medium=webhook&utm_campaign=daily_push",
        )

    def test_email_html_includes_briefing_utm_tags(self):
        html_out = render_email_html(
            {"company_name": "Sluxia Labs", "unsubscribe_token": "tok_abc", "digest_frequency": "daily"},
            [
                {
                    "slug": "uk-nhs-cloud-platform-12345",
                    "title": "Cloud & AI Platform Modernization Services",
                    "buyer": {"name": "NHS England"},
                    "region": "UK",
                    "country_name": "United Kingdom",
                    "budget": {"currency": "GBP", "amount": 250000},
                    "deadline_at": "2027-01-20",
                }
            ],
        )
        self.assertIn("logo-email.png", html_out)
        self.assertIn("max-width:820px", html_out)
        self.assertNotIn(" team,", html_out)
        self.assertIn(
            "tender/uk-nhs-cloud-platform-12345/?utm_source=briefing_email&utm_medium=email&utm_campaign=daily_digest&utm_content=tender_brief",
            html_out,
        )
        self.assertIn(
            "/workspace/?utm_source=briefing_email&utm_medium=email&utm_campaign=daily_digest&utm_content=workspace_cta",
        html_out,
        )
        self.assertIn("/api/unsubscribe?token=tok_abc", html_out)

    def test_match_since_holds_back_unenriched_and_non_english_tenders(self):
        sub = {
            "target_markets_json": '["UK","EU","CA"]',
            "categories_json": '["cloud-infra","software-dev"]',
            "min_value_eur": 0,
            "min_lead_days": 0,
            "must_have_keywords": "",
            "exclude_keywords": "",
        }
        tenders = [
            {
                "uid": "uk_fts:unenriched-1",
                "slug": "uk-fts-gb-unenriched-cloud-11111111",
                "title": "Unenriched Cloud Platform Migration",
                "region": "UK",
                "country_code": "GB",
                "first_seen_at": "2026-12-17T06:01:00Z",
                "deadline_at": "2027-02-15",
                "taxonomy": {"categories": ["cloud-infra"]},
                "fit_score": 90,
            },
            {
                "uid": "eu_ted:dutch-1",
                "slug": "eu-ted-utilities-nl-crisis-communicatie-4ea746a1",
                "title": "Crisis Communicatie Platform en Bedrijfs Bedienings Platform",
                "region": "EU",
                "country_code": "NL",
                "first_seen_at": "2026-12-17T06:01:00Z",
                "analyzed_at": "2026-12-17T06:30:00Z",
                "executive_summary": "Enriched summary",
                "deadline_at": "2027-02-15",
                "taxonomy": {"categories": ["software-dev"]},
                "fit_score": 88,
            },
            {
                "uid": "uk_fts:backfilled-1",
                "slug": "uk-fts-gb-enriched-cloud-22222222",
                "title": "Enriched Cloud & Data Modernization",
                "region": "UK",
                "country_code": "GB",
                "first_seen_at": "2026-12-16T06:01:00Z",
                "analyzed_at": "2026-12-16T06:32:00Z",
                "executive_summary": "Cabinet Office seeks a cloud partner to modernize core data services.",
                "summary": "RAW PORTAL SUMMARY",
                "deadline_at": "2027-02-15",
                "taxonomy": {"categories": ["cloud-infra"]},
                "fit_score": 85,
            },
        ]
        # Last email sent at 06:05 UTC on Dec 16 -> backfilled tender (analyzed 06:32 UTC Dec 16) is included,
        # while unenriched tender and Dutch tender are excluded!
        matched = match_since(tenders, sub, "2026-12-16T06:05:00Z")
        self.assertEqual([m["uid"] for m in matched], ["uk_fts:backfilled-1"])

        html_out = render_email_html(
            {"company_name": "Sluxia Labs", "unsubscribe_token": "tok_abc", "digest_frequency": "daily"},
            matched,
        )
        self.assertIn("Cabinet Office seeks a cloud partner", html_out)
        self.assertNotIn("RAW PORTAL SUMMARY", html_out)
        self.assertTrue(is_non_english_notice("Crisis Communicatie Platform en Bedrijfs Bedienings Platform")[0])
        self.assertFalse(is_non_english_notice("Provision of Cloud Backup for Tailte Éireann")[0])

    def test_sync_tenders_to_d1_chunks_large_payloads_and_rejects_silent_zero_upsert(self):
        sent_requests = []

        def fake_urlopen(req, timeout=45):
            body = json.loads(req.data.decode("utf-8"))
            sent_requests.append({
                "headers": dict(req.header_items()),
                "body": body,
            })
            idx = len(sent_requests)
            resp = {
                "ok": True,
                "synced_at": f"2026-12-17T06:05:0{idx}.000Z",
                "upserted": len(body["tenders"]),
                "vetoed_removed": 0,
                "pruned_stale": 3 if body.get("prune") else 0,
            }
            m = mock.MagicMock()
            m.__enter__.return_value = io.BytesIO(json.dumps(resp).encode("utf-8"))
            return m

        tenders = [{"slug": f"uk-fts-gb-tender-{i:04d}-12345678", "uid": f"uk_fts:{i}"} for i in range(250)]
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = sync_tenders_to_d1(
                tenders,
                prune=True,
                chunk_size=100,
                api_base="https://openittenders.com",
                internal_secret="sec_test",
            )

        self.assertEqual(res["chunks"], 3)
        self.assertEqual(res["upserted"], 250)
        self.assertEqual(res["pruned_stale"], 3)
        self.assertEqual(len(sent_requests), 3)
        self.assertFalse(sent_requests[0]["body"]["prune"])
        self.assertFalse(sent_requests[1]["body"]["prune"])
        self.assertTrue(sent_requests[2]["body"]["prune"])
        self.assertEqual(sent_requests[2]["body"]["prune_before"], "2026-12-17T06:05:01.000Z")
        self.assertIn("Chrome/131.0.0.0", sent_requests[0]["headers"].get("User-agent", ""))

        # Verify silent 0-upsert raises RuntimeError immediately
        def fake_zero_urlopen(req, timeout=45):
            m = mock.MagicMock()
            m.__enter__.return_value = io.BytesIO(b'{"ok":true,"upserted":0,"vetoed_removed":0}')
            return m

        with mock.patch("urllib.request.urlopen", side_effect=fake_zero_urlopen):
            with self.assertRaises(RuntimeError):
                sync_tenders_to_d1(
                    [{"slug": "uk-1", "uid": "uk:1"}],
                    api_base="https://openittenders.com",
                    internal_secret="sec_test",
                )


if __name__ == "__main__":
    unittest.main()
