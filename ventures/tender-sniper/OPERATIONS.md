# Open IT Tenders — Operations & Architecture Decision Manual

> **Living Reference:** How every operational system on `openittenders.com` works, how to run or audit it, and **why** each architectural decision was made. Update this file whenever an operational rule, billing flow, or automation changes.

---

## 1. Platform Overview & Operating Principles

- **Product:** Open IT Tenders (`https://openittenders.com`) — curated public-sector IT, software, cloud, cybersecurity, data, and AI tender intelligence for agencies across rich English-speaking markets.
- **Autonomy & Governance:** AI agents handle ingestion, enrichment, QA, SEO publishing, and social content production end-to-end. The founder holds two hard gates:
  1. **`PAYMENT`** — every outbound spend or partner commission payout requires explicit founder approval.
  2. **`RECRUITMENT`** — hiring human contractors or adding specialized agent roles.
- **OpSec Rule (Strict Public/Backend Separation):** Never expose tech stack, hosting, repo names, internal schemas, connector IDs, environment variable names, or backend mechanics in any public page or customer-facing copy.
- **Zero Hardcoded Models:** All LLM model IDs must come strictly from environment variables (`GEMINI_MODEL`, `GROQ_MODEL`) so model deprecations never require code edits.

---

## 2. Market Scope Lock (Phase 1 vs. Phase 2)

- **Phase 1 Markets (Active):** UK (Find a Tender + Contracts Finder + devolved portals), Ireland (eTenders / TED IE), Australia (AusTender + state portals), Canada (CanadaBuys + provincial portals), and English-language EU/TED notices (`language == "en"`).
- **Why Phase 1 is locked:** Cross-border non-English EU award rates are ~3.8%, and US federal (`SAM.gov`) is already crowded at low price points. Focusing on rich English-speaking procurement markets maximizes agency willingness to pay before expanding.
- **Phase 2 Unlock Gate:** Non-English EU Location + Language clusters (DACH, Benelux, Nordics) stay paused until Phase 1 clears **`30 agency signups / 2 paid trials`** and founder explicitly unlocks Phase 2.

---

## 3. Multi-Portal Ingestion & Deduplication

- **Schedule:** Daily at `06:00 UTC` via Cloudflare Worker Cron Dispatcher (`open-it-tenders-api`, `*/15 * * * *`) triggering `.github/workflows/tender-sniper-daily.yml`.
- **Why Cloudflare Cron Multiplexer:** Consolidates all scheduled triggers into a single reliable `*/15 * * * *` Cloudflare Worker cron so GitHub Actions `:00`/`:30` schedule drops never stall daily ingestion, enrichment, or social reels.
- **Multi-Portal Resilience:** Every covered market has isolated per-domain connectors (`sniper/portals/<market>/<domain>.py`) sharing `sniper/http_client.py` (full browser headers, gzip, retry/backoff, optional `TENDER_SNIPER_PROXIES`), deterministic cross-portal deduplication (`sniper/dedup.py`), and portal health logging (`sniper/health.py`). If 1–3 portals fail transiently, the remaining healthy portals keep every market live.
- **Sync to Cloudflare D1:** Active tenders sync to `live_tenders` in D1 (`open-it-tenders-db`).

---

## 4. Deep Tender Enrichment (CSV Key/Model Rotation + Circuit Breaker)

