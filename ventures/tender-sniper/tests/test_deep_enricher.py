"""Unit tests for the Deep Tender Enrichment Engine."""

from __future__ import annotations

import json
import unittest

from sniper.deep_enricher import (
    AllProvidersExhaustedError,
    _parse_uk_fts_ocds,
    analyze_tender,
    build_provider_slots,
)


SAMPLE_UK_FTS_OCDS = {
    "releases": [
        {
            "buyer": {"id": "ORG-1", "name": "Cardiff and Vale College"},
            "parties": [
                {
                    "id": "ORG-1",
                    "roles": ["buyer"],
                    "contactPoint": {
                        "name": "Andy Smart",
                        "email": "tenders@cavc.ac.uk",
                        "url": "https://www.cavc.ac.uk/",
                    },
                }
            ],
            "tender": {
                "id": "CAVC26111",
                "title": "Industrial Composite and Metal Additive Manufacturing System",
                "description": "Supply, install and commission one complete industrial additive manufacturing system.",
                "mainProcurementCategory": "goods",
                "submissionMethodDetails": "All submissions via sell2wales - https://www.sell2wales.gov.wales/",
                "enquiryPeriod": {"endDate": "2027-01-11T12:00:00Z"},
                "tenderPeriod": {"endDate": "2027-01-18T12:00:00Z"},
                "awardPeriod": {"startDate": "2027-02-15T00:00:00Z"},
                "documents": [
                    {
                        "title": "Annex A Specification",
                        "url": "https://www.sell2wales.gov.wales/Assets/NoticeBuilder_FileDownload.aspx?id=388310",
                    },
                    {
                        "title": "Annex B Pricing",
                        "url": "https://www.sell2wales.gov.wales/Assets/NoticeBuilder_FileDownload.aspx?id=388311",
                    },
                ],
                "lots": [
                    {
                        "awardCriteria": {
                            "criteria": [
                                {"name": "Technical", "type": "quality", "numbers": [{"number": 50}]},
                                {"name": "Cost", "type": "cost", "numbers": [{"number": 40}]},
                                {"name": "Social Value", "type": "quality", "numbers": [{"number": 10}]},
                            ]
                        }
                    }
                ],
            },
        }
    ]
}


