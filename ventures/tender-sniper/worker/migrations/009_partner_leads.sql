-- Migration 009: Partner Gatekeeper Leads Pipeline & 2-Email Outreach Tracker
-- Supports visual lead tracking in /ops-desk/ -> Leads tab and automated 14-day stale pruning.

CREATE TABLE IF NOT EXISTS partner_leads (
  id TEXT PRIMARY KEY,
  contact_name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL UNIQUE,
  business_name TEXT NOT NULL DEFAULT '',
  website TEXT NOT NULL DEFAULT '',
  country TEXT NOT NULL DEFAULT '',
  category TEXT NOT NULL DEFAULT '',
  services_focus TEXT NOT NULL DEFAULT '',
  personalization_note TEXT NOT NULL DEFAULT '',
  source_url TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'new',
  emails_sent INTEGER NOT NULL DEFAULT 0,
  last_emailed_at TEXT,
  replied_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_partner_leads_status ON partner_leads(status, country);
CREATE INDEX IF NOT EXISTS idx_partner_leads_prune ON partner_leads(status, emails_sent, last_emailed_at);
