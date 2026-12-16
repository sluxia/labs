# Open IT Tenders: Operations and Architecture Manual

> **Living Reference:** How each subsystem on `https://openittenders.com` runs, how to operate or audit it, and why each architectural decision exists. Update this manual whenever an operational workflow, database migration, billing rule, or schedule is updated.

---

## 1. Platform Overview and Governance

- **Product:** Open IT Tenders (`https://openittenders.com`) provides curated public-sector IT, software, cloud, cybersecurity, data, and AI tender intelligence for agencies across five English-speaking procurement markets.
- **Autonomy and Founder Gates:** Automated pipelines handle portal ingestion, deduplication, enrichment, quality verification, SEO publishing, partner lead verification, and social video production. The founder holds two hard approval gates:
  1. **`PAYMENT`:** Autonomous spend cap is `$0.00`. Outbound spend (domains, paid infrastructure, ad budgets, contractor payouts, and monthly partner commission batches) requires explicit founder sign-off and a 14-day kill rule.
  2. **`RECRUITMENT`:** Hiring human contractors or introducing new specialized agent roles requires founder approval.
- **Public/Backend OpSec Separation:** Public pages, static bundles (`dist/`), RSS feeds, and outbound copy never mention tech stack names, hosting providers, repository paths, internal schemas, connector keys, environment variable names, or scoring mechanics. Public copy describes customer outcomes only (curated tenders, structured bid briefs, qualification checklists, preference-matched alerts, and private workspace access).
- **Preference-Driven Briefs:** The product surfaces objective scope, budget, deadline, buyer context, and qualification requirements against each agency's saved preferences so buyers make their own bid decisions.
- **Zero Hardcoded LLM Models:** Source code never hardcodes LLM model identifiers or fallback model strings. Every LLM call reads model IDs strictly from environment variables (`GEMINI_MODEL`, `GROQ_MODEL`).
- **Phase 1 Market Scope Lock:**
  - **Active Phase 1 Markets:** United Kingdom (Find a Tender, Contracts Finder, and devolved portals), Ireland (eTenders and TED IE), Australia (AusTender and state portals), Canada (CanadaBuys and provincial portals), and English-language European Union notices (`language == "en"`).
  - **Paused Until Phase 2:** US federal (`SAM.gov`) and non-English cross-border EU translation stay out of scope until Phase 1 clears **`30 agency signups / 2 paid trials`** and receives founder sign-off.

---

## 2. System Topology and Multiplexed Cron Schedule

### Core Infrastructure Components

| Component | Identifier / Path | Role |
|---|---|---|
| **Static Web Frontend** | Cloudflare Pages (`open-it-tenders`) · `ventures/tender-sniper/web/` | Astro static site serving `https://openittenders.com/*` (`432+` static pages including `/mcp/`, `/tools/readiness-check/`, `/partners/`, `/workspace/`, and `/ops-desk/`, zero client-side bundle bloat, edge security headers via `public/_headers`). |
| **Same-Origin API & Cron Worker** | Cloudflare Worker (`open-it-tenders-api`) · `ventures/tender-sniper/worker/` | Serves `https://openittenders.com/api/*` and `www.openittenders.com/api/*`, binds to D1 (`env.DB`), handles auth, Stripe & Resend webhooks, Workspace & named-token APIs, `POST /api/mcp`, `POST /api/track/utm`, `/ops-desk/` admin endpoints, and the `*/15 * * * *` Cron multiplexer. |
| **Primary Operational Database** | Cloudflare D1 (`open-it-tenders-db`, ID `aa332334-25d4-4764-9361-0c657abd4430`, `WEUR`) | Stores **22** operational tables across subscribers, preferences, sessions, live tenders, deep enrichments, social tracking, partner attribution, commission payouts, verified partner leads, bounce/unsubscribe suppressions, MCP anti-scraping ceilings, and first-party UTM click rollups. |
| **Batch Compute Runners** | GitHub Actions (`.github/workflows/*.yml`) | Runs Python ingestion, deep enrichment, weekly digest generation, partner directory scraping, and FFmpeg/Playwright 9:16 video rendering triggered via GitHub `workflow_dispatch` from the Cloudflare Worker Cron. |

### Single-Slot Cron Multiplexer (`*/15 * * * *` in `worker/src/index.js`)

GitHub Actions native `schedule:` triggers drop runs during `:00` and `:30` runner contention, while Cloudflare accounts limit total Worker cron slots. A single `*/15 * * * *` Cloudflare Worker Cron (`scheduled()`) drives all seven recurring operational jobs reliably:

| Job | UTC Schedule | Execution Target | What It Does |
|---|---|---|---|
| **1. Stale Partner Lead Pruner** | Daily at `05:30 UTC` | Native D1 SQL inside Worker (0 runner minutes) | Deletes `partner_leads` rows where `status = 'email_2_sent'`, `emails_sent >= 2`, and `last_emailed_at <= now - 14 days`. |
| **2. Daily Portal Ingestion & Digests** | Daily at `06:00 UTC` | Dispatches `tender-sniper-daily.yml` | Crawls 26 procurement portals across 5 markets, deduplicates and refines notices, runs initial deep enrichment, syncs D1 `live_tenders`, sends Maria's daily email digests and subscriber webhooks, builds and deploys Cloudflare Pages, and pings IndexNow. |
| **3. Gradual Deep Enrichment Backfill** | Every 30 min (`:00` and `:30` UTC) | Dispatches `tender-sniper-enrich-backfill.yml` (`batch_size=25`) | Checks D1 `COUNT(*)` where `analysis_json IS NULL OR analysis_json = ''` first; dispatches a 25-tender enrichment batch only when `remaining > 0`, and skips dispatch automatically when `remaining == 0`. |
| **4. Single-Tender Social Reel** | Every 2 hours (even hours at `:15` UTC) | Dispatches `social-media-agent.yml` | Picks an unposted deeply enriched tender (7 to 60 days remaining, 70% priced / 30% unpriced weighting), renders a 9:16 narrated MP4 reel + platform-native captions, runs `@mgr-reviewer` QA, and posts approved assets to `#social-ready`. |
| **5. Top 3 / Top 5 Roundup Reel** | Every 4 hours (`00, 04, 08, 12, 16, 20` at `:45` UTC) | Dispatches `social-roundup-agent.yml` (`theme=auto`, `count=3` or `5`) | Rotates across 36 roundup themes with a 14-day per-tender cooldown (`roundup_featured_at`), alternates Top 3 and Top 5 countdown reels, passes `@mgr-reviewer` QA, and posts to `#social-ready`. |
| **6. Weekly Digest & Dev.to Syndication** | Mondays at `07:45 UTC` | Dispatches `social-weekly-newsletter.yml` (`count=10`) | Publishes `/digest/YYYY-MM-DD/` on `openittenders.com`, syndicates canonical article via the official Dev.to API (`DEVTO_API_KEY`), posts LinkedIn newsletter copy to Slack, and redeploys Cloudflare Pages. |
| **7. Partner Gatekeeper Lead Finder** | Tuesdays & Fridays at `09:15 UTC` | Dispatches `partner-lead-finder.yml` (`market=all`, `batch_links=25`) | Runs the 3-gate round-robin directory scraper (`sniper/partner_lead_finder.py`), syncs net-new MX-verified and AI-audited SME gatekeeper leads into D1 `partner_leads`, and commits updated cursor offsets to `lead_source_state.json`. |

