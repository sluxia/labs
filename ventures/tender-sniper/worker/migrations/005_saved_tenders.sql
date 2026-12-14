-- 005_saved_tenders.sql
-- Persistent per-subscriber tender shortlist across devices.

CREATE TABLE IF NOT EXISTS saved_tenders (
  user_id TEXT NOT NULL,
  slug TEXT NOT NULL,
  note TEXT DEFAULT '',
  created_at TEXT NOT NULL,
  PRIMARY KEY (user_id, slug),
  FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_saved_tenders_user_created
  ON saved_tenders (user_id, created_at DESC);
