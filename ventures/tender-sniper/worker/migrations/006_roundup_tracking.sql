-- Track when a tender was last featured in a social roundup reel (14-day cooldown, zero repeats)
ALTER TABLE live_tenders ADD COLUMN roundup_featured_at TEXT;
CREATE INDEX IF NOT EXISTS idx_live_tenders_roundup_featured ON live_tenders(roundup_featured_at);
