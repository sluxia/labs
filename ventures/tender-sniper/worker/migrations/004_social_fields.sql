-- 004_social_fields.sql
-- Adds two social workflow tracking columns to live_tenders (no extra tables).

ALTER TABLE live_tenders ADD COLUMN social_status TEXT;
ALTER TABLE live_tenders ADD COLUMN social_updated_at TEXT;

CREATE INDEX IF NOT EXISTS idx_live_tenders_social_status
  ON live_tenders (social_status, updated_at DESC);
