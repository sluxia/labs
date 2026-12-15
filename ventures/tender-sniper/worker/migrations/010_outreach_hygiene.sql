-- Migration 010: Partner Outreach Threading & Zero-Resend-Quota Bounce/Unsubscribe Blocklist
-- Deletes bounced/unsubscribed leads from partner_leads while permanently preventing re-scraping.

ALTER TABLE partner_leads ADD COLUMN first_subject TEXT;
ALTER TABLE partner_leads ADD COLUMN last_resend_id TEXT;

CREATE TABLE IF NOT EXISTS outreach_suppressions (
  email TEXT PRIMARY KEY,
  domain TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT 'unsubscribed',
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_outreach_suppressions_domain ON outreach_suppressions(domain);