- **Workflow:** `.github/workflows/tender-sniper-enrich-backfill.yml` (runs every 30 minutes at `:07` and `:37`; auto-disables when `remaining == 0`).
- **How it works (`sniper/deep_enricher.py` + `sniper/backfill_enrich.py`):**
  1. Fetches un-enriched tenders from D1 (`GET /api/internal/unenriched-tenders`).
  2. Harvests full official notice context (UK FTS OCDS JSON or full notice HTML), deterministically extracting direct documents, buyer references, contact emails, award weights, and Q&A deadlines.
  3. Runs env-driven LLM analysis using **comma-separated key & model rotation**:
     - `GEMINI_API_KEY` (comma-separated keys from separate Google Cloud projects) + `GEMINI_MODEL` (comma-separated models, ordered sharpest to highest daily quota).
     - `GROQ_API_KEY` (comma-separated keys from separate Groq organizations) + `GROQ_MODEL` (comma-separated models).
     - Slot order iterates **models outer, keys inner** per provider (Gemini first, then Groq), so the sharpest model runs across all keys before stepping down.
  4. **Per-Slot Circuit Breaker:** The moment any `(provider, key, model)` slot returns `HTTP 429` (quota exhausted), `404` (retired model), or `401`/`403` (bad key), that slot is cooled off for the rest of the batch and skipped immediately.
  5. **Early Batch Stop:** Once every slot in the pool is cooled off, `AllProvidersExhaustedError` stops the loop immediately (zero wasted retries) and still syncs every tender enriched earlier in the batch to D1.
  6. **Auto-Veto:** Non-IT notices (machinery, construction, medical hardware, etc.) are flagged `is_true_it_deliverable: false` and automatically removed from `live_tenders`.
- **Why this design:** Both Google AI Studio and Groq enforce Free Plan quotas **independently per model** (and per Google Cloud project / Groq organization, not per key within the same project/org). Rotating multiple verified free models + keys maximizes $0 daily throughput without hammering `429` endpoints.

---

## 5. Auth, Subscriptions & Stripe Billing

- **Same-Origin Architecture:** All API routes run on `https://openittenders.com/api/*` via Cloudflare Worker (`open-it-tenders-api`), avoiding cross-origin cookie/CORS issues.
- **Auth:** Password-first sign-in (PBKDF2-SHA256, 100k iterations) + magic-link fallback + Cloudflare Turnstile bot protection + `HttpOnly` `oit_session` cookie (30-day TTL).
- **Billing:** `$79/month` Pro Plan with a **3-day free trial** via Stripe Checkout + self-serve Stripe Customer Portal (`POST /api/billing/portal`).
- **Required Stripe Webhook Events (`/api/stripe/webhook`):**
  - `checkout.session.completed` — activates `trialing` / `pro` status and sends Maria's welcome email.
  - `invoice.paid` — upgrades to `pro` on real cash (`amount_paid > 0`), logs `payment_events`, and writes a `pending_hold` row to `partner_commissions` (30-day hold) if referred by an active partner.
  - `charge.refunded` & `charge.dispute.created` — automatically voids any `pending_hold` partner commission for that charge/invoice.
  - `customer.subscription.deleted` — sets `plan_status = 'cancelled'`.
- **Pre-Launch Gate:** Flip Stripe from Test Mode to Live Mode (`STRIPE_SECRET_KEY`, `STRIPE_PRICE_ID_PRO`, `STRIPE_WEBHOOK_SECRET`) before Product Hunt launch (**Thursday, December 17, 2026**).

---

## 6. Partner Program: Attribution, Anti-Spoofing & Monthly Payouts

- **Offer:** **30% recurring revenue share** (`$23.70/month` on `$79/month` Pro Plan) for as long as the referred agency stays subscribed.
- **Target Partners:** Freelance public-sector IT bid writers, Cyber Essentials / ISO 27001 / SOC 2 / IRAP assessors, framework advisors, and fractional CTOs (`ventures/tender-sniper/output/partner-leads/adjacent-gatekeepers-leads.csv` — 504 live-verified leads, 344 named individuals).
- **How Attribution & Anti-Spoofing Work:**
  1. **Approved Registry (`partners` table in D1):** Partners are onboarded via `POST /api/internal/partners` with a unique `code`, `name`, `email`, corporate `domain`, `payout_method` (`wise` or `paypal`), `payout_details`, `commission_pct` (`30`), and `status` (`active` / `paused`).
  2. **First-Touch 30-Day Lock (`Layout.astro` + `MatchPreferencesForm.astro`):** Visitor arrives with `?ref=<code>` (or `?via=<code>`). `localStorage.oit_ref` locks the **first** valid unexpired (< 30 days) code and will not overwrite it on subsequent clicks.
  3. **Server-Side Allowlist & Anti-Self-Referral (`worker/src/index.js`):** On `/api/subscribe`, the Worker verifies `code` is `active` in `partners` and checks `!isSelfReferral(signupEmail, partner)` (blocks exact email match and matching corporate domains; allows distinct consumer emails like `gmail.com`). Random/unregistered `?ref=` codes are **silently ignored**. Once `users.referred_by` is stored in D1, it is never overwritten.
  4. **Commission Ledger (`partner_commissions` table in D1):**
     - Created **only on Stripe `invoice.paid`** with `amount_paid > 0` (never on free trials), deduplicated by unique `stripe_invoice_id`.
     - Enters **`pending_hold`** with `eligible_at = paid_at + 30 days` (protects against refund/chargeback abuse).
     - Automatically flipped to **`voided`** if Stripe fires `charge.refunded` or `charge.dispute.created`.
