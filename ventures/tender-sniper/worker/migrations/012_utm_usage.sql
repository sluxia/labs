-- Migration 012: First-party zero-cookie UTM daily click rollups & subscriber acquisition attribution

CREATE TABLE IF NOT EXISTS utm_daily_stats (
  day_utc TEXT NOT NULL,
  utm_source TEXT NOT NULL,
  utm_medium TEXT NOT NULL DEFAULT '',
  utm_campaign TEXT NOT NULL DEFAULT '',
  utm_content TEXT NOT NULL DEFAULT '',
  target_group TEXT NOT NULL DEFAULT 'other',
  clicks INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (day_utc, utm_source, utm_medium, utm_campaign, utm_content, target_group)
);

CREATE INDEX IF NOT EXISTS idx_utm_daily_day ON utm_daily_stats(day_utc DESC);
CREATE INDEX IF NOT EXISTS idx_utm_daily_source ON utm_daily_stats(utm_source, day_utc DESC);

ALTER TABLE users ADD COLUMN utm_source TEXT;
ALTER TABLE users ADD COLUMN utm_medium TEXT;
ALTER TABLE users ADD COLUMN utm_campaign TEXT;
