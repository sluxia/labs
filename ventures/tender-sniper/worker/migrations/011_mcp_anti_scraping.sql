-- Migration 011: Pro-Only Workspace Connector Anti-Scraping Quotas, Rate Buckets & Security Alerts

CREATE TABLE IF NOT EXISTS mcp_brief_access (
  user_id TEXT NOT NULL,
  slug TEXT NOT NULL,
  day_utc TEXT NOT NULL,
  month_utc TEXT NOT NULL,
  first_accessed_at TEXT NOT NULL,
  PRIMARY KEY (user_id, slug, day_utc)
);

CREATE INDEX IF NOT EXISTS idx_mcp_brief_month ON mcp_brief_access(user_id, month_utc);

CREATE TABLE IF NOT EXISTS mcp_rate_buckets (
  user_id TEXT NOT NULL,
  minute_bucket TEXT NOT NULL,
  req_count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, minute_bucket)
);

CREATE TABLE IF NOT EXISTS security_alerts (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  email TEXT NOT NULL DEFAULT '',
  event_type TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_security_alerts_created ON security_alerts(created_at DESC);

ALTER TABLE preferences ADD COLUMN pref_updates_today INTEGER NOT NULL DEFAULT 0;
ALTER TABLE preferences ADD COLUMN pref_updates_day TEXT;
