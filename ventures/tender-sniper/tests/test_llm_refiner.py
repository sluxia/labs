"""Unit tests for the Stage-A deterministic IT precision gate, title cleaner, SQLite cache, and $0 LLM router."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sniper.connectors import TenderNotice
from sniper.llm_refiner import (
    call_llm_router,
    compute_raw_hash,
    deterministic_clean_summary,
    deterministic_clean_title,
    is_deterministic_non_it,
    refine_notices,
)
from sniper.normalize import normalize_notice


def _notice(
    *,
    ext_id: str = "N-1",
    title: str = "Cloud Data Analytics Platform",
    buyer: str = "NHS Digital",
    cpvs: list[str] | None = None,
    summary: str = "Design and build an Azure cloud analytics platform.",
    value: float | None = 250000.0,
) -> TenderNotice:
    return TenderNotice(
        source="UK_FTS",
        external_id=ext_id,
        title=title,
        buyer_name=buyer,
        country="GBR",
        published_date="2026-12-12",
        deadline_date="2027-01-25",
        estimated_value=value,
        currency="GBP" if value else None,
        cpv_codes=cpvs if cpvs is not None else ["72000000"],
        summary=summary,
        source_url=f"https://www.find-tender.service.gov.uk/Notice/{ext_id}",
        raw_language="eng",
    )


class TestDeterministicPrecisionAndTitleCleaning(unittest.TestCase):
    def test_vetoes_non_it_cpv_and_physical_noise_despite_portal_keywords_in_body(self) -> None:
        grass = _notice(
            ext_id="G-1",
            title="Cutting of grass verges & amenity areas",
            cpvs=["77314000"],
            summary="Submit tenders via our cloud digital platform.",
        )
        washroom = _notice(
            ext_id="W-1",
            title="KMCFM-040 (C) Provision of Washroom Services",
            cpvs=["34928480"],
            summary="Available on our Digital Platform.",
        )
        fishing = _notice(
            ext_id="F-1",
            title="Removal and disposal of 3 fishing vessels",
            cpvs=["81101506"],
            summary="Marine engineering disposal.",
        )
        duffle = _notice(
            ext_id="D-1",
            title="DDC Under Armour Duffle Bags",
            cpvs=[],
            summary="Submit via portal.",
        )
        for bad in (grass, washroom, fishing, duffle):
            vetoed, reason = is_deterministic_non_it(bad)
            self.assertTrue(vetoed, f"Expected veto for {bad.title}, got {reason}")

    def test_keeps_legitimate_it_tenders_even_with_mixed_cpv(self) -> None:
        crm = _notice(title="Customer Relationship Management Platform (CRM)", cpvs=["48445000"])
        health_it = _notice(title="AI Assisted Clinical Coding Software Solution", cpvs=["85100000"])
        for good in (crm, health_it):
            vetoed, _ = is_deterministic_non_it(good)
            self.assertFalse(vetoed, f"Should keep legitimate IT tender: {good.title}")

    def test_strips_ted_prefix_all_caps_and_summary_update_preamble(self) -> None:
        raw_ted = "Ireland – Software implementation services – CORU Registrant Management System"
        self.assertEqual(deterministic_clean_title(raw_ted), "CORU Registrant Management System")
        self.assertEqual(
            deterministic_clean_title("PROVISION OF CLOUD ERP SOFTWARE"),
            "Provision Of Cloud ERP Software",
        )
        dirty_sum = "NOTE: This notice was updated on 04 December 2026 for the following reason: deadline extended: Cloud CMS required."
        self.assertEqual(deterministic_clean_summary(dirty_sum, "Fallback"), "Cloud CMS required.")


class TestLLMRefinerCacheAndFailover(unittest.TestCase):
    def test_llm_batch_classification_caches_in_sqlite_and_locks_hard_facts(self) -> None:
        good = _notice(ext_id="IT-1", title="Ireland – IT services – National Cloud Portal", value=400000.0)
        sneaky_non_it = _notice(
            ext_id="NON-1",
            title="Campus Catering Concession",
            cpvs=["72000000"],  # Misclassified CPV by buyer, caught by LLM!
            summary="Operate staff canteen and coffee bar.",
        )

        calls = 0

        def fake_llm(batch: list[dict]) -> tuple[dict[str, dict], str]:
            nonlocal calls
            calls += 1
            out = {}
            for item in batch:
                if "Catering" in item["title"]:
                    out[item["id"]] = {
                        "id": item["id"],
                        "is_genuine_it": False,
                        "clean_title": item["title"],
                        "clean_summary": item["summary"],
                        "categories": [],
                        "reason": "Catering service, not IT",
                    }
                else:
                    out[item["id"]] = {
                        "id": item["id"],
                        "is_genuine_it": True,
                        "clean_title": "National Cloud Portal Redevelopment",
                        "clean_summary": "Design, host, and support a cloud citizen portal.",
                        "categories": ["cloud-infra", "software-dev", "INVALID_CAT"],
                    }
            return out, "github_models:openai/gpt-4o-mini"

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "tenders.sqlite3"
            # Run 1: calls fake_llm once
            kept1, stats1 = refine_notices([good, sneaky_non_it], db_path=db, llm_caller=fake_llm)
            self.assertEqual(calls, 1)
            self.assertEqual(len(kept1), 1)
            self.assertEqual(stats1.vetoed_llm, 1)
            self.assertEqual(stats1.llm_classified, 2)
            self.assertEqual(kept1[0].title, "National Cloud Portal Redevelopment")
            self.assertEqual(kept1[0].categories_override, ["cloud-infra", "software-dev"])
            # Hard facts untouched!
            self.assertEqual(kept1[0].estimated_value, 400000.0)
            self.assertEqual(kept1[0].source_url, good.source_url)
            self.assertEqual(kept1[0].deadline_date, good.deadline_date)

            rec = normalize_notice(kept1[0], fit_score=80, score_reasons=["English notice"])
            self.assertEqual(rec["taxonomy"]["categories"], ["cloud-infra", "software-dev"])

            # Run 2 with identical inputs: 100% SQLite cache hit, 0 new LLM calls!
            kept2, stats2 = refine_notices([good, sneaky_non_it], db_path=db, llm_caller=fake_llm)
            self.assertEqual(calls, 1)
            self.assertEqual(stats2.cache_hits, 2)
            self.assertEqual(stats2.llm_classified, 0)
            self.assertEqual(len(kept2), 1)

    def test_provider_router_fails_over_when_first_provider_errors_or_returns_non_json(self) -> None:
        def broken_gh(_prompt: str, _timeout: int):
            return None, ""

        def working_cf(_prompt: str, _timeout: int):
            return {"items": [{"id": "abc", "is_genuine_it": True, "clean_title": "Clean", "clean_summary": "Sum", "categories": ["ai-ml"]}]}, "cloudflare_ai:llama"

        verdicts, provider = call_llm_router([{"id": "abc", "title": "Raw"}], providers=(broken_gh, working_cf))
        self.assertEqual(provider, "cloudflare_ai:llama")
        self.assertIn("abc", verdicts)

    def test_deliverable_vs_buyer_and_expanded_categories(self) -> None:
        it_for_waste = TenderNotice(
            source="UK_FTS",
            external_id="deliv-1",
            title="Fleet Software and Telemetry Platform for Waste Services",
            buyer_name="County Waste Authority",
            country="GBR",
            published_date="2026-12-10",
            deadline_date="2027-01-20",
            estimated_value=180000.0,
            currency="GBP",
            cpv_codes=["90500000"],
            summary="Cloud fleet software and route telemetry platform for municipal waste vehicles.",
            source_url="https://www.find-tender.service.gov.uk/Notice/deliv-1",
            raw_language="eng",
        )
        cleaning_for_it = TenderNotice(
            source="UK_FTS",
            external_id="deliv-2",
            title="Janitorial Services for Ministry of Digital Office",
            buyer_name="Ministry of Digital and IT",
            country="GBR",
            published_date="2026-12-10",
            deadline_date="2027-01-20",
            estimated_value=90000.0,
            currency="GBP",
            cpv_codes=["90910000"],
            summary="Daily office cleaning. Submit bids via our cloud portal.",
            source_url="https://www.find-tender.service.gov.uk/Notice/deliv-2",
            raw_language="eng",
        )
        tablets_for_clinic = TenderNotice(
            source="AU_AUSTENDER",
            external_id="deliv-3",
            title="Tablets and Wi-Fi Upgrade for Regional Medical Clinic",
            buyer_name="State Health Service",
            country="AUS",
            published_date="2026-12-10",
            deadline_date="2027-01-20",
            estimated_value=120000.0,
            currency="AUD",
            cpv_codes=["30213200"],
            summary="Supply of rugged tablets and enterprise Wi-Fi access points.",
            source_url="https://www.tenders.gov.au/Atm/Show/deliv-3",
            raw_language="eng",
        )
        with tempfile.TemporaryDirectory() as tmp:
            kept, _stats = refine_notices(
                [it_for_waste, cleaning_for_it, tablets_for_clinic],
                db_path=Path(tmp) / "ref.sqlite3",
                llm_caller=lambda _batch: ({}, "deterministic_only"),
            )
        self.assertEqual([n.external_id for n in kept], ["deliv-1", "deliv-3"])
        rec1 = normalize_notice(kept[0], fit_score=80, score_reasons=["English notice"])
        rec3 = normalize_notice(kept[1], fit_score=80, score_reasons=["English notice"])
        self.assertIn("gis-iot", rec1["taxonomy"]["categories"])
        self.assertIn("hardware-infra", rec3["taxonomy"]["categories"])
        self.assertIn("networking-telecom", rec3["taxonomy"]["categories"])


if __name__ == "__main__":
    unittest.main()
