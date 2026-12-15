# Open IT Tenders — Inbound Growth & Distribution Tracker

**Live Product:** `https://openittenders.com` (`sluxia/labs` -> `ventures/tender-sniper/`)  
**Created / Last Updated:** 2026-12-15  
**Phase 1 Market Lock:** United Kingdom, Ireland, Australia, Canada, and English-language European institutions (`language == "en"`).  
**Hard Guardrails:**
- **$0.00 autonomous spend cap** (any paid spend requires Founder `PAYMENT` gate + kill rule).
- **Zero cold DMs or unsolicited cold emails** — 100% inbound, search, product-led, social, RSS/community feeds, and partner referrals.
- **Mandatory `my-voice` + `banned.yaml` + Zero Tech-Stack OpSec** on every public page, tool, RSS feed, newsletter, comment, and guide.

---

## 0. Baseline (Completed 2026-12-14)
- [x] Multi-Portal Ingestion & D1 Backend (534 active normalized tenders + 30m gradual enrichment backfill + 1-slot Cloudflare Cron multiplexer)
- [x] Stripe 3-day free trial (`$0` for 3 days -> `$79/mo` Pro Plan) + 6-tab Workspace + Matched Feed inline filters + Saved shortlist
- [x] Autonomous 9:16 Social Video Factory (Single-Tender + 36-Theme Roundup + AI `@mgr-reviewer` 1-retry self-healing -> `#social-ready` -> Make -> Buffer)
- [x] Brand Copy Refresh & Flat Editorial UI + Semantic Tender Breadcrumbs
- [x] Technical SEO Foundation (`Organization` logo, `WebSite`, `BreadcrumbList`, `CollectionPage` + `ItemList`, `SoftwareApplication`, `FAQPage`, `Article`, enriched `GovernmentService`, full Category crawlability, 3-layer `noindex` on `/workspace/` & `/signin/`)

---

## Stage 1 — Search Console, Bing Webmaster & `IndexNow` Wiring (Prerequisite)
- [x] **1.1 Google Search Console (GSC):** Verified `sc-domain:openittenders.com` via Cloudflare DNS and submitted `https://openittenders.com/sitemap-index.xml`
- [x] **1.2 Bing Webmaster Tools (BWT):** Added `https://openittenders.com/` via `msvalidate.01` meta tag and submitted `https://openittenders.com/sitemap-index.xml`
- [x] **1.3 `IndexNow` Automatic Ping:** Static key file `public/7c9e4a2b8f1d406ea5c3b719d8f204e6.txt` + `scripts/ping_indexnow.py` + wired into `.github/workflows/tender-sniper-daily.yml`
- [x] **1.4 Baseline Verification:** Confirmed `IndexNow` `HTTP 200` (`423` URLs), GSC ownership verified + sitemap submitted, BWT verified + sitemap submitted

---

## Stage 2 — Free Interactive "Public Tender Readiness & Turnover Checker" (Item #2)
- [x] **2.1** Build `/tools/readiness-check/` Astro page (flat editorial design, 4-click ungated diagnostic, live counts, disclosed contract pot, certification upside, top 3 live matches)
- [x] **2.2** Wire live public-safe tender index + deterministic turnover & certification alignment logic
- [x] **2.3** Wire 1-click filter handoff (`oit_readiness_prefill`) into `MatchPreferencesForm` on `/#access`
- [x] **2.4** Audit copy against `my-voice` + `banned.yaml`, add `WebApplication` + `FAQPage` + `BreadcrumbList` JSON-LD, add to `CORE_PAGES` / sitemap / `llms.txt` / footer

---

## Stage 3 — Public Teaser RSS Feeds, Weekly `/digest/` Blog & Automated Dev.to Syndication (Item #3)
- [x] **3.1** Build static RSS XML endpoints (`/rss.xml`, `/rss/[slice].xml` for all 5 markets & 12 capabilities) + `/feeds/` Slack/RSS instructions page + per-page `<link rel="alternate">` + `/llms.txt` RSS discovery
- [x] **3.2** Build canonical weekly blog (`/digest/`, `/digest/[slug]/`, `/digest/rss.xml` full-HTML syndication feed for **Dev.to** canonical auto-import), dynamic `<RelatedReading />` component across all guides & digests, `run_weekly_newsletter.py` + unit tests + `.github/workflows/social-weekly-newsletter.yml`
- [x] **3.3** Add Monday `07:45 UTC` dispatch branch to `ventures/tender-sniper/worker/src/index.js` (`scheduled()`, 0 extra cron slots)
- [x] **3.4** Wired official **Dev.to API** (`DEVTO_API_KEY` secret -> `POST https://dev.to/api/articles` with `canonical_url` pointing back to `openittenders.com/digest/YYYY-MM-DD/`) + Indie Hackers live (`indiehackers.com/product/open-it-tenders`) + Product Hunt scheduled `Thu Dec 17` (`producthunt.com/posts/open-it-tenders`)