class TestDeepEnricher(unittest.TestCase):
    def test_parse_uk_fts_ocds_extracts_docs_ref_contact_and_weights(self) -> None:
        parsed = _parse_uk_fts_ocds(SAMPLE_UK_FTS_OCDS)
        self.assertEqual(parsed["buyer_reference"], "CAVC26111")
        self.assertEqual(parsed["contact_name"], "Andy Smart")
        self.assertEqual(parsed["contact_email"], "tenders@cavc.ac.uk")
        self.assertEqual(parsed["submission_portal_url"], "https://www.sell2wales.gov.wales/")
        self.assertEqual(len(parsed["documents"]), 2)
        self.assertEqual(parsed["documents"][0]["title"], "Annex A Specification")
        self.assertEqual(len(parsed["award_criteria"]), 3)
        self.assertEqual(parsed["award_criteria"][0]["weight_pct"], 50)
        self.assertEqual(parsed["key_dates"]["enquiry_deadline"], "2027-01-11T12:00:00Z")

    def test_refuses_to_run_without_env_model_names(self) -> None:
        tender = {"uid": "t1", "title": "CRM Platform", "portal_url": "https://example.com"}
        with self.assertRaises(RuntimeError) as ctx:
            analyze_tender(tender, env={"GEMINI_API_KEY": "key-only-no-model"})
        self.assertIn("GEMINI_MODEL", str(ctx.exception))

    def test_gemini_primary_falls_back_to_groq_on_error(self) -> None:
        tender = {"uid": "t2", "title": "Cloud Migration", "portal_url": "https://example.com"}
        called = []

        def fake_harvest(_t):
            return _parse_uk_fts_ocds(SAMPLE_UK_FTS_OCDS)

        def fail_gemini(_prompt, _key, model):
            called.append(("gemini", model))
            raise RuntimeError("429 Too Many Requests")

        def ok_groq(_prompt, _key, model):
            called.append(("groq", model))
            return {
                "is_true_it_deliverable": True,
                "executive_summary": "Cloud migration for university ERP.",
                "deliverables": ["Migrate workloads to Azure"],
                "how_to_bid": {"portal_name": "Sell2Wales"},
                "extracted_facts": [{"group": "Commercial", "label": "VAT", "value": "GBP 200k ex-VAT"}],
            }

        res = analyze_tender(
            tender,
            env={
                "GEMINI_API_KEY": "g-key",
                "GEMINI_MODEL": "env-gemini-model",
                "GROQ_API_KEY": "q-key",
                "GROQ_MODEL": "env-groq-model",
            },
            harvest_fn=fake_harvest,
            gemini_fn=fail_gemini,
            groq_fn=ok_groq,
        )
        self.assertEqual(called, [("gemini", "env-gemini-model"), ("groq", "env-groq-model")])
        self.assertEqual(res["_meta"]["provider"], "groq")
        self.assertEqual(res["_meta"]["model"], "env-groq-model")
        # Safety net merges deterministic OCDS docs & buyer reference even if LLM omitted them
        self.assertEqual(res["how_to_bid"]["buyer_reference"], "CAVC26111")
        self.assertEqual(len(res["documents"]), 2)
        self.assertEqual(res["extracted_facts"][0]["label"], "VAT")

    def test_csv_key_and_model_rotation_with_429_circuit_breaker(self) -> None:
        env = {
            "GEMINI_API_KEY": "g-key-1, g-key-2",
            "GEMINI_MODEL": "gem-a, gem-b",
            "GROQ_API_KEY": "q-key-1",
            "GROQ_MODEL": "groq-a, groq-b",
        }
        slots = build_provider_slots(env)
        self.assertEqual(
            slots,
            [
                ("gemini", "g-key-1", "gem-a"),
                ("gemini", "g-key-2", "gem-a"),
                ("gemini", "g-key-1", "gem-b"),
                ("gemini", "g-key-2", "gem-b"),
                ("groq", "q-key-1", "groq-a"),
                ("groq", "q-key-1", "groq-b"),
            ],
        )

        called = []
        exhausted = set()

        def fake_harvest(_t):
            return {"harvest_mode": "snippet_fallback", "raw_text": "Cloud CRM notice"}

        def fake_gemini(_prompt, key, model):
            called.append(("gemini", key, model))
            if (key, model) == ("g-key-1", "gem-a"):
                raise RuntimeError("HTTP Error 429: Too Many Requests")
            return {"is_true_it_deliverable": True, "executive_summary": f"ok:{key}:{model}"}

        def fake_groq(_prompt, key, model):
            called.append(("groq", key, model))
            return {"is_true_it_deliverable": True, "executive_summary": f"ok:{key}:{model}"}

        # Tender 1: g-key-1/gem-a hits 429 and cools off -> rotates to g-key-2/gem-a
        r1 = analyze_tender(
            {"uid": "t1", "title": "Notice 1"},
            env=env,
            exhausted_slots=exhausted,
            harvest_fn=fake_harvest,
            gemini_fn=fake_gemini,
            groq_fn=fake_groq,
        )
        self.assertEqual(r1["executive_summary"], "ok:g-key-2:gem-a")
        self.assertIn(("gemini", "g-key-1", "gem-a"), exhausted)

        # Tender 2: skips cooled-off g-key-1/gem-a immediately and goes straight to g-key-2/gem-a
        called.clear()
        r2 = analyze_tender(
            {"uid": "t2", "title": "Notice 2"},
            env=env,
            exhausted_slots=exhausted,
            harvest_fn=fake_harvest,
            gemini_fn=fake_gemini,
            groq_fn=fake_groq,
        )
        self.assertEqual(called, [("gemini", "g-key-2", "gem-a")])
        self.assertEqual(r2["executive_summary"], "ok:g-key-2:gem-a")

    def test_all_slots_exhausted_raises_early_stop_error(self) -> None:
        env = {
            "GEMINI_API_KEY": "g1",
            "GEMINI_MODEL": "gem-1",
            "GROQ_API_KEY": "q1",
            "GROQ_MODEL": "groq-1",
        }
        exhausted = set()
        harvest_calls = 0

        def fake_harvest(_t):
            nonlocal harvest_calls
            harvest_calls += 1
            return {"harvest_mode": "snippet_fallback", "raw_text": "Notice"}

        def fail_429(_prompt, _key, _model):
            raise RuntimeError("HTTP Error 429: Too Many Requests")

        with self.assertRaises(AllProvidersExhaustedError):
            analyze_tender(
                {"uid": "t1", "title": "Notice 1"},
                env=env,
                exhausted_slots=exhausted,
                harvest_fn=fake_harvest,
                gemini_fn=fail_429,
                groq_fn=fail_429,
            )
        self.assertEqual(len(exhausted), 2)
        self.assertEqual(harvest_calls, 1)

        # Second tender must fail fast BEFORE even calling harvest_fn
        with self.assertRaises(AllProvidersExhaustedError):
            analyze_tender(
                {"uid": "t2", "title": "Notice 2"},
                env=env,
                exhausted_slots=exhausted,
                harvest_fn=fake_harvest,
                gemini_fn=fail_429,
                groq_fn=fail_429,
            )
        self.assertEqual(harvest_calls, 1)


if __name__ == "__main__":
    unittest.main()