---

## 3. Multi-Portal Ingestion, Refinement, and Build-Time Live D1 Sync

### Per-Domain Portal Isolation and Deduplication
- **Connector Layout:** Every procurement source lives in its own domain-scoped module under `ventures/tender-sniper/sniper/portals/<market>/<domain>.py` (`uk/`, `ie/`, `au/`, `ca/`, `eu/`), with shared platform parsers in `sniper/platforms/` only when portal software is identical. Disabling a broken portal requires editing one line or one file without disturbing the rest of the market.
- **HTTP Resilience (`sniper/http_client.py`):** All external portal requests send full browser headers (`User-Agent`, `Accept`, `Accept-Language`, `Cache-Control`, `Sec-Fetch-*`), handle gzip decompression, back off politely on `HTTP 429` and `503`, and route through optional rotating proxies when `TENDER_SNIPER_PROXIES` is set.
- **Cross-Portal Deduplication & Health (`sniper/dedup.py`, `sniper/health.py`):** Notices pass through 3-tier deterministic deduplication (exact UID/external reference, canonical portal URL, and normalized buyer + title + deadline signature) while `health.py` records per-portal yields and degraded endpoints.
- **Precision Refiner (`sniper/llm_refiner.py`):** Applies deterministic non-IT word-boundary exclusions, strips `Country-City:` TED prefixes and ALL-CAPS formatting, caches decisions by SHA-256 `content_hash`, and removes non-IT false positives before D1 sync.

### Permanent Build-Time Live D1 Snapshot Sync (`prebuild`)
- **Why It Exists:** Cloudflare Pages connects to the `sluxia/labs` GitHub repository and triggers automatic builds whenever commits land on `main` (such as Worker updates, documentation commits, or cursor updates). Without a build-time sync, any commit outside the `06:00 UTC` daily run would build against whatever static `output/data/v1/active.json` snapshot was last committed to git.
- **How It Works (`GET /api/public/active-snapshot` + `web/scripts/sync-live-snapshot.mjs`):**
  1. `ventures/tender-sniper/web/package.json` defines `"prebuild": "node scripts/sync-live-snapshot.mjs"`, which executes automatically before every `npm run build` (locally, in GitHub Actions, and inside Cloudflare Pages auto-builds).
  2. **6-Hour Freshness Guard:** If local `output/data/v1/manifest.json` was generated `< 6 hours` ago (for example, immediately after `cli.py run` inside `tender-sniper-daily.yml`) and `active.json` already contains numeric `days_remaining` values, `prebuild` keeps the local snapshot without making a redundant HTTP request (unless `FORCE_LIVE_SYNC=1` is set).
  3. **Public-Safe Snapshot Endpoint (`GET /api/public/active-snapshot`):** Reads `live_tenders` from D1, strips all subscriber-only `analysis_json` intelligence, dynamically computes UTC `days_remaining` from `deadline_at`, excludes expired rows (`days_remaining < 0`) and foreign-titled EU rows, computes/preserves `fit_score` and `verdict`, sorts by `fit_score DESC`, and writes fresh `active.json` and `manifest.json` before Astro compiles static HTML.
  4. **Override Flags:** Set `FORCE_LIVE_SYNC=1` to force a fresh D1 pull regardless of local file age, or `SKIP_LIVE_SYNC=1` for offline unit builds.

---

## 4. Deep Tender Enrichment and CSV Multi-Credential/Model Rotation

- **Modules:** `sniper/deep_enricher.py` and `sniper/backfill_enrich.py` (invoked during `06:00 UTC` daily ingestion and every 30 minutes via `tender-sniper-enrich-backfill.yml`).
- **Context Harvesting:** Fetches un-enriched rows via `GET /api/internal/unenriched-tenders`, downloads full official notice HTML or UK Find a Tender OCDS JSON, and deterministically extracts direct tender pack links, buyer reference IDs, procurement contact emails, Q&A cutoff timestamps, and award weighting splits.
- **Comma-Separated Credential and Model Pool (`build_provider_slots`):**
  - Reads `GEMINI_API_KEY` and `GEMINI_MODEL` (comma-separated lists) plus `GROQ_API_KEY` and `GROQ_MODEL` (comma-separated lists).
  - Both Google AI Studio (per Google Cloud project and per model) and Groq (per organization and per model) enforce Free Plan rate limits independently per model.
  - Iterates **models in the outer loop and keys in the inner loop** per provider (Gemini pool first, Groq pool second), exhausting the highest-accuracy model across all available project keys before stepping down to higher-quota fallback models.
- **Per-Slot Circuit Breaker and Early Batch Stop:**
  - Any `(provider, api_key, model)` slot returning `HTTP 400`, `401`, `403`, `404`, or `429` is flagged cooled off for the remainder of the run and bypassed on subsequent tenders.
  - If every configured slot cools off during a batch, `AllProvidersExhaustedError` halts the loop immediately without wasting retries and still upserts every tender enriched earlier in the batch to D1.
- **Non-IT Veto & Non-Destructive Upsert:**
  - Notices classified `is_true_it_deliverable: false` are sent in `veto_slugs` to `POST /api/internal/sync-tenders` and deleted from `live_tenders`.
  - `POST /api/internal/sync-tenders` uses `COALESCE(excluded.analysis_json, live_tenders.analysis_json)` and `COALESCE(excluded.analyzed_at, live_tenders.analyzed_at)` and leaves `social_status` / `roundup_featured_at` untouched, so daily `06:00 UTC` portal refreshes never overwrite existing enrichments or social history.