---

## Stage 4 — Referral & Co-Marketing Kit for Adjacent Gatekeepers (Item #5)
- [x] **4.1** Capture `?ref=` / `?via=` referral attribution (30-day **first-touch** lock) validated against D1 `partners` allowlist + anti-self-referral check (`users.referred_by` + Stripe Checkout & Subscription `metadata[referred_by]`)
- [x] **4.2** Build `/partners/` landing page with editorial hero image (`partners-hero.jpg`) and explicit payout terms (10% recurring = `$7.90/mo` per `$79/mo` Pro subscriber, paid monthly on the 1st via Wise or PayPal after 30-day refund hold, `$50` min threshold with rollover, plus 30-day first-touch `oit_utm` attribution capture)
- [x] **4.3** Build copy-paste Readiness Checker link & HTML badge snippets with 1-click Copy buttons + Turnstile-protected application form
- [x] **4.4** Seeded & verified **505 / 505 (`100%` DNS `MX`-verified)** boutique SME partner gatekeeper leads in D1 `partner_leads` across UK, Australia, Canada, Ireland, and English-speaking EU (`0` non-MX or bounceable domains, `0` mega-corps/universities)
- [x] **4.5** Built D1 `partner_commissions` auto-ledger (`007_partners_and_commissions.sql`), Stripe `invoice.paid` / `charge.refunded` / `charge.dispute.created` webhook handlers, and `/api/internal/partners*` admin routes (`POST /partners`, `GET /partners`, `GET /partners/payout-preview`, `POST /partners/mark-paid`) for founder-approved monthly Wise/PayPal payouts (documented in [`OPERATIONS.md`](./OPERATIONS.md))
- [x] **4.6** Shipped private unindexed Founder Operations Desk (`/ops-desk/`, `PR #129–#132`) with 6 paginated tabs (**Overview** 24h pulse, **Partners**, **Leads**, **Monthly Payouts** with Wise Batch CSV export + Mark Paid, **Subscribers**, **Audit Log**) gated by `ADMIN_EMAILS` + in-app RFC 6238 TOTP 2FA toggle (`008_admin_2fa.sql`)
- [x] **4.7** Shipped 3-Gate Deterministic Round-Robin Partner Lead Finder (`sniper/partner_lead_finder.py` + `lead_source_state.json`, `PR #133–#140`) across 8 verified static EU/UK/AU/CA directories (`~737` links): Gate 1 deterministic ICP/asset hygiene, Gate 2 Cloudflare DoH DNS `MX` check, Gate 3 20-lead batch AI ICP auditor (Tue/Fri `09:15 UTC` dispatch + daily `05:30 UTC` native D1 14-day stale-lead auto-pruner)

---

## Stage 5 — Warm Inbound Community Value-Add Playbook (Item #4)
- [ ] **5.1** Log 3–5 data-backed, `my-voice`-audited replies/week across GovTech, agency, cloud, and MSP communities (zero cold DMs/emails)

---

## Stage 6 — 1,200+ Word Editorial SEO Pillars & Buyer/Capability Hubs (Item #1 — Gradual Cadence)
*Standard: 1,200+ words each, bespoke 16:9 neutral-daylight editorial hero image (plus `Article.image` JSON-LD), live filtered tenders (`>= 3` active), 5 custom FAQs, full `Article` + `FAQPage` + `CollectionPage` + `BreadcrumbList` JSON-LD, deterministic `audit_seo_guides.py` gate.*
*Publishing cadence (Locked 2026-12-15): **Stop bulk article creation after Batch A.** Publish **1–2 articles gradually per week** from the table below rather than writing them all at once.*

