-- Migration 002: Watermarks, Business Profiles, Crowdsourced Capability Catalog, Webhooks, Pro API Keys & Stripe Fields

ALTER TABLE users ADD COLUMN stripe_customer_id TEXT;
ALTER TABLE users ADD COLUMN stripe_subscription_id TEXT;
ALTER TABLE preferences ADD COLUMN last_email_sent_at TEXT;

CREATE TABLE IF NOT EXISTS business_profiles (
  user_id TEXT PRIMARY KEY,
  team_size TEXT NOT NULL DEFAULT '',
  annual_revenue_band TEXT NOT NULL DEFAULT '',
  entity_countries_json TEXT NOT NULL DEFAULT '[]',
  open_to_consortium INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS capability_catalog (
  id TEXT PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'certification',
  market_scope TEXT NOT NULL DEFAULT 'GLOBAL',
  match_patterns_json TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'verified',
  usage_count INTEGER NOT NULL DEFAULT 0,
  created_by_user_id TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_credentials (
  user_id TEXT NOT NULL,
  catalog_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, catalog_id),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  FOREIGN KEY (catalog_id) REFERENCES capability_catalog(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS subscriber_webhooks (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL UNIQUE,
  url TEXT NOT NULL,
  hmac_secret TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  last_webhook_sent_at TEXT,
  failure_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS api_keys (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  key_prefix TEXT NOT NULL,
  key_hash TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL DEFAULT 'Default MCP Key',
  revoked_at TEXT,
  last_used_at TEXT,
  created_at TEXT NOT NULL,
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_users_stripe_cust ON users(stripe_customer_id);
CREATE INDEX IF NOT EXISTS idx_catalog_status_scope ON capability_catalog(status, market_scope);
CREATE INDEX IF NOT EXISTS idx_user_creds_user ON user_credentials(user_id);
CREATE INDEX IF NOT EXISTS idx_api_keys_user ON api_keys(user_id);
