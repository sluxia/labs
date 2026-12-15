import sys
import unittest
from pathlib import Path

VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(VENTURE_ROOT))

from social.mgr_review import build_publish_json, evaluate_bundle, run_hard_qa_checks  # noqa: E402


class MgrReviewerTests(unittest.TestCase):
    def _valid_bundle(self):
        return {
            "kind": "roundup",
            "slug": "roundup-uk-all-closing_soon-20261214-1400",
            "headline": "Top 3 UK IT & Digital Tenders Closing Soon",
            "voiceover_script": (
                "Here are the top three United Kingdom technology tenders closing soon. "
                "Number one: Teesside University. One million pounds for Curriculum Management System. "
                "For these three contracts and hundreds of other open tenders available right now, "
                "take action today and start your free three-day trial at Open I T Tenders dot com."
            ),
            "caption": (
                "Top 3 UK IT Tenders Closing Soon\n\n"
                "1. Teesside University (GBP 1.0M)\n\n"
                "Full bid briefs and 3-day free trial in bio.\n"
                "#GovTech #ITTenders #PublicSectorIT"
            ),
            "captions": {
                "youtube_title": "Top 3 UK IT & Digital Tenders Closing Soon",
                "youtube": (
                    "Top 3 UK IT & Digital Tenders Closing Soon\n\n"
                    "1. Teesside University: Curriculum Management System (GBP 1.0M)\n\n"
                    "Check the link in our channel bio for full bid briefs and a 3-day free trial.\n\n"
                    "#Shorts #GovTech #ITTenders #PublicSectorIT"
                ),
            },
        }

    def test_valid_bundle_approves_cleanly(self):
        verdict = evaluate_bundle(self._valid_bundle(), check_media=False, use_llm=False)
        self.assertEqual(verdict["decision"], "APPROVED")
        self.assertGreaterEqual(verdict["score"], 4)

    def test_rejects_single_line_url_and_missing_youtube_caption(self):
        b = self._valid_bundle()
        b["caption"] = "Single line caption with https://openittenders.com/ #GovTech"
        b["captions"] = {}
        failures = run_hard_qa_checks(b, check_media=False)
        self.assertTrue(any("multi-lined" in f for f in failures))
        self.assertTrue(any("not contain a URL" in f for f in failures))
        self.assertTrue(any("YouTube caption" in f for f in failures))

    def test_rejects_opsec_leak_and_undisclosed_and_ellipsis(self):
        b = self._valid_bundle()
        b["voiceover_script"] = "Built with Astro and Cloudflare D1... Undisclosed budget."
        failures = run_hard_qa_checks(b, check_media=False)
        self.assertTrue(any("OpSec" in f for f in failures))
        self.assertTrue(any("Undisclosed" in f for f in failures))
        self.assertTrue(any("..." in f for f in failures))
        self.assertTrue(any("Open I T Tenders dot com" in f for f in failures))


    def test_build_publish_json_is_valid_and_complete(self):
        import json as _json

        raw = build_publish_json(self._valid_bundle())
        self.assertTrue(raw.startswith("{") and raw.endswith("}"))
        parsed = _json.loads(raw)
        for key in ("slug", "kind", "caption", "youtube_title", "youtube_caption", "instagram", "facebook", "linkedin", "x"):
            self.assertIn(key, parsed)
            self.assertTrue(parsed[key])
        self.assertIn("\n", parsed["caption"])
        self.assertIn("\n", parsed["youtube_caption"])
        self.assertNotIn("http://", raw.lower())
        self.assertNotIn("https://", raw.lower())


if __name__ == "__main__":
    unittest.main()