---

## 5. Cloudflare D1 Database Schema Map (22 Tables)

All schema definitions live in `ventures/tender-sniper/worker/schema.sql` and `ventures/tender-sniper/worker/migrations/002_*.sql` through `012_*.sql`:

| Domain | Table | Source Migration | Identifier & Purpose |
|---|---|---|---|
| **Auth & Core Users** | `users` | `schema.sql` + `002`, `007`, `008`, `012` | `id` (UUID). Stores `email`, `password_hash` (PBKDF2-SHA256), `company_name`, `plan_status` (`trial`, `trialing`, `pro`, `cancelled`), `stripe_customer_id`, `stripe_subscription_id`, `referred_by` (locked first-touch partner code), first-touch acquisition `utm_source`/`utm_medium`/`utm_campaign`, `unsubscribe_token`, and admin `totp_secret` / `totp_enabled`. |
| **Auth & Core Users** | `preferences` | `schema.sql` + `002` | `user_id`. Stores `target_markets_json`, `categories_json`, `min_value_eur`, `min_lead_days`, `must_have_keywords`, `exclude_keywords`, `digest_frequency` (`daily` / `paused`), and `last_email_sent_at` watermark. |
| **Auth & Core Users** | `sessions` | `schema.sql` + `008` | `token_hash` (SHA-256 of `oit_session` cookie). 30-day TTL + `admin_2fa_verified_at` timestamp for `/ops-desk/` TOTP verification. |
| **Auth & Core Users** | `magic_links` | `schema.sql` | `token_hash`. Single-use password recovery / sign-in tokens with expiry and `used_at` guard (auto-pruned when expired). |
| **Delivery & Billing** | `delivery_log` | `schema.sql` | `id`. Audit log of daily matched digest emails sent via Resend (`tender_uids_json`, `resend_message_id`, `status`). |
| **Delivery & Billing** | `payment_events` | `schema.sql` | `id`. Immutable log of Stripe webhook lifecycle events (`checkout.session.completed`, `invoice.paid`, `customer.subscription.deleted`, amounts, currency). |
| **Delivery & Billing** | `contact_messages` | `schema.sql` | `id`. Stores `/contact/` and `/partners/` Turnstile-protected submissions (pending partner applications surface automatically in `/ops-desk/` -> **Partners**). |
| **Workspace & Qualification** | `business_profiles` | `002_phase2_journey.sql` | `user_id`. Stores agency `team_size`, `annual_revenue_band`, `entity_countries_json`, and `open_to_consortium` for readiness alignment (`GO` vs `NO_GO_BLOCKER`). |
| **Workspace & Qualification** | `capability_catalog` | `002_phase2_journey.sql` + `seed_catalog.sql` | `id`. 122+ verified certifications, security clearances, and procurement frameworks (`Cyber Essentials`, `ISO 27001`, `G-Cloud`, `DOS`, `IRAP`, `SOC 2`, etc.) plus crowdsourced custom credentials. |
| **Workspace & Qualification** | `user_credentials` | `002_phase2_journey.sql` | `(user_id, catalog_id)`. Join table mapping each subscriber to their held certifications and frameworks. |
| **Workspace & Qualification** | `subscriber_webhooks` | `002_phase2_journey.sql` | `id` (`user_id` unique). Outbound HTTPS webhook URL, `hmac_secret` (`X-OIT-Signature` HMAC-SHA256), `last_webhook_sent_at` watermark, and `failure_count` (SSRF-guarded). |
| **Workspace & Qualification** | `api_keys` | `002_phase2_journey.sql` | `id`. Pro-only named workspace tokens (`oit_live_...`, up to `5` active tokens per workspace via `POST /api/api-keys` and individual revocation via `DELETE /api/api-keys/:id`), storing only `label`, `key_prefix`, `last_used_at`, and SHA-256 `key_hash`. |
| **Workspace & Qualification** | `saved_tenders` | `005_saved_tenders.sql` | `(user_id, slug)`. Cross-device saved tender shortlist and per-tender notes in `/workspace/`. |
| **Tender Vault** | `live_tenders` | `003` + `004` + `006` | `slug`. Active normalized tenders (`payload_json`, `score`/`fit_score`, `budget_eur`, `deadline_at`), subscriber-only deep intelligence (`analysis_json`, `analyzed_at`), single-reel status (`social_status`, `social_updated_at`), and roundup cooldown (`roundup_featured_at`). |
| **Partners & Leads** | `partners` | `007_partners_and_commissions.sql` | `code`. Approved affiliate registry (`name`, `email`, corporate `domain`, `payout_method` [`wise`/`paypal`], `payout_details`, `commission_pct` [`10`], `status` [`active`/`paused`]). |
| **Partners & Leads** | `partner_commissions` | `007_partners_and_commissions.sql` | `id` (`stripe_invoice_id` unique). Ledger of 10% recurring commissions (`pending_hold` with 30-day `eligible_at`, `paid` with `payout_batch_id` & `payout_reference`, or `voided` on refund/dispute). |
| **Partners & Leads** | `partner_leads` | `009` + `010` | `id` (`email` unique). MX-verified SME gatekeeper outreach pipeline (`contact_name`, `role`, `business_name`, `website`, `country`, `category`, `personalization_note`, `source_url`, `status`, `emails_sent`, `last_emailed_at`, `replied_at`, `first_subject`, `last_resend_id`). |
| **Partners & Leads** | `outreach_suppressions` | `010_outreach_hygiene.sql` | `email` (`domain` indexed). Zero-Resend-quota D1 blocklist of bounced, complained, or unsubscribed addresses/domains so deleted rows are never re-scraped or re-emailed. |
| **Anti-Scraping & Security** | `mcp_brief_access` | `011_mcp_anti_scraping.sql` | `(user_id, slug, day_utc)`. Tracks unique deep-brief opens per Pro subscriber (`<= 15/day`, `<= 60/month`; repeat reads of an already-opened `slug` that day cost `0`). |
| **Anti-Scraping & Security** | `mcp_rate_buckets` | `011_mcp_anti_scraping.sql` | `(user_id, minute_bucket)`. Enforces `10` req/min burst ceiling on `POST /api/mcp` (auto-pruned daily at `05:30 UTC`). |
| **Anti-Scraping & Security** | `security_alerts` | `011_mcp_anti_scraping.sql` | `id`. Logs automatic velocity token revocations (`15` unique briefs in `< 5 min`) and preference-walking throttles (`> 5` preference edits/day with active token) for `/ops-desk/` -> **Audit Log**. |
| **Attribution & Usage** | `utm_daily_stats` | `012_utm_usage.sql` | `(day_utc, utm_source, utm_medium, utm_campaign, utm_content, target_group)`. Zero-cookie, zero-PII daily aggregate click rollups across emails (`briefing_email`, `transactional_email`), webhooks (`subscriber_webhook`), MCP (`mcp_workspace`), RSS (`rss`), and acquisition campaigns, surfaced in `/ops-desk/` -> **Overview**. |

