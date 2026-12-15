-- Migration 007: Approved Partner Registry, First-Touch Attribution & Commission Payout Ledger
-- Supports founder-approved monthly payouts (Wise or PayPal, 30-day refund hold, $50 min threshold).

ALTER TABLE users ADD COLUMN referred_by TEXT;

CREATE INDEX IF NOT EXISTS idx_users_referred_by ON users(referred_by);

CREATE TABLE IF NOT EXISTS partners (
  code TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  email TEXT NOT NULL,
  domain TEXT NOT NULL DEFAULT '',
  payout_method TEXT NOT NULL DEFAULT 'wise',
  payout_details TEXT NOT NULL DEFAULT '',
  commission_pct INTEGER NOT NULL DEFAULT 30,
  status TEXT NOT NULL DEFAULT 'active',
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS partner_commissions (
  id TEXT PRIMARY KEY,
  partner_code TEXT NOT NULL,
  user_id TEXT NOT NULL,
  stripe_invoice_id TEXT NOT NULL UNIQUE,
  stripe_charge_id TEXT,
  stripe_subscription_id TEXT,
  gross_cents INTEGER NOT NULL,
  commission_pct INTEGER NOT NULL DEFAULT 30,
  commission_cents INTEGER NOT NULL,
  currency TEXT NOT NULL DEFAULT 'USD',
  status TEXT NOT NULL DEFAULT 'pending_hold',
  paid_at TEXT NOT NULL,
  eligible_at TEXT NOT NULL,
  payout_batch_id TEXT,
  payout_reference TEXT,
  payout_sent_at TEXT,
  void_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_partner_commissions_lookup
  ON partner_commissions(partner_code, status, eligible_at);

CREATE INDEX IF NOT EXISTS idx_partner_commissions_charge
  ON partner_commissions(stripe_charge_id);
