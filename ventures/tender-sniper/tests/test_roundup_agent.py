import json
import sys
import tempfile
import unittest
from pathlib import Path

VENTURE_ROOT = Path(__file__).resolve().parents[1]
if str(VENTURE_ROOT) not in sys.path:
    sys.path.insert(0, str(VENTURE_ROOT))

from social.run_roundup import (  # noqa: E402
    build_roundup_content,
    build_roundup_themes,
    clean_full_roundup_title,
    select_roundup_set,
)


class RoundupAgentTests(unittest.TestCase):
    def test_theme_matrix_has_broad_diversity(self):
        themes = build_roundup_themes()
        self.assertGreaterEqual(len(themes), 30)
        markets = {t["market"] for t in themes}
        self.assertTrue({"UK", "CA", "AU", "IE", "EU", "ALL"}.issubset(markets))

    def test_full_title_not_chopped_and_ref_prefix_stripped(self):
        raw = 'Tender 69/2026 - Mentoring Programme "Empowering Business Through AI Awareness"'
        cleaned = clean_full_roundup_title(raw)
        self.assertIn("AI Awareness", cleaned)
        self.assertNotIn("Tender 69/2026", cleaned)
        self.assertNotIn('"', cleaned)

    def test_roundup_filters_non_english_and_omits_undisclosed(self):
        pool = [
            {
                "slug": "uk-1",
                "region": "UK",
                "title": 'Tender 69/2026 - Empowering Business Through AI Awareness',
                "buyer_name": "Newry Council",
                "deadline_at": "2027-02-01",
                "score": 90,
                "payload": {
                    "budget": {"amount": 90000, "currency": "GBP"},
                    "summary": "Cloud AI mentoring programme for local enterprises.",
                },
            },
            {
                "slug": "uk-welsh",
                "region": "UK",
                "title": "Dangosfwrdd Map Gwasanaethau Chwaraeon",
                "buyer_name": "Sport Wales",
                "deadline_at": "2027-02-02",
                "score": 95,
                "payload": {"summary": "Mae Chwaraeon Cymru wedi datblygu diffiniad cyffredin."},
            },
            {
                "slug": "uk-2",
                "region": "UK",
                "title": "Cloud Hosting Modernization Platform",
                "buyer_name": "UK Sport",
                "deadline_at": "2027-02-05",
                "score": 88,
                "payload": {
                    "budget": {},
                    "summary": "Headless CMS and cloud hosting platform.",
                },
            },
            {
                "slug": "uk-3",
                "region": "UK",
                "title": "Enterprise Data Analytics Warehouse",
                "buyer_name": "HM Land Registry",
                "deadline_at": "2027-02-10",
                "score": 85,
                "payload": {
                    "budget": {"amount": 450000, "currency": "GBP"},
                    "summary": "Scalable analytics warehouse for public records.",
                },
            },
        ]
        spec, chosen = select_roundup_set(pool, count=3, theme_index=0)
        self.assertEqual(len(chosen), 3)
        self.assertNotIn("uk-welsh", [c["slug"] for c in chosen])
        content = build_roundup_content(spec, chosen, visual_theme="light")
        self.assertIn("A I Awareness", content["voiceover_script"])
        self.assertIn("Open I T Tenders dot com", content["voiceover_script"])
        for cap in content["captions"].values():
            self.assertNotIn("Undisclosed", cap)


if __name__ == "__main__":
    unittest.main()