---

## 6. Secrets and Environment Variables Inventory

Never commit secret values to git or print secret names in public web pages.

### 6A. Cloudflare Worker (`open-it-tenders-api`)

| Name | Kind | Purpose |
|---|---|---|
| `DB` | D1 Binding (`wrangler.toml`) | Binds `open-it-tenders-db` (`aa332334-25d4-4764-9361-0c657abd4430`). |
| `APP_ORIGIN` | Plaintext Var (`wrangler.toml`) | Canonical origin (`https://openittenders.com`). |
| `FROM_EMAIL` | Plaintext Var (`wrangler.toml`) | `Maria at Open IT Tenders <maria@mail.openittenders.com>`. |
| `REPLY_TO_EMAIL` | Plaintext Var (`wrangler.toml`) | `maria@openittenders.com`. |
| `SUPPORT_EMAIL` | Plaintext Var (`wrangler.toml`) | `support@openittenders.com`. |
| `ADMIN_EMAILS` | Encrypted Secret | Comma-separated founder email allowlist gating `/api/admin/*` and `/ops-desk/`. |
| `INTERNAL_DIGEST_SECRET` | Encrypted Secret | Shared constant-time bearer/header secret authenticating `/api/internal/*` calls from GitHub Actions. |
| `RESEND_API_KEY` | Encrypted Secret | Sends Maria's daily matched digests, password recovery links, welcome emails, and contact notifications via verified `mail.openittenders.com`. |
| `STRIPE_SECRET_KEY` | Encrypted Secret | Creates 3-day free trial `$79/mo` Checkout sessions and Stripe Customer Portal links (currently Test Mode until pre-launch flip). |
| `STRIPE_PRICE_ID_PRO` | Encrypted Secret | Stripe recurring price ID for the `$79/month` Pro Plan. |
| `STRIPE_WEBHOOK_SECRET` | Encrypted Secret | Verifies `Stripe-Signature` HMAC-SHA256 on `POST /api/webhooks/stripe`. |
| `TURNSTILE_SECRET_KEY` | Encrypted Secret | Server-side verification for Cloudflare Turnstile widgets on `/signin/`, `/#access`, `/contact/`, and `/partners/`. |
| `GITHUB_DISPATCH_TOKEN` | Encrypted Secret | Fine-grained GitHub token allowing Worker `scheduled()` to trigger `workflow_dispatch` runs on `sluxia/labs`. |
| `GITHUB_REPO` | Optional Var | Defaults to `sluxia/labs`. |

### 6B. GitHub Actions (`sluxia/labs` Repository Variables & Secrets)

| Name | Kind | Used By | Purpose |
|---|---|---|---|
| `GEMINI_MODEL` | Repo Variable | Enrichment, Social, Lead Auditor | Comma-separated Gemini model list ordered sharpest to highest Free Plan quota (zero hardcoded defaults). |
| `GROQ_MODEL` | Repo Variable | Enrichment, Social, Lead Auditor | Comma-separated Groq model list ordered sharpest to highest Free Plan quota (zero hardcoded defaults). |
| `GEMINI_API_KEY` | Repo Secret | Enrichment, Social, Lead Auditor | Comma-separated Google AI Studio keys across distinct Google Cloud projects. |
| `GROQ_API_KEY` | Repo Secret | Enrichment, Social, Lead Auditor | Comma-separated Groq API keys across distinct Groq organizations. |
| `INTERNAL_DIGEST_SECRET` | Repo Secret | All internal sync workflows | Authenticates requests to `https://openittenders.com/api/internal/*`. |
| `CLOUDFLARE_API_TOKEN` | Repo Secret | Daily & Weekly workflows | Deploys static builds to Cloudflare Pages (`open-it-tenders`). |
| `CLOUDFLARE_ACCOUNT_ID` | Repo Secret | Daily & Weekly workflows | Cloudflare account identifier (`c2554c5cffe9cb7d1a979cc33bf9f391`). |
| `RESEND_API_KEY` | Repo Secret | Daily workflow | Enables transactional/digest email dispatch checks. |
| `PEXELS_API_KEY` | Repo Secret | Social workflows | Fetches background B-roll clips for 9:16 vertical reels. |
| `DEVTO_API_KEY` | Repo Secret | Weekly newsletter workflow | Auto-publishes Monday `/digest/YYYY-MM-DD/` articles to Dev.to with `canonical_url` pointing back to `openittenders.com`. |
| `TENDER_SNIPER_PROXIES` | Repo Secret (Optional) | Daily & Lead Finder workflows | Optional comma-separated rotating proxy URLs for `sniper/http_client.py` (falls back to direct browser-header requests when unset). |
| `SLACK_BOT_TOKEN` & `SLACK_CH_*` | Repo Secrets | Social, Ops & PR notifications | Posts MP4 + raw JSON payloads to `#social-ready` (`SLACK_CH_SOCIAL`) and status alerts to `#ops`, `#reviews`, `#tasks`, and `#founder-gates`. |

---

## 7. Authentication, Subscriber Delivery, and Stripe Billing

