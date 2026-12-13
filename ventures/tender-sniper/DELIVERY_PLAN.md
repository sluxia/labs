# Delivery & Subscriber Persistence Plan (Next Phase After Multi-Portal Ingestion)

## Problem Statement
Currently, the top **"Set my criteria"** bar stores filter preferences only in browser `localStorage`, while the 3-step trial signup form appends rows to `Leads_Signups` in Google Sheets. To deliver personalized daily matched tender digests reliably at scale—and let subscribers update their criteria anytime—we need a thin, `$0`-to-start subscriber database, lightweight authentication, and automated daily email delivery.

## Recommended `$0` Architecture (Cloudflare + Resend + Stripe)

1. **Thin Relational Database — Cloudflare D1 (Serverless SQLite, `$0` Free Tier)**
   - *(Note: Use **Cloudflare D1** for relational user/preference/billing rows—5M reads & 100K writes/day free—and optionally **Cloudflare R2** only if storing large archive blobs/brief snapshots.)*
   - **4 minimal tables:**
     - `users`: `id`, `email` (unique), `password_hash` (PBKDF2/Argon2 or Google OAuth `google_sub`), `company_name`, `auth_provider`, `plan_status` (`trial` | `pro` | `cancelled`), `trial_ends_at`, `created_at`, `updated_at`
     - `preferences`: `user_id` (PK/FK), `target_markets_json`, `categories_json`, `min_value_eur`, `min_lead_days`, `must_have_keywords`, `exclude_keywords`, `digest_frequency` (`daily` | `weekly`), `updated_at`
     - `delivery_log`: `id`, `user_id`, `sent_at`, `tender_uids_json`, `resend_message_id`, `status` (prevents sending the same tender twice to the same subscriber)
     - `payment_events`: `id`, `user_id`, `stripe_customer_id`, `stripe_subscription_id`, `event_type`, `amount_cents`, `currency`, `created_at` (ready for Stripe Checkout + Customer Portal webhook integration)

2. **Thin Authentication (Cloudflare Worker API on `api.<domain>` or `/api/*`)**
   - **Google OAuth** + **Email & Password** (salted hash + signed HTTP-only session cookie).
   - **Zero-friction onboarding:** When a visitor completes the 3-step Match Preferences form, we create their trial account + save `preferences` directly in D1 (migrating any `localStorage` criteria automatically) and email a magic-sign-in / password-setup link.
   - **Preference sync:** Signed-in users editing **"Set my criteria"** on the site sync directly to D1 (`PATCH /api/preferences`), keeping browser and email alerts 100% aligned.

3. **Daily Matched Email Delivery — Resend (`$0` Free Tier: 3,000 emails/mo)**
   - Triggered automatically right after the `06:00 UTC` ingestion + deduplication run (or via Cloudflare Cron Trigger):
     1. Read active `trial` / `pro` users + their `preferences` from D1.
     2. Match against today's fresh deduplicated `UnifiedTenderV1` records (excluding any `uid` already in `delivery_log` for that user).
     3. Render clean plain-English structured qualification briefs per user (strict OpSec: zero internal stack/source disclosure, no prescriptive Go/No-Go).
     4. Send via Resend API and record `resend_message_id` in `delivery_log`.

4. **Billing Hook (Phase 1.5 — Stripe Checkout + Customer Portal)**
   - Single **Pro Plan ($79/month)** after the 3-day free trial.
   - Stripe webhook updates `users.plan_status` and appends to `payment_events` in D1.

## Governance & Cost Check
- **Cloudflare D1 + Workers + Pages:** `$0/mo` (Free tier)
- **Resend:** `$0/mo` up to 3,000 emails/mo (requires custom domain DNS verification—gated behind Founder `PAYMENT` approval when domain is purchased)
- **Stripe:** `$0/mo` fixed cost (transaction fee only on paid conversions)

## Execution Sequence (Starts Immediately After Current Launch PR Merges)
1. Provision Cloudflare D1 database (`open-it-tenders-db`) on the Cloudflare account (`c2554c5cffe9cb7d1a979cc33bf9f391`) and apply the 4-table SQL schema.
2. Build the thin Cloudflare Worker API (`/api/auth/*`, `/api/preferences`, `/api/trial-signup`) with Google OAuth + email/password + signed session cookies.
3. Connect the 3-step signup form + `CriteriaBar` to sync with D1 when signed in.
4. Build the daily matched-digest Resend mailer + `delivery_log` deduplication.
5. Wire Stripe Checkout + Customer Portal webhook into `payment_events`.
6. Expose an authenticated subscriber MCP server backed by D1 + normalized tender briefs so paying agencies can consume matched tenders directly in their agent workflows.
