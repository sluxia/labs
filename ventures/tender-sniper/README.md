# Open IT Tenders (`openittenders.com`)

Open IT Tenders monitors official public-sector procurement portals across the United Kingdom, Ireland, Australia, Canada, and English-language European Union institutions, filters strictly for software, cloud, cybersecurity, data, and AI contracts, and delivers preference-matched daily briefings and structured bid briefs to agencies.

## Documentation Map

| Document | Scope |
|---|---|
| [`OPERATIONS.md`](./OPERATIONS.md) | Master operating manual: infrastructure topology, 7-job `*/15 * * * *` Cloudflare Cron multiplexer, 17-table D1 schema reference, secrets/variables inventory, `prebuild` live D1 sync, 3-gate partner lead pipeline, `/ops-desk/` security, and step-by-step founder runbooks. |
| [`TRACKER.md`](./TRACKER.md) | Completed engineering milestones, locked product/brand decisions, and ordered roadmap phases. |
| [`distribution.md`](./distribution.md) | Inbound SEO, free Readiness Checker tool, RSS/Dev.to syndication, partner referral program, and 1,200+ word editorial content tracker. |
| [`SCHEMA.md`](./SCHEMA.md) | Versioned normalized tender record contract (`schema/unified-tender-v1.schema.json`) and taxonomy definitions. |

## Product and Commercial Structure

1. **Public Discovery (`https://openittenders.com`):** Searchable index of open English-language IT tenders, regional and buyer capability guides, 18 RSS feeds (`/feeds/`), weekly digests (`/digest/`), and the ungated Public Tender Readiness and Turnover Checker (`/tools/readiness-check/`).
2. **Pro Plan (`$79/month` with 3-day free trial):** Daily preference-matched email digests from Maria, signed HTTPS webhook delivery, saved agency Business Profile and 122+ certification/framework matching, cross-device tender shortlists, and deep bid briefs inside `/workspace/`.
3. **Partner Referral Program (`/partners/`):** 30% recurring revenue share (`$23.70/month` per active Pro subscriber) for approved public-sector bid writers, Cyber Essentials / ISO 27001 / IRAP / SOC 2 assessors, and fractional CTOs, paid monthly on the 1st via Wise or PayPal after a 30-day refund hold (`$50` minimum payout threshold).
4. **Governance Boundaries:** Enforced via [`company-core/governance/policy.json`](../../company-core/governance/policy.json). Autonomous spend cap is `$0.00`; outbound spend, monthly partner payouts, and new roles require explicit founder approval.

## Repository Layout

- `sniper/`: Python ingestion engine containing 26 per-domain portal connectors (`sniper/portals/<market>/<domain>.py`), shared browser HTTP client (`http_client.py`), 3-tier cross-portal deduplicator (`dedup.py`), precision refiner (`llm_refiner.py`), multi-credential CSV deep enricher (`deep_enricher.py`, `backfill_enrich.py`), daily subscriber dispatcher (`dispatch_daily.py`), and 3-gate partner lead scraper (`partner_lead_finder.py`).
- `web/`: Astro static frontend deployed to Cloudflare Pages (`open-it-tenders`), with `scripts/sync-live-snapshot.mjs` running on `prebuild` to pull live public-safe tenders from D1 before compilation.
- `worker/`: Same-origin Cloudflare Worker (`open-it-tenders-api` on `openittenders.com/api/*`), D1 SQL schema and migrations (`002` through `009`), Stripe webhooks, `/ops-desk/` admin APIs, and the `*/15 * * * *` Cron multiplexer.
- `social/`: Automated 9:16 vertical reel renderer (single-tender and 36-theme roundup reels), platform-native caption generator, weekly digest publisher, and `@mgr-reviewer` QA gate.
- `brand-kit/`: `OIT` structural monogram SVGs, wordmarks, favicons, colour specifications (`60/30/10`), and brand guidelines.
- `tests/`: Python (`pytest`) and Worker (`node --test`) unit and integration test suites.

## Local Development and Verification

Run Worker and Python test suites:

```bash
node --test ventures/tender-sniper/worker/tests/worker.test.mjs
PYTHONPATH=ventures/tender-sniper pytest ventures/tender-sniper/tests/
```

Build and preview the static web app locally on `http://127.0.0.1:4323/` before proposing any frontend deployment:

```bash
npm --prefix ventures/tender-sniper/web run build
npm --prefix ventures/tender-sniper/web run preview -- --host 127.0.0.1 --port 4323
```