- **Same-Origin API (`https://openittenders.com/api/*`):** Eliminates cross-domain cookies, preflight latency, and browser redirect warnings.
- **Authentication:** Password-first registration and sign-in (`PBKDF2-SHA256`, 100,000 iterations, random 16-byte salt) with single-use magic-link password recovery (2-minute cooldown, 3/hour rate cap), Cloudflare Turnstile verification, and 30-day `HttpOnly; Secure; SameSite=Lax` `oit_session` cookies.
- **Daily Watermark Delivery, 820px Editorial Briefing Emails & Unified Webhooks (`sniper/dispatch_daily.py` + `worker/src/index.js`):**
  - Matches active `trialing` and `pro` users against tenders added or updated after each user's `preferences.last_email_sent_at` and `subscriber_webhooks.last_webhook_sent_at` watermarks so subscribers never receive duplicate alerts.
  - Sends **`820px` white-canvas 2-column editorial ledger briefings** from `Maria at Open IT Tenders <maria@mail.openittenders.com>` with the official `logo-email.png` masthead, `GO`/`REVIEW` readiness verdict, country + human IT category labels, Georgia serif title, buyer, word-boundary scope excerpt, right-column tabular budget + EUR equivalent + deadline (`days left`), mobile stacking (`<= 640px`), and UTM tags (`?utm_source=briefing_email&utm_medium=email&utm_campaign=daily_digest&utm_content=tender_brief` / `workspace_cta`). Admins can trigger a live preview email to their own inbox without advancing `last_email_sent_at` via `POST /api/admin/send-test-digest`.
  - Both `POST /api/webhook/test` and the `06:00 UTC` daily dispatcher send **one unified, Airtable-ready JSON schema** (`event`, `sent_at`, `company`, `count`, `latest_tender`, and `tenders[]` with `slug`, `title`, `buyer`, `region`, `country`, `budget_text`, `budget_eur`, `deadline_at`, `categories`, `categories_text`, and UTM-tagged `url` `?utm_source=subscriber_webhook&utm_medium=webhook&utm_campaign=daily_push`), stripping internal connector `uid`s, signing with optional `X-OIT-Signature` (`HMAC-SHA256`), and blocking private/loopback IPs against SSRF.
- **Workspace Header, Stale-While-Revalidate & Pro Billing UX (`/workspace/`):**
  - `/workspace/` paints instantly from `localStorage.oit_ws_me_v1` and always revalidates `/api/me` in the background, titling the page **`{Company Name} Workspace`** (`#wsHeading`) while keeping `#wsPlanBadge` strictly to the plan label (`Pro Plan ($79/mo)` or `3-Day Free Trial`).
  - Active `pro` accounts hide `Trial End Date`, hide `Activate Pro ($79/mo)` when no Stripe portal ID is present (showing `Manage billing` only when `stripe_customer_id` exists), and `POST /api/billing/checkout` rejects duplicate checkouts on active `pro` accounts.
- **First-Party Zero-Cookie UTM Usage Tracking (`POST /api/track/utm` + `012_utm_usage.sql`):**
  - `Layout.astro` fires a session-deduped `navigator.sendBeacon('/api/track/utm', ...)` whenever `?utm_source=...` is present (filtering link-unfurling bot User-Agents such as `Slackbot`, `Twitterbot`, and `LinkedInBot`), rolling daily clicks into `utm_daily_stats` with zero cookies, zero IPs, and zero PII.
  - Lifecycle UTM sources (`briefing_email`, `transactional_email`, `subscriber_webhook`, `mcp_workspace`) never overwrite first-touch acquisition `localStorage.oit_utm`, which flows into `POST /api/trial-signup` (`users.utm_source`, `utm_medium`, `utm_campaign`) and `/partners/` applications.
- **Stripe Subscription Lifecycle (`POST /api/webhooks/stripe`):**
  - `checkout.session.completed`: Links `stripe_customer_id` and `stripe_subscription_id`, sets `plan_status = 'trialing'` (or `'pro'`), logs `payment_events`, and sends Maria's branded `logo-email.png` welcome email.
  - `invoice.paid`: When `amount_paid > 0`, upgrades `plan_status = 'pro'`, logs `payment_events`, and records a 10% `pending_hold` commission in `partner_commissions` (`eligible_at = paid_at + 30 days`) if `users.referred_by` maps to an active partner.
  - `charge.refunded` and `charge.dispute.created`: Automatically updates any `pending_hold` commission matching that `stripe_charge_id` or `stripe_invoice_id` to `voided`.
  - `customer.subscription.deleted`: Sets `plan_status = 'cancelled'` and revokes active `api_keys`.

### Pro-Only AI Workspace & MCP Server (`POST /api/mcp`, `/mcp/`, and 7 Anti-Scraping Defenses)
- **Public Marketing & Multi-Client Setup (`/mcp/` + `/workspace/`):**
  - Public `/mcp/` page markets AI workspace tender qualification without disclosing backend infrastructure and provides a locked-height **6-client configuration switcher** (`OpenCode` `"type": "remote"` + `"oauth": false`, `Claude Code` `--transport http`, `Claude Desktop` `npx -y mcp-remote` stdio bridge with `AUTH_HEADER` env, `Cursor` `mcpServers`, `OpenAI Codex` TOML `[mcp_servers.open-it-tenders]`, and `VS Code` portable Copilot `mcpServers`).
  - In `/workspace/` (**Automation & Access**), Pro subscribers manage **up to `5` named active tokens** (`POST /api/api-keys`, per-row `DELETE /api/api-keys/:id`) displayed in a structured **Name / Token / Created / Last used / Revoke** table alongside a 3-block stat strip (**Active tokens**, **Daily briefs**, **Monthly briefs**) and a **closed-by-default `<details>` accordion** housing the 6-client configs.
- **1. Cash-Paid `pro` Gate Only:** `trial`, `trialing`, and `cancelled` accounts receive `HTTP 403`. Stripe refunds, disputes, and cancellations auto-revoke active `api_keys`.
- **2. Zero Pagination & Preference-Walk Throttle:** Exposes 3 read-only JSON-RPC 2.0 tools (`list_matched_tenders` max `15` summaries, `get_saved_shortlist` max `25` summaries, `get_tender_brief`) with zero `offset`/`page` arguments. `PATCH /api/preferences` is capped at `5` updates per UTC day while a workspace token is active.
- **3. Hard Unique-Brief Ceiling (`15/day`, `60/month`):** Re-reading a `slug` already opened that UTC day is free; new distinct `slug`s cap at `15` per UTC day and `60` per UTC month (`mcp_brief_access`).
- **4. Velocity Auto-Revoke Tripwire:** Burst rate-limited to `10` requests/minute (`mcp_rate_buckets`); pulling all `15` daily unique briefs within `< 5 minutes` automatically revokes `api_keys.revoked_at` and writes a `mcp_velocity_auto_revoke` alert to `security_alerts` (surfaced in `/ops-desk/` -> **Audit Log**).
- **5. Sanitized Projection & UTM Attribution:** `sanitizeMcpTenderSummary` and `sanitizeMcpFullBrief` strip raw `uid`, `content_hash`, `score`, `payload_json`, and `analysis._meta`, and tag `brief_url` with `?utm_source=mcp_workspace&utm_medium=mcp&utm_campaign=pro_connector`.
- **6. Per-Subscriber Canary Watermark:** Every brief embeds `brief_ref: "OIT-XXXXXXXXXX"` computed via `HMAC-SHA256(INTERNAL_DIGEST_SECRET, "brief-canary:<user_id>:<slug>")` so any leaked brief identifies the exact subscriber account.
- **7. Dynamic Per-Token Config Injection:** `buildMcpClientConfigs` / `buildProConnectorInfo` dynamically pre-fill newly generated tokens across all 6 client schemas once at creation time and mask stored keys (`oit_live_...••••`) thereafter.

