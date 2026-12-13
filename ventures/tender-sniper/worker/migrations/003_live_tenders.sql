-- 003_live_tenders.sql
-- Stores the latest normalized active IT tenders in D1 for authenticated
-- subscriber matched feeds, tailored qualification briefs, and Pro MCP access.

CREATE TABLE IF NOT EXISTS live_tenders (
  slug TEXT PRIMARY KEY,
  uid TEXT NOT NULL,
  region TEXT NOT NULL,
  country_code TEXT NOT NULL,
  title TEXT NOT NULL,
  buyer_name TEXT NOT NULL,
  deadline_at TEXT,
  budget_eur REAL,
  score REAL DEFAULT 0,
  payload_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_live_tenders_region_score
  ON live_tenders (region, score DESC);

CREATE INDEX IF NOT EXISTS idx_live_tenders_score
  ON live_tenders (score DESC);