- **Monthly Founder-Approved Payout Process (1st of Every Month):**
  - **Why manual batch via Wise / PayPal instead of Stripe Connect:** Standard Stripe cannot pay external affiliates without Stripe Connect KYC onboarding and per-account fees. Founder-approved monthly batches via **Wise** (best FX for UK/IE/AU/CA + CSV batch upload) or **PayPal** keep overhead at `$0` and strictly enforce the Founder `PAYMENT` gate.
  - **Minimum Payout Threshold:** **`$50`** (`5000` cents). Eligible balances under `$50` automatically roll over to the next month.
  - **Monthly Runbook (3 steps):**
    1. Open your private Founder Operations Desk (`/ops-desk/`) -> **Monthly Payouts** tab (or call `GET /api/internal/partners/payout-preview`) to review `payable_partners` (`>= $50`) and `rollover_partners` (`< $50`).
    2. Click **Export Wise Batch CSV** (or send PayPal transfers) and execute the approved batch.
    3. Click **Mark as Paid** per partner and paste the Wise/PayPal transaction reference to lock `status = 'paid'` in D1.

---

## 6b. Founder Operations Desk (`/ops-desk/`) & Optional TOTP 2FA

- **Purpose:** Private visual admin dashboard with 6 horizontal tabs (**Overview**, **Partners**, **Leads**, **Monthly Payouts**, **Subscribers**, **Audit Log**), 15-row pagination on every table, minimal 1-line private footer, standardized buttons, and custom SVG dropdown chevrons.
- **24-Hour Live Activity Pulse (`Overview`):** Displays live D1 counts for new tenders added (24h), deep enrichments completed (24h), social reels run/approved (24h), and partner leads pipeline.
- **Partner Leads Pipeline (`partner_leads` — Migration `009_partner_leads.sql`):** Tracks verified UK/AU/CA/IE gatekeeper leads (`new` -> `email_1_sent` -> `email_2_sent` -> `replied` -> `converted`) with a **2-email max outreach cap**.
  - **Daily Auto-Pruner (`05:30 UTC` inside Worker `scheduled()`):** Automatically deletes leads with `emails_sent >= 2` and `last_emailed_at <= now - 14 days` natively in D1 (zero runner minutes).
  - **Twice-Weekly Lead Finder (Tue & Fri `09:15 UTC` via `.github/workflows/partner-lead-finder.yml`):** Discovers live UK/AU/CA/IE named gatekeeper leads, verifies live websites and emails, and syncs deduplicated rows directly into D1 `partner_leads` (`/ops-desk/` -> **Leads** tab).