---

## 8. Partner Program, 3-Gate Lead Pipeline, and Monthly Payouts

### Attribution, Anti-Spoofing, and Payout Rules
- **Commission Structure:** **10% recurring revenue share** (`$7.90/month` per `$79/month` Pro subscriber) for the lifetime of the subscription.
- **First-Touch 30-Day Browser Lock:** Visitors arriving with `?ref=<code>` or `?via=<code>` store `{ code, ts }` in `localStorage.oit_ref` (`Layout.astro`). Existing unexpired (< 30 days) codes are never overwritten by later clicks.
- **Server-Side Allowlist & Self-Referral Block:** During signup, the Worker checks that `code` exists with `status = 'active'` in `partners` and runs `!isSelfReferral(signupEmail, partner)` (blocks exact email matches and matching corporate domains while permitting distinct consumer providers such as `gmail.com`). Unregistered codes are ignored silently, and `users.referred_by` is immutable once set.
- **Founder-Approved Monthly Payouts:** Paid manually on the **1st of each month** via **Wise** (batch CSV upload) or **PayPal** after a **30-day refund hold** (`eligible_at <= current_utc`), subject to a **`$50` (`5000` cents) minimum payout threshold** (smaller eligible balances automatically roll over).
- **Isolated Partner Outreach Subdomain, 2-Paragraph Format & Hybrid Link Strategy (`connect.openittenders.com`):**
  - Sends and receives through **`robert.m@connect.openittenders.com`** on Resend Ireland (`eu-west-1`, `Resend Forge: Ready`, DKIM + SPF + Inbound `MX 10 receive-euw1.forge.rmta.net` + organizational `_dmarc` TXT verified), keeping partner outreach reputation strictly separated from subscriber transactional and daily digest delivery on `maria@mail.openittenders.com` (`mail.openittenders.com`).
  - **Email 1:** Plain 1-to-1 text format (2 substantive paragraphs + short CTA line, zero heavy HTML/tables/images) with **one single UTM-tagged `<a href>` link** (`https://openittenders.com/partners/?utm_source=partner_outreach&utm_medium=email&utm_campaign=email_1`). `Layout.astro` + `partners.astro` capture first-touch `oit_utm` so `/ops-desk/` logs exact outreach attribution on every Partner Application.
  - **Email 2 (Final follow-up, 5 to 7 days later):** Direct UTM-tagged link to the free Readiness and Turnover Checker (`https://openittenders.com/tools/readiness-check/?utm_source=partner_outreach&utm_medium=email&utm_campaign=email_2`) so prospects land 1-click inside the live diagnostic tool with full `email_2` UTM attribution and zero Google AI Overview lag on a young domain.
