import json
import sys
import tempfile
import unittest
from pathlib import Path

VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(VENTURE_ROOT))

from social.run_social import main as run_social_main  # noqa: E402
from social.script_and_captions import generate_social_copy, validate_social_copy  # noqa: E402


class SocialAgentTests(unittest.TestCase):
    def test_generate_social_copy_and_opsec_guard(self):
        tender = {
            "slug": "uk-nhs-cloud-modernization",
            "uid": "uk-fts-123",
            "region": "UK",
            "country_code": "GB",
            "title": "NHS Cloud Infrastructure Modernization & Managed Security",
            "buyer_name": "NHS England",
            "deadline_at": "2027-02-15T12:00:00Z",
            "budget_eur": 450000,
            "payload": {
                "summary": "Delivery of resilient cloud hosting, zero-trust identity, and 24/7 managed security operations."
            },
        }
        res = generate_social_copy(tender)
        self.assertTrue(len(res["voiceover_script"]) >= 50)
        for platform in ("linkedin", "instagram", "facebook", "x", "youtube"):
            self.assertIn(platform, res["captions"])
            self.assertTrue(res["captions"][platform])
            self.assertIn("\n", res["captions"][platform])
        # Direct tender URLs on X & LinkedIn
        expected_url = "https://openittenders.com/tender/uk-nhs-cloud-modernization/"
        self.assertIn(expected_url, res["captions"]["x"])
        self.assertIn(expected_url, res["captions"]["linkedin"])
        # Strictly zero URLs on Instagram, Facebook, YouTube, and unified fallback caption
        for zero_url_platform in ("instagram", "facebook", "youtube", "youtube_title"):
            self.assertNotIn("http://", res["captions"][zero_url_platform].lower())
            self.assertNotIn("https://", res["captions"][zero_url_platform].lower())
        self.assertIn("\n", res["caption"])
        self.assertNotIn("http://", res["caption"].lower())
        self.assertNotIn("https://", res["caption"].lower())
        self.assertLessEqual(len(res["caption"]), 260)
        self.assertLessEqual(len(res["captions"]["x"]), 280)
        self.assertTrue(res["captions"]["youtube_title"])
        self.assertLessEqual(len(res["captions"]["youtube_title"]), 100)
        self.assertIn("#Shorts", res["captions"]["youtube"])

    def test_voiceover_normalizes_numbers_currencies_dates_and_underscores(self):
        tender = {
            "slug": "uk-fts-gb-cpt-26-25-market-data-subscription",
            "uid": "uk-fts-999",
            "region": "UK",
            "country_code": "GB",
            "title": "CPT_26_25_Market_Data_Subscription",
            "buyer_name": "Teesside University",
            "deadline_at": "2027-01-22T12:00:00Z",
            "payload": {
                "budget": {"amount": 1000000, "currency": "GBP"},
                "summary": "Cloud platform worth GBP 1,000,000 with 24/7 support due 2027-01-22.",
            },
        }
        res = generate_social_copy(tender)
        vo = res["voiceover_script"]
        self.assertNotIn("_", vo)
        self.assertNotIn("GBP", vo)
        self.assertNotIn("2027-01-22", vo)
        self.assertRegex(vo, r"one million pounds")
        self.assertRegex(vo, r"January twenty-second, twenty twenty-seven")
        self.assertRegex(vo, r"three-day trial")
        self.assertIn("Open I T Tenders dot com", vo)
        self.assertNotRegex(vo, r"\d")

    def test_complete_sentences_no_buyer_repetition_and_slot_rotation(self):
        from datetime import datetime, timezone
        from social.script_and_captions import select_social_variant

        tender = {
            "slug": "uk-fts-gb-waste-back-office",
            "uid": "uk-fts-555",
            "region": "UK",
            "country_code": "GB",
            "title": "Waste back-office and In-Cab Solution for Denbighshire County Council",
            "buyer_name": "Denbighshire County Council",
            "deadline_at": "2027-01-20T12:00:00Z",
            "payload": {
                "summary": (
                    "Denbighshire County Council is seeking to procure and implement a new, modern integrated "
                    "platform to manage waste, recycling and streetscene services. The Council wishes to appoint "
                    "a single supplier under a multi-year framework agreement with optional extensions."
                )
            },
        }
        t1 = datetime(2026, 12, 14, 0, 17, tzinfo=timezone.utc)
        t2 = datetime(2026, 12, 14, 2, 17, tzinfo=timezone.utc)
        res1 = generate_social_copy(tender, now=t1)
        res2 = generate_social_copy(tender, now=t2)

        vo1 = res1["voiceover_script"]
        self.assertNotIn("...", vo1)
        self.assertEqual(vo1.count("Denbighshire County Council"), 1)
        self.assertIn("Open I T Tenders dot com", vo1)
        self.assertEqual(res1["theme"], "light")
        self.assertEqual(res2["theme"], "dark")
        self.assertNotEqual(select_social_variant(t1)["opener"], select_social_variant(t2)["opener"])
        self.assertNotEqual(select_social_variant(t1)["closer"], select_social_variant(t2)["closer"])

    def test_omits_missing_budget_and_deadline_across_all_captions(self):
        tender = {
            "slug": "ca-canadabuys-ca-strategic-comms",
            "uid": "ca-123",
            "region": "CA",
            "country_code": "CA",
            "title": "Strategic Communications Network Modernization",
            "buyer_name": "Public Services and Procurement Canada",
            "deadline_at": "",
            "budget_eur": None,
            "payload": {
                "summary": "Modernization of strategic communications infrastructure across northern regions. Multi-year delivery expected."
            },
        }
        res = generate_social_copy(tender)
        for name, text in [("voiceover", res["voiceover_script"]), *res["captions"].items()]:
            self.assertNotIn("Undisclosed", text, f"Unexpected Undisclosed in {name}")
            self.assertNotIn("Open deadline", text, f"Unexpected Open deadline in {name}")
            self.assertNotIn("...", text, f"Unexpected mid-sentence ellipsis in {name}")

    def test_validate_social_copy_rejects_opsec_leaks(self):
        with self.assertRaises(ValueError):
            validate_social_copy(
                {
                    "voiceover_script": "Built with Astro and Cloudflare D1.",
                    "captions": {"linkedin": "ok", "instagram": "ok", "facebook": "ok", "x": "ok"},
                }
            )
        with self.assertRaises(ValueError):
            validate_social_copy(
                {
                    "voiceover_script": "Clean tender brief.",
                    "captions": {"linkedin": "Go/No-Go verdict inside!", "instagram": "ok", "facebook": "ok", "x": "ok"},
                }
            )

    def test_cli_produce_dry_run_with_local_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            active_json = tmp_path / "active.json"
            active_json.write_text(
                json.dumps(
                    [
                        {
                            "slug": "ie-gov-cyber-audit",
                            "uid": "ie-1",
                            "region": "IE",
                            "country_code": "IE",
                            "title": "National Cyber Security Audit Services",
                            "buyer": {"name": "Office of the Government CIO"},
                            "budget": {"amount": 180000, "currency": "EUR", "amount_eur": 180000},
                            "deadline_at": "2027-03-01T17:00:00Z",
                            "summary": "Independent penetration testing and cloud compliance assessment.",
                        }
                    ]
                ),
                encoding="utf-8",
            )
            out_dir = tmp_path / "social_out"
            argv_backup = sys.argv
            try:
                sys.argv = [
                    "run_social.py",
                    "produce",
                    "--local-json",
                    str(active_json),
                    "--out-dir",
                    str(out_dir),
                    "--skip-media",
                    "--dry-run",
                ]
                rc = run_social_main()
                self.assertEqual(rc, 0)
            finally:
                sys.argv = argv_backup

            bundle_path = out_dir / "ie-gov-cyber-audit" / "bundle.json"
            self.assertTrue(bundle_path.exists())
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            self.assertEqual(bundle["aspect_ratio"], "9:16 (1080x1920)")
            self.assertIn("linkedin", bundle["captions"])


if __name__ == "__main__":
    unittest.main()
