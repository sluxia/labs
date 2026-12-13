# Open IT Tenders (`openittenders.com`) — Project Tracker & Decision Log

**Last updated:** 2026-12-13  
**Production Domain:** `https://openittenders.com`  
**Cloudflare Account:** `Obinnanwachuya@gmail.com` (`c2554c5cffe9cb7d1a979cc33bf9f391`) · Pages Project: `open-it-tenders`  
**Current Live Snapshot:** `393` verified IT tenders across 5 Phase 1 English markets (`427` static pages built · `55/55` Python unit tests passing)

---

## 1. Completed Milestones

| Status | Area | What Was Built & Verified |
|---|---|---|
| ✅ Done | **Multi-Portal Ingestion (26 Sources)** | 5+ independent procurement sources per Phase 1 market (`UK`, `IE`, `AU`, `CA`, `EU_EN`), each domain isolated in `sniper/portals/<market>/<domain>.py`, standardized browser HTTP client (`sniper/http_client.py` + optional `TENDER_SNIPER_PROXIES`), 3-tier cross-portal deduplication (`sniper/dedup.py`), and per-portal health logging (`sniper/health.py`). |
| ✅ Done | **LLM Precision Refiner (`sniper/llm_refiner.py`)** | 4-stage pipeline: deterministic non-IT precision veto + title/summary cleaning (removes `Country-City:` TED prefixes, ALL-CAPS titles, `Update:` preambles) + SQLite `tender_refinements` cache keyed by `content_hash` + `$0` multi-provider LLM router (GitHub Models via `GITHUB_TOKEN` with `models: read`, falling back to Cloudflare Workers AI, custom `LLM_API_URL`, or deterministic rules). Purged `52` non-IT false positives on live run (`445` → `393` clean IT tenders). |
| ✅ Done | **Rebrand to `Open IT Tenders`** | Replaced all `Tender Sniper` / placeholder copy with **`Open IT Tenders`** (`openittenders.com`) across all templates, metadata, pages, and daily CI (`wrangler pages deploy` to `open-it-tenders` at `06:00 UTC`). |
| ✅ Done | **Brand Kit (`ventures/tender-sniper/brand-kit/`)** | Ran 4 genuinely distinct concept routes (`01-open-arch`, `02-oit-ligature`, `03-indexed-folio`, `04-prism-sieve`), selected **Concept 2 (`OIT` Structural Monogram)**, built complete kit: dark/light/signal/mono SVGs, outlined all-caps `Newsreader` wordmarks & baseline-aligned lockups, self-theming `favicon.svg` + `favicon.ico` + `apple-touch-icon.png` + 17 PNG rasters + dark/light animated GIF logos (`gif/oit-mark-dark.gif`, `gif/oit-mark-light.gif`), `README.md`, and `guidelines.html`. Wired inline themed `OIT` mark + all-caps `OPEN IT TENDERS` into responsive desktop/mobile masthead. |
| ✅ Done | **60 / 30 / 10 Brand Colour System** | **60%** Midnight Ledger (`#0B0F17`) / Editorial Paper (`#F6F5F1`) + Ink (`#F3F4F6` / `#111827`) · **30%** Sovereign Teal (`#0B4F6C` light / `#2694BC` dark tonal twin, removing `#38BDF8`) · **10%** Signal Brass (`#F59E0B` dark) / Burnished Ochre (`#B45309` light) for primary conversion CTAs and active form progress bars. |
| ✅ Done | **Legal & Compliance Suite (11 Pages)** | Built `/legal/`, `/privacy/`, `/terms/`, `/gdpr/`, `/california-privacy/`, `/cookies/`, `/accessibility/`, `/acceptable-use/`, `/refunds/`, `/security/`, and `/disclaimer/` with shared bottom `LegalNav`, footer links, and Step 3 trial signup consent notice. |
| ✅ Done | **Department Email Diversification** | Removed email from the global footer and diversified page contacts across `support@`, `editorial@`, `billing@`, `legal@`, `privacy@`, `dpo@`, `security@`, `accessibility@`, and `peter@openittenders.com` (Partnerships only) so all route cleanly via Cloudflare Email Routing without looking like a solo inbox. |
| ✅ Done | **AEO Pages, Guides & Sitemaps** | Built `/faq/` (`FAQPage` JSON-LD), `/how-matching-works/`, `/guides/` + 4 regional/qualification playbooks with embedded live tenders, `/llms.txt`, `/llms-full.txt`, HTML `/sitemap/`, and XML `/sitemap-index.xml`, `/sitemap.xml` (`427` URLs), `/sitemap-pages.xml` (`34` URLs), `/sitemap-tenders.xml` (`393` tenders), plus global `Organization` + `WebSite` `SearchAction` JSON-LD and canonical/OG tags. |
| ✅ Done | **Anti-Scraper & OpSec Hardening** | Added Cloudflare Pages `public/_headers` (`X-Frame-Options: DENY`, `frame-ancestors 'none'`, `HSTS`, `nosniff`, `noindex` on trap routes), hardened `robots.txt` blocking bulk site cloners (`HTTrack`, `SiteSucker`, `WebCopier`, `AhrefsBot`, `SemrushBot`, `Bytespider`, `CCBot`) while allowing Google/Bing/verified AI answer bots, trimmed HTML `/sitemap/` to 5 featured tenders per market, added an invisible `/archive-bulk-export/` honeypot link, and renamed build assets folder to `/_assets/` (zero tech-stack leaks in `dist/`). |
| ✅ Done | **Phase 2A: Cloudflare D1 + Auth & Preferences Worker** | Provisioned `open-it-tenders-db` (`aa332334-25d4-4764-9361-0c657abd4430`, `WEUR`, 7 tables), deployed `open-it-tenders-api` live to `https://api.openittenders.com` with PBKDF2-SHA256 auth, HTTP-only sessions, single-use magic sign-in links, `/api/trial-signup`, `/api/contact`, `/api/me`, `/api/preferences`, and `/api/unsubscribe`. Wired frontend trial & contact forms directly to `api.openittenders.com`. |
| ✅ Done | **Phase 2B: Resend Daily Matched Digests (Maria)** | Verified `mail.openittenders.com` on Resend (`Resend Forge: Ready`), stored scoped `RESEND_API_KEY` + `INTERNAL_DIGEST_SECRET` in Cloudflare Worker & GitHub Actions Secrets, and wired `POST /api/internal/send-digests` into the `06:00 UTC` daily workflow sending branded matched briefings from **`Maria at Open IT Tenders <maria@mail.openittenders.com>`** (`Reply-To: maria@openittenders.com`) with `delivery_log` deduplication. |
| ✅ Done | **Phase 2C-Pre & Scale Architecture** | Expanded IT fetching net to 90+ deliverable terms & **12 buyer-aligned IT categories** with Deliverable-vs-Buyer precision rules (`56/56` Python tests); migrated API to same-origin **`https://openittenders.com/api/*`** (eliminated `api.*` subdomain & Safe Browsing redirect warning); migrated D1 (`002_phase2_journey.sql`) with `last_email_sent_at` & `last_webhook_sent_at` watermarks, `business_profiles`, **122-item crowdsourced `capability_catalog`**, `user_credentials`, `subscriber_webhooks`, `api_keys`, and Stripe Checkout/Portal/Webhook handlers (`5/5` Worker tests); shipped top-nav `Sign in` → `Workspace`, `/signin/`, `/workspace/` (typeahead credential picker + `+ Add missing`, outbound HTTPS webhook + test button, Pro-only key panel), edge-caching `_headers`, and 2-request/day GitHub Actions watermark batch dispatcher (`sniper/dispatch_daily.py`). |
| ✅ Done | **Phase 2C: Stripe Test-Mode 3-Day Trial Checkout & Webhooks** | Stored `STRIPE_SECRET_KEY`, `STRIPE_PRICE_ID_PRO` (`price_1UmKPKFO726CuO9mPlj1nLJK`), and `STRIPE_WEBHOOK_SECRET` in Cloudflare Worker `open-it-tenders-api`. Verified live end-to-end `POST https://openittenders.com/api/trial-signup` generating a Stripe Test-Mode 3-day free trial Checkout session (`cs_test_...`), with `/api/webhooks/stripe` (`HMAC-SHA256`) and `/api/billing/portal` wired into D1 (`users.plan_status` + `payment_events`). |
| ✅ Done | **Phase 3: Cloudflare WAF Edge Rules & Turnstile** | Confirmed **Bot Fight Mode**, **Cloudflare Managed Ruleset**, and **Leaked Credential Check** active on `openittenders.com`; deployed Custom WAF Rule **`Block honeypot and bulk site cloners`** (`HTTP/2 403` verified); deployed `$0` **Cloudflare Turnstile** (`0x4AAAAAAGt_vZ65aOQ3YGRm`) across `/signin/`, `/#access`, and `/contact/` with password-first sign-in and 2-min/3-per-hour recovery cooldown. |