- **Resend-Lean Outreach Dispatcher & Bounce/Unsubscribe Auto-Deletion (`sniper/partner_outreach.py`, `.github/workflows/partner-outreach.yml`):**
  - **Triple Zero-Send Safety Lock:** Defaults to `--dry-run` (`0` emails sent, `0` Resend calls); `--live` is still refused unless `OUTREACH_LIVE_ENABLED == "true"`, and the workflow is manual `workflow_dispatch`-only (not wired into the Worker Cron until founder activates outreach).
  - **Free-Plan Quota Discipline (`<= 6` emails/weekday = `< 4.5%` of Resend's 3,000/mo Free Plan):** Zero Resend Audience contacts used, pre-send live DNS `MX` + website `HTTP 200` gate (deletes dead domains before calling Resend), and automatic early stop if Resend's daily remaining quota drops below `50` so `Maria` subscriber digests and `FindMeATool` always have headroom.
  - **4-Path Bounce & Unsubscribe Auto-Deletion:** Bounced, complained, or unsubscribed contacts are **immediately deleted from `partner_leads`** and recorded in D1 `outreach_suppressions` (`0` Resend storage used; merged into `GET /api/internal/leads/domains` so the scraper never re-adds them) via: (1) pre-send dead-`MX`/404 gate, (2) Svix-verified `POST /api/webhooks/resend` (`email.bounced`, `email.complained`, and `email.received` opt-out replies; genuine replies flip `status = 'replied'` automatically), (3) zero-Resend-credit RFC 8058 `List-Unsubscribe` Worker endpoint (`GET`/`POST /api/outreach/unsubscribe`), and (4) 1-click **Remove** button in `/ops-desk/` -> **Leads**.

### 3-Gate Partner Gatekeeper Lead Finder (`sniper/partner_lead_finder.py`)
Runs every Tuesday and Friday at `09:15 UTC` via `.github/workflows/partner-lead-finder.yml` with **zero AI used for web discovery**:
1. **Stateful Git-Backed Round-Robin Cursor (`output/partner-leads/lead_source_state.json`):**
   - Tracks 8 verified static-HTML industry directories across English-speaking Europe, the UK, Australia, and Canada (`eu_ecso_members`, `eu_be_cyber_coalition`, `au_crest_approved`, `ca_security_consultants`, `uk_nwcsc_members`, `ca_ncc_members`, `eu_digital_sme`, `uk_ukc3_clusters`).
   - Selects the least-recently-run `active` directory (`last_run_at` ascending). If a directory times out or returns 0 parseable external links, the scraper skips automatically to the next active directory in the queue.
   - Calls `GET /api/internal/leads/domains` before crawling so domains and emails already present in D1 `partner_leads` or `partners` cost zero external HTTP requests.
   - Crawls one polite slice (`batch_links = 25` starting at `cursor_offset`) across `/`, `/about`, `/team`, and `/contact`, advances `cursor_offset`, and flips `status` to `"exhausted"` once `cursor_offset >= total_links` or `consecutive_zero_new >= 2`.
2. **Gate 1 (Deterministic ICP and Asset Hygiene):**
   - Rejects `.gov`, `.edu`, `.ac.uk`, `.mil`, social platforms, CDNs, job boards, Big-4/global system integrators (`deloitte.com`, `accenture.com`, `ibm.com`, `capgemini.com`, etc.), universities/foundations/councils (`NON_PARTNER_TITLE_RE`), asset filenames (`.png`, `.svg`, `.js`, `.pdf`), and non-outreach mailboxes (`noreply@`, `privacy@`, `dpo@`, `support@`, `billing@`, `careers@`, `security@`).
3. **Gate 2 (DNS `MX` Mail-Server Verification via `has_valid_mx_record`):**
   - Queries Cloudflare DNS-over-HTTPS (`https://cloudflare-dns.com/dns-query?name=<domain>&type=MX`) for every candidate email and drops any domain without active `MX` records (including null-MX `0 .`), preventing hard bounces before D1 insertion.
4. **Gate 3 (20-Lead Batch AI ICP & Irregularity Auditor via `ai_audit_leads_batch`):**
   - Sends already-scraped, MX-verified candidates in compact batches of `<= 20` leads to the rotating CSV `GEMINI_*` -> `GROQ_*` pool to reject non-ICP organizations (oversized enterprises, public agencies, non-profits, consumer shops, or malformed records) and clean `contact_name`, `business_name`, `role`, and a 1-sentence `personalization_note` grounded strictly in the scraped page excerpt.
   - Syncs approved rows into D1 via `POST /api/internal/leads/sync` (`INSERT OR IGNORE` on unique `email`).

---

## 9. Founder Operations Desk (`/ops-desk/`) and Optional TOTP 2FA

- **URL:** `https://openittenders.com/ops-desk/` (`ventures/tender-sniper/web/src/pages/ops-desk.astro`).
- **6 Operational Tabs (15-Row Pagination + Click-to-Toggle `(?)` Helper Tooltips):**
  1. **Overview:** Live MRR, active Pro vs. trialing subscribers, tender enrichment progress by region, partner commission buckets, **24-Hour Live Activity Pulse** (new tenders 24h, deep enrichments 24h, social reels run/approved 24h, partner leads pipeline), and **Channel & UTM Usage (7d / 30d)** across briefing emails, outbound webhooks, MCP brief links, RSS feeds, and acquisition campaigns.
  2. **Partners:** Pending `/partners/` applications with 1-click **Approve**, `+ Add Partner` modal (`640px`), active/paused toggle, and referral link copy (`/?ref=<code>` and `/tools/readiness-check/?ref=<code>`).
  3. **Leads:** Searchable, filterable view of all MX-verified `partner_leads` (`new`, `email_1_sent`, `email_2_sent`, `replied`, `converted`), inline status updates enforcing the 2-email cap, and 1-click **Prune Stale (14d+)** button.
  4. **Monthly Payouts:** Splits eligible commissions (`eligible_at <= current_utc`) into `Payable (>= $50)` and `Rolling Over (< $50)`, exports a ready-to-upload **Wise Batch CSV**, and records transaction references via **Mark as Paid**.
  5. **Subscribers:** Searchable subscriber table showing plan status, company, referral attribution (`referred_by`), and signup date.
  6. **Audit Log:** Recent commission ledger entries (`pending_hold`, `paid`, `voided`) and recent signups.
- **4-Layer Stealth and Access Security:**
  1. **Zero Data in Static HTML:** The static page serves an empty shell; all metrics load exclusively from `/api/admin/*`.
  2. **Encrypted `ADMIN_EMAILS` Gate:** Every `/api/admin/*` route verifies a valid `HttpOnly` `oit_session` cookie whose user email matches `env.ADMIN_EMAILS`. Unauthenticated or non-admin visitors receive `HTTP 403` and see a generic `"Page not found"` view.
  3. **In-App RFC 6238 TOTP 2FA Toggle (`2FA: On / Off`):** Admins can enable or disable 6-digit authenticator 2FA (Google Authenticator, 1Password, Authy) directly from the top bar (`/api/admin/2fa/setup`, `/enable`, `/disable`, `/verify`). When `totp_enabled == 1`, every new browser session must verify a live 6-digit TOTP code (`±1` 30-second window) before any `/api/admin/*` data endpoint responds.
  4. **Zero Indexing:** Blocked in `robots.txt`, omitted from all XML/HTML sitemaps, `llms.txt`, navigation, and footers, and served with `X-Robots-Tag: noindex, nofollow, noarchive, nosnippet`, `Cache-Control: private, no-store`, and `<meta name="robots" content="noindex, nofollow" />`.

---

## 10. Social Video Factory and SEO Content Standards

- **9:16 Vertical Video Factory (`ventures/tender-sniper/social/`):**
  - Single-tender reels (`social-media-agent.yml`, every 2h) and themed Top 3 / Top 5 roundup reels (`social-roundup-agent.yml`, every 4h across 36 themes with 14-day tender cooldown).
  - Voiceover scripts always pronounce **`Open I T Tenders dot com`**, spell out numbers/currencies/dates in words, strip raw procurement reference codes, hold 5 seconds on the opening title, and close on the trial CTA button.
  - **Platform-Native Caption Rules (`script_and_captions.py`, `run_roundup.py`):**
    - **`x`** (`<= 280` chars, multi-line) and **`linkedin`** (multi-line B2B brief) include and deterministically enforce the exact direct tender URL (`https://openittenders.com/tender/<slug>/`).
    - **`instagram`**, **`facebook`**, **`youtube_title`** (`<= 100` chars), **`youtube`** (`#Shorts` + bio CTA), and unified **`caption`** contain **zero URLs** and multi-line formatting.
  - **Deterministic + AI QA Gate (`social/mgr_review.py`):** Verifies `1080x1920` resolution, audio stream presence, duration bounds, non-blank `0.00s` frame, zero OpSec leaks, and per-platform URL/newline compliance, with 1 automatic self-healing retry before posting the MP4 + raw parseable JSON (`slug`, `kind`, `caption`, `youtube_title`, `youtube_caption`, `instagram`, `facebook`, `linkedin`, `x`) to `#social-ready`.
- **Editorial SEO & Syndication Standards:**
  - Authored guides and buyer/capability hubs must exceed **1,200 words**, include a neutral-daylight 16:9 editorial hero image, embed live matching tenders, define 5 custom FAQs (`Article` + `FAQPage` + `CollectionPage` + `BreadcrumbList` JSON-LD), and pass `python3 ventures/tender-sniper/scripts/audit_seo_guides.py` (`my-voice`, `banned.yaml`, and OpSec audit).
  - Publish **1 to 2 authored guides per week** on a gradual cadence (no bulk dumps), complemented by 18 RSS feeds (`/feeds/`) and Monday Dev.to canonical syndication.

---

## 11. Founder Operational Runbooks

### Runbook A: 1st-of-Month Partner Payouts (Wise / PayPal)
1. Sign in at `https://openittenders.com/signin/` with your founder email and open `https://openittenders.com/ops-desk/` (enter your 6-digit authenticator code if 2FA is ON).
2. Open the **Monthly Payouts** tab and review **Payable (`>= $50`, 30-day hold cleared)** vs. **Rolling Over (`< $50`)**.
3. Click **Export Wise Batch CSV** to download Wise-formatted payouts (and send any PayPal payouts manually).
4. Upload the CSV in Wise Business, approve the transfer batch, then click **Mark as Paid** next to each paid partner in `/ops-desk/` and paste the Wise/PayPal transaction ID to lock `status = 'paid'` in D1.

### Runbook B: Flipping Stripe from Test Mode to Live Mode
1. In Stripe Dashboard (Live Mode), create or verify the **`$79/month` Pro Plan** recurring price (with 3-day trial enabled in Checkout creation) and copy the `price_...` ID.
2. In Stripe Dashboard -> **Developers -> Webhooks**, add live endpoint **`https://openittenders.com/api/webhooks/stripe`** subscribed to these **5 events**:
   - `checkout.session.completed`
   - `invoice.paid`
   - `charge.refunded`
   - `charge.dispute.created`
   - `customer.subscription.deleted`
3. Update the three encrypted Worker secrets on `open-it-tenders-api`:
   ```bash
   CLOUDFLARE_ACCOUNT_ID=c2554c5cffe9cb7d1a979cc33bf9f391 npx wrangler secret put STRIPE_SECRET_KEY --config ventures/tender-sniper/worker/wrangler.toml
   CLOUDFLARE_ACCOUNT_ID=c2554c5cffe9cb7d1a979cc33bf9f391 npx wrangler secret put STRIPE_PRICE_ID_PRO --config ventures/tender-sniper/worker/wrangler.toml
   CLOUDFLARE_ACCOUNT_ID=c2554c5cffe9cb7d1a979cc33bf9f391 npx wrangler secret put STRIPE_WEBHOOK_SECRET --config ventures/tender-sniper/worker/wrangler.toml
   ```
4. Submit one live trial checkout on `https://openittenders.com/#access`, confirm `/ops-desk/` -> **Subscribers** shows `trialing` and Stripe Webhook delivery returns `HTTP 200`, then cancel the verification trial in Stripe Customer Portal.

### Runbook C: Rotating Free Gemini / Groq Credentials and Models
- **Adding or replacing models (no code edit needed):**
  ```bash
  gh variable set GEMINI_MODEL --repo sluxia/labs --body "model-primary,model-secondary,model-high-quota"
  gh variable set GROQ_MODEL --repo sluxia/labs --body "model-primary,model-secondary"
  ```
- **Rotating comma-separated API keys (use separate Google Cloud projects / Groq orgs for independent Free Plan quotas):**
  ```bash
  gh secret set GEMINI_API_KEY --repo sluxia/labs --body "key_proj_1,key_proj_2,key_proj_3"
  gh secret set GROQ_API_KEY --repo sluxia/labs --body "key_org_1,key_org_2"
  ```

### Runbook D: Adding New Partner Directories to the Lead Finder
1. Verify the candidate URL renders static external member links (`HTTP 200` via `sniper/http_client.py`, not an empty client-rendered SPA shell) and targets boutique SME bid writers, Cyber Essentials / ISO 27001 / IRAP / SOC 2 assessors, or fractional CTOs in UK, IE, AU, CA, or English-speaking EU.
2. Append an entry to `sources` in `ventures/tender-sniper/output/partner-leads/lead_source_state.json` with `"status": "active"`, `"cursor_offset": 0`, `"consecutive_zero_new": 0`, and `"last_run_at": ""`.
3. Run `pytest ventures/tender-sniper/tests/test_partner_lead_finder.py` and merge via PR; the Tue/Fri `09:15 UTC` job will pick it up automatically in round-robin order.

### Runbook E: Local Preview, D1 Migrations, and Deployment
- **Google Drive Sync Note:** If working on a macOS Google Drive File Provider mount where `.git/objects/pack` or `node_modules` dehydrate, run git, test, build, and deploy commands inside a clean local-disk clone (for example under `/private/var/folders/.../opencode/labs-deploy`).
- **1. Local Web Build & Preview (Mandatory Before Any Push):**
  ```bash
  npm --prefix ventures/tender-sniper/web run build
  npm --prefix ventures/tender-sniper/web run preview -- --host 127.0.0.1 --port 4323
  ```
  *(Note: `prebuild` automatically pulls today's live D1 public snapshot via `/api/public/active-snapshot` whenever local `manifest.json` is older than 6 hours. For authenticated `/workspace/` or `/ops-desk/` UI changes—where Cloudflare Turnstile and `openittenders.com` `HttpOnly` cookies prevent signing in on `127.0.0.1`—generate a pre-authenticated preview screenshot in `ventures/tender-sniper/tests/` for visual review before pushing.)*
- **2. Run Tests Before Merging:**
  ```bash
  node --test ventures/tender-sniper/worker/tests/worker.test.mjs
  PYTHONPATH=ventures/tender-sniper pytest ventures/tender-sniper/tests/
  ```
- **3. Apply D1 Migrations & Deploy Worker (When `worker/` Is Updated):**
  ```bash
  CLOUDFLARE_ACCOUNT_ID=c2554c5cffe9cb7d1a979cc33bf9f391 npx wrangler d1 execute open-it-tenders-db --remote --file=ventures/tender-sniper/worker/migrations/<NNN_name>.sql
  CLOUDFLARE_ACCOUNT_ID=c2554c5cffe9cb7d1a979cc33bf9f391 npx wrangler deploy --config ventures/tender-sniper/worker/wrangler.toml
  ```
- **4. Deploy Static Web Build to Cloudflare Pages (After PR Merge & Approval):**
  ```bash
  CLOUDFLARE_ACCOUNT_ID=c2554c5cffe9cb7d1a979cc33bf9f391 npx wrangler pages deploy ventures/tender-sniper/web/dist --project-name open-it-tenders --branch main --commit-dirty=true
  ```
