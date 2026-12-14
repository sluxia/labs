-- 004_tender_analysis.sql
-- Adds flexible JSON deep-analysis storage to live_tenders so AI-extracted
-- bid intelligence (documents, buyer reference, award weightings, Q&A cutoff,
-- red flags, dynamic key-value facts) renders without schema rebuilds.

ALTER TABLE live_tenders ADD COLUMN analysis_json TEXT;
ALTER TABLE live_tenders ADD COLUMN analyzed_at TEXT;
