-- Migration 008: Optional TOTP 2FA for Founder Operations Desk (/ops-desk/)
-- Zero impact on existing users; totp_enabled defaults to 0 until toggled ON inside /ops-desk/.

ALTER TABLE users ADD COLUMN totp_secret TEXT;
ALTER TABLE users ADD COLUMN totp_enabled INTEGER NOT NULL DEFAULT 0;

ALTER TABLE sessions ADD COLUMN admin_2fa_verified_at TEXT;