---

## 2. Key Locked Decisions

1. **Brand & Domain:** `Open IT Tenders` (`openittenders.com`) chosen for exact-match SEO without government-only lock-in. All-caps `OPEN IT TENDERS` wordmark paired with the `OIT` structural monogram.
2. **Colour System (60 / 30 / 10):**
   - Retired `#38BDF8` (too bright/cyan); standardized dark-mode Sovereign Teal to **`#2694BC`** matching light-mode **`#0B4F6C`**.
   - Added **Signal Brass `#F59E0B` (dark) / Burnished Ochre `#B45309` (light)** as the 10% complementing action colour.
3. **Preference-Driven Briefs (No Prescriptive Go/No-Go):** Surface objective qualification facts matched to each agency's stated criteria so partners make their own bid decisions.
4. **Strict OpSec Separation:** Zero disclosure of tech stack, hosting, internal schemas, or protocols in any public web page or outbound copy.
5. **Phase 1 Market Lock:** Rich English markets only (`UK`, `IE`, `AU`, `CA`, `EU_EN`) until reaching the validation milestone (`30 agency signups / 2 paid trials`).
6. **Authenticated Subscriber MCP Roadmap:** Expose an authenticated MCP server for paying subscribers once core delivery + hardening is complete (kept strictly behind paid auth and off public marketing copy).

---

## 3. Next Phases (Ordered Queue)

| Phase | Milestone | Scope |
|---|---|---|
| **Next (Phase 4)** | **Authenticated Subscriber MCP Server** | Expose Pro-only `Bearer` MCP endpoints on `https://openittenders.com/api/mcp/*` backed by edge-cached `UnifiedTenderV1` data + subscriber D1 Business Profile & Credentials so paying agencies can query matched tenders and tailored Go/Review/Blocker briefs directly inside their agent harnesses. |
| **Phase 5** | **Stripe Live Mode Flip** | Swap the 3 Cloudflare Worker secrets (`STRIPE_SECRET_KEY`, `STRIPE_PRICE_ID_PRO`, `STRIPE_WEBHOOK_SECRET`) from Test to Live once you finish testing a 4242 test card checkout end-to-end. |
| **Phase 6** | **Phase 2 Market Expansion** | Unlock EU Location + Language clusters (DACH / Benelux / Nordics) after clearing `30 agency signups / 2 paid trials` and founder sign-off. |