| # | Batch | URL Slug | Target Search Intent | Min Words | Live Filter Slice | Status |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Batch A | `/tenders/uk/software-development/` | UK public sector software development tenders | 1,200+ | `UK` × `software-dev` | `[x] Live (1,211w + hero image)` |
| 2 | Batch B | `/tenders/uk/cybersecurity/` | UK government & council cybersecurity tenders | 1,200+ | `UK` × `cybersecurity` | `[ ] Planned (gradual)` |
| 3 | Batch A | `/buyers/uk-nhs-it-tenders/` | NHS software, cloud, data & AI tenders | 1,200+ | `UK` × Buyer `NHS / Health` | `[x] Live (1,210w + hero image)` |
| 4 | Batch A | `/buyers/uk-local-council-it-tenders/` | UK local council software & digital tenders | 1,200+ | `UK` × Buyer `Council / Borough` | `[x] Live (1,206w + hero image)` |
| 5 | Batch B | `/tenders/uk/ai-and-machine-learning/` | UK public sector AI & LLM tenders | 1,200+ | `UK` × `ai-ml` | `[ ] Planned` |
| 6 | Batch B | `/tenders/uk/cloud-infrastructure/` | UK government cloud hosting & migration tenders | 1,200+ | `UK` × `cloud-infra` | `[ ] Planned` |
| 7 | Batch C | `/buyers/uk-university-it-tenders/` | UK university & higher education software tenders | 1,200+ | `UK` × Buyer `University / College` | `[ ] Planned` |
| 8 | Batch C | `/tenders/uk/data-and-analytics/` | UK public sector data platform & BI tenders | 1,200+ | `UK` × `data-analytics` | `[ ] Planned` |
| 9 | Batch C | `/tenders/uk/crm-and-erp/` | UK council & public sector CRM / ERP tenders | 1,200+ | `UK` × `crm-erp` | `[ ] Planned` |
| 10 | Batch D | `/tenders/ireland/software-and-cloud/` | Ireland public sector & eTenders software contracts | 1,200+ | `IE` × `software-dev,cloud-infra` | `[ ] Planned` |
| 11 | Batch D | `/tenders/ireland/cybersecurity-and-it/` | Irish government & semi-state cybersecurity tenders | 1,200+ | `IE` × `cybersecurity,managed-it` | `[ ] Planned` |
| 12 | Batch D | `/buyers/ireland-council-and-university-it-tenders/` | Irish county council, HSE & university IT tenders | 1,200+ | `IE` × Public/Edu/Health | `[ ] Planned` |
| 13 | Batch E | `/tenders/canada/software-development/` | Canadian federal & provincial software RFP tenders | 1,200+ | `CA` × `software-dev` | `[ ] Planned` |
| 14 | Batch E | `/tenders/canada/cloud-and-cybersecurity/` | Canada government cloud & cybersecurity tenders | 1,200+ | `CA` × `cloud-infra,cybersecurity` | `[ ] Planned` |
| 15 | Batch E | `/tenders/canada/ai-and-data-analytics/` | Government of Canada AI & data engineering RFPs | 1,200+ | `CA` × `ai-ml,data-analytics` | `[ ] Planned` |
| 16 | Batch F | `/tenders/australia/software-and-digital/` | Australian government ICT & software tenders | 1,200+ | `AU` × `software-dev,web-mobile-ux` | `[ ] Planned` |
| 17 | Batch F | `/tenders/australia/cloud-and-cybersecurity/` | AusTender & state government cloud / cyber RFTs | 1,200+ | `AU` × `cloud-infra,cybersecurity` | `[ ] Planned` |
| 18 | Batch F | `/buyers/australian-state-government-ict-tenders/` | NSW, Victoria, QLD, ACT & TAS state ICT tenders | 1,200+ | `AU` × State Boards | `[ ] Planned` |
| 19 | Batch G | `/tenders/eu-english/software-and-saas/` | English-language European public SaaS & software tenders | 1,200+ | `EU` × `software-dev` | `[ ] Planned` |
| 20 | Batch G | `/tenders/eu-english/cybersecurity-and-cloud/` | English-language EU institutional cyber & cloud tenders | 1,200+ | `EU` × `cybersecurity,cloud-infra` | `[ ] Planned` |
| 21 | Batch G | `/tenders/eu-english/ai-and-data-platforms/` | European public AI & data space tenders in English | 1,200+ | `EU` × `ai-ml,data-analytics` | `[ ] Planned` |
| 22 | Batch H | `/guides/cyber-essentials-government-it-tenders/` | Bidding on UK IT tenders with Cyber Essentials & ISO 27001 | 1,300+ | `UK` × Security-gated notices | `[ ] Planned` |
| 23 | Batch H | `/guides/sub-threshold-uk-it-tenders-for-smes/` | How SME agencies win £40k–£250k direct public IT contracts | 1,300+ | `UK` × Budget `<= £250k` | `[ ] Planned` |
| 24 | Batch H | `/guides/how-to-price-public-sector-software-bids/` | Pricing public-sector software & cloud tenders (MEAT & day rates) | 1,300+ | All 5 markets (priced notices) | `[ ] Planned` |
