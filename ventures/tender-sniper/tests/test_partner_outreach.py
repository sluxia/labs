from __future__ import annotations

from unittest.mock import patch

from sniper.partner_outreach import (
    UTM_EMAIL_1_URL,
    UTM_EMAIL_2_URL,
    audit_outreach_draft,
    build_deterministic_draft,
    can_send_live,
    run_outreach,
    sign_outreach_unsub_url,
)


SAMPLE_LEAD = {
    "id": "lead-123",
    "contact_name": "Christina West",
    "role": "Founder",
    "email": "hello@bidquest.co.uk",
    "business_name": "BidQuest",
    "website": "https://www.bidquest.co.uk/",
    "country": "UK",
    "category": "Bid Writing & Tender Management",
    "services_focus": "UK public-sector growth strategy, Procurement Act 2023 navigation and bid leadership",
}


def test_triple_zero_send_safety_gate():
    assert can_send_live(False, {"OUTREACH_LIVE_ENABLED": "true"}) is False
    assert can_send_live(True, {}) is False
    assert can_send_live(True, {"OUTREACH_LIVE_ENABLED": "false"}) is False
    assert can_send_live(True, {"OUTREACH_LIVE_ENABLED": "0"}) is False
    assert can_send_live(True, {"OUTREACH_LIVE_ENABLED": "true"}) is True


def test_deterministic_email_1_and_email_2_pass_strict_audit():
    d1 = build_deterministic_draft(SAMPLE_LEAD, step=1)
    assert audit_outreach_draft(d1, step=1) == []
    assert "10% recurring revenue share ($7.90 per month" in d1["text"]
    assert UTM_EMAIL_1_URL in d1["html"]
    assert "navigation" not in d1["text"].lower()

    lead_step2 = {**SAMPLE_LEAD, "first_subject": d1["subject"]}
    d2 = build_deterministic_draft(lead_step2, step=2)
    assert audit_outreach_draft(d2, step=2) == []
    assert d2["subject"] == f"Re: {d1['subject']}"
    assert UTM_EMAIL_2_URL in d2["html"]


def test_audit_rejects_banned_words_heavy_html_em_dashes_and_opsec():
    good = build_deterministic_draft(SAMPLE_LEAD, step=1)

    bad_word = {**good, "html": good["html"].replace("filter open", "leverage seamless")}
    errs = audit_outreach_draft(bad_word, step=1)
    assert any(e.startswith("banned_word:") for e in errs)

    bad_stall = {**good, "html": good["html"].replace("before bid writing begins", "so bids never stall")}
    assert any("stall" in e for e in audit_outreach_draft(bad_stall, step=1))

    bad_dash = {**good, "subject": "BidQuest — UK public IT tenders!"}
    assert "em_dash_or_exclamation_forbidden" in audit_outreach_draft(bad_dash, step=1)

    bad_table = {**good, "html": f"<table><tr><td>{good['html']}</td></tr></table>"}
    assert "heavy_html_forbidden" in audit_outreach_draft(bad_table, step=1)

    bad_opsec = {**good, "html": good["html"].replace("Open IT Tenders", "Open IT Tenders on Cloudflare D1")}
    assert "opsec_leak" in audit_outreach_draft(bad_opsec, step=1)


def test_unsub_hmac_url_matches_worker_format():
    url = sign_outreach_unsub_url("Hello@BidQuest.co.uk", "sec_123", "https://openittenders.com")
    assert url.startswith("https://openittenders.com/api/outreach/unsubscribe?e=hello%40bidquest.co.uk&sig=")
    assert len(url.split("sig=")[1]) == 64


def test_run_outreach_refuses_to_call_resend_when_live_env_disabled():
    fake_queue = {"ok": True, "email_2_due": [], "email_1_new": [SAMPLE_LEAD]}
    with (
        patch("sniper.partner_outreach._worker_api", return_value=fake_queue) as mock_worker,
        patch("sniper.partner_outreach.verify_lead_deliverable_and_excerpt", return_value=(True, "ok", "")),
        patch("sniper.partner_outreach.send_via_resend") as mock_resend,
    ):
        # Even with live_flag=True, OUTREACH_LIVE_ENABLED="false" forces DRY-RUN and 0 Resend calls
        res = run_outreach(
            live_flag=True,
            max_sends=4,
            env={"INTERNAL_DIGEST_SECRET": "sec_test", "OUTREACH_LIVE_ENABLED": "false"},
        )
        assert res["sent"] == 0
        assert "DRY-RUN" in res["mode"]
        assert len(res["dry_run_previews"]) == 1
        mock_resend.assert_not_called()
        # Only GET outreach-queue was called; zero mark-sent or suppress writes
        assert mock_worker.call_count == 1