- **Security (4 Layers):**
  1. **Empty static shell:** Zero user, partner, or revenue data is baked into HTML/JS; everything loads dynamically from `/api/admin/*`.
  2. **Encrypted `ADMIN_EMAILS` Worker secret:** Every `/api/admin/*` route requires a valid `HttpOnly` `oit_session` cookie **and** `user.email ∈ ADMIN_EMAILS`. Non-admins get `HTTP 403` and see a generic `"Page not found"` screen.
  3. **In-App TOTP 2FA Toggle (`008_admin_2fa.sql`):** Toggle **2FA: On / Off** directly inside `/ops-desk/` using any RFC 6238 authenticator app (Google Authenticator, 1Password, Authy). When enabled, new sessions must enter a 6-digit code (`/api/admin/2fa/verify`) before any `/api/admin/*` data endpoint responds.
  4. **Zero Indexing / Zero Discovery:** Excluded from `robots.txt`, `sitemap*.xml`, `llms.txt`, header, and footer; locked down with `X-Robots-Tag: noindex, nofollow, noarchive, nosnippet`, `Cache-Control: private, no-store`, and `<meta name="robots" content="noindex, nofollow" />`.

---

## 7. Social Video Factory & Platform-Native Distribution

- **Workflows:**
  - `.github/workflows/social-media-agent.yml` (single-tender 9:16 reels every 2 hours)
  - `.github/workflows/social-roundup-agent.yml` (Top 3 / Top 5 countdown reels)
- **Copy Generation (`social/script_and_captions.py` + `social/run_roundup.py`):**
  - Uses the shared rotating CSV `GEMINI_*` / `GROQ_*` pool with deterministic fallback.
  - **Platform-native URL policy:**
    - **`x`** (`<= 280` chars, multi-line) and **`linkedin`** (B2B brief, multi-line) include the **exact direct tender URL** (`https://openittenders.com/tender/<slug>/`), deterministically verified so LLMs cannot omit or mangle the slug.
    - **`instagram`**, **`facebook`**, **`youtube_title`** (`<= 100` chars), **`youtube`** (`#Shorts` + channel bio CTA), and unified **`caption`** are strictly **zero-URL** and multi-lined (avoids unverified YouTube link restrictions and Instagram non-clickable links).
- **Automated QA (`social/mgr_review.py`):**
  - Hard deterministic checks (1080×1920, audio stream, duration bounds, non-blank frame 0.00s, OpSec guard, URL rules, multi-line rules) + AI rubric review via the same CSV rotator.
  - On `APPROVED`, uploads the MP4 + **raw parseable JSON** (`slug`, `kind`, `caption`, `youtube_title`, `youtube_caption`, `instagram`, `facebook`, `linkedin`, `x`) directly to `#social-ready`.

---

## 8. SEO, Content Cadence & Deployment

- **Canonical Domain:** `https://openittenders.com/` (old `sluxia.github.io/labs/` unpublished `HTTP 404`).
- **Editorial SEO Cadence:** Publish **1–2 authored 1,200+ word guides/hubs per week** (audited via `scripts/audit_seo_guides.py` for word count, `my-voice`/banned words, zero OpSec leaks, valid JSON-LD, and neutral-daylight 16:9 editorial hero imagery).
- **Syndication & Indexing:**
  - 18 live RSS feeds (`/rss.xml`, `/rss/[slice].xml`, `/digest/rss.xml`) + `/feeds/` directory.
  - Weekly `/digest/YYYY-MM-DD/` auto-published to Dev.to via official Dev.to API (`DEVTO_API_KEY`) with `canonical_url` pointing back to `openittenders.com`.
  - Google Search Console, Bing Webmaster Tools, and IndexNow (`HTTP 200` pings after deploys).
- **Local Preview & Deploy Rule:**
  - Always build and preview web changes locally on `http://127.0.0.1:4323/` first; never commit, push, merge, or deploy without explicit founder approval.
  - After merging web changes to `main`, run `CLOUDFLARE_ACCOUNT_ID=c2554c5cffe9cb7d1a979cc33bf9f391 npx wrangler pages deploy ventures/tender-sniper/web/dist --project-name open-it-tenders --branch main --commit-dirty=true` so Cloudflare Pages serves the fresh local build.
  - For Worker changes, run D1 migrations (`wrangler d1 execute open-it-tenders-db --remote --file=...`) before deploying `open-it-tenders-api` (`wrangler deploy`).
