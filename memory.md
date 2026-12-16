# memory.md — Founder Preferences, Decisions & Corrections Log

Persistent project memory for all agents working in `sluxia/labs`. Append new dated entries whenever the founder clarifies a preference or corrects a mistake.

---

## Founder Preferences

- **Operating Model (2026-12-13):** Build businesses run end-to-end by AI agents; the founder **only approves payments and recruitments**.
- **Active Flagship Venture (2026-12-13):** **Tender Sniper** (`ventures/tender-sniper/`) — Public-sector IT, software, cloud & AI tender intelligence for agencies (chosen from the two end-to-end-viable archetypes: *Niche Intelligence Vaults* & *Boring Change-Monitoring SaaS*).
- **Phase 1 Market Focus Lock — DO NOT DIVERGE (2026-12-13):** Focus strictly on **Rich English Markets First**: **UK (Find a Tender + Contracts Finder)**, **Ireland (eTenders / TED IE)**, **Australia (AusTender)**, **Canada (CanadaBuys)**, and **English-language EU/TED tenders (`language == "en"`)**.
  - **Explicitly OUT OF SCOPE for Phase 1:** Do **NOT** build US federal (`SAM.gov` — HigherGov already dominates at $500/yr with API + MCP) and do **NOT** translate/pitch cross-border non-English EU tenders (only 3.8% cross-border EU award rate).
  - **Phase 2 Unlock Condition:** Only expand to **Location + Language** EU clusters (DACH / Benelux / Nordics, targeting domestic agencies in their own language) *after* clearing the Phase 1 validation gate (`30 agency signups / 2 paid trials`) and receiving explicit founder sign-off.
- **V1 Agent Workforce Lock (2026-12-13):** Start lean with **4 specialist agents** (`scout`, `builder`, `growth`, `ops`) + Coordinator. Defer `analyst` (deep PDF compliance matrices / multilingual extraction) and `billing-cx` until Phase 2 / post-revenue.
- **Frontend Stack (2026-12-13):** Use **Astro** (static zero-JS output) for speed and SEO. Use the `gemini-frontend-design` skill for polished editorial UI, with **dark mode as default** plus a light/dark theme toggle.
- **No User Portal for V1 (2026-12-13):** Avoid building custom auth/dashboards before validating revenue; rely on self-serve Stripe Checkout/Portal, email/webhook alerts, and an **MCP server** for harness-native users.
- **Temporary Hosting (2026-12-13):** Use **GitHub Pages** temporarily at $0 for MVP deployment (`.github/workflows/tender-sniper-daily.yml`), with clean migration path to Cloudflare Pages + custom domain later.
- **Design & Preview Workflow (2026-12-13):** Prefer previewing live web UIs directly via the built-in Antigravity browser or interactive HTML artifacts, and **always keep the interactive HTML preview artifact in sync** with the Astro frontend (same editorial design and same public-only data boundary).
- **Local Preview Must Always Match Production Data (2026-12-13):** Before previewing or finishing any local frontend change, always run `python3 ventures/tender-sniper/cli.py run --out-dir ventures/tender-sniper/output` and rebuild Astro (`npm --prefix ventures/tender-sniper/web run build`) so local preview (`http://127.0.0.1:4323/`) displays the exact same live tender count and pages that users see in production—never leave local preview on stale snapshot data or treat refreshing it as optional.
- **Authenticated Subscriber MCP Roadmap (2026-12-13):** Once the core platform, brand kit, hardening, and subscriber delivery pipeline are finished, expose an authenticated MCP server for paying subscribers (our agency/tech audience wants to consume matched tenders directly inside their agent workflows). Keep MCP strictly behind paid subscriber authentication and off public marketing copy per the OpSec rule unless explicitly approved for subscriber onboarding docs.
- **Flat Minimalistic UI — Zero Container-in-Container (2026-12-13):** Never nest bordered cards inside an outer bordered `.sheet` container on web pages or social banners. Place page headings directly on the flat canvas (`--bg`) and use clean single-layer cards or subtle hairline dividers (`border-top: 1px solid var(--border)`).
- **No One-Sided Borders (2026-12-14):** Never use one-sided accent borders (`border-left: 3px solid ...` callout bars) on UI elements — always use either a clean 4-sided border or a full tinted background fill.
- **Authored Editorial & SEO Article Standard (2026-12-15):** Apart from the automated weekly contract digest (`/digest/YYYY-MM-DD/`), every authored editorial article or SEO guide must be at least **1,200 words** of thorough, practitioner-grade analysis (never 3–4 thin paragraphs). Cross-reference navigation (`RelatedReading.astro`) must always be dynamically templated from the live content pool rather than hardcoded per page.
- **Local Preview Before Any Push (2026-12-15):** Always build and preview web changes locally on `http://127.0.0.1:4323/` first, and NEVER commit, push, merge, or deploy to Cloudflare until the founder explicitly inspects and approves the change.
- **Guidance Style (2026-12-13):** Be decisive and guide the founder with concrete, data-backed recommendations—complete with customer journeys, USPs, upsells, and verifiable revenue links (e.g., TrustMRR).

- **Voiceover Brand Pronunciation (2026-12-14):** Always say **`Open I T Tenders dot com`** (with `dot com`) in every spoken social voiceover script, spell out all numbers/currencies/dates as English words, strip underscores and procurement ref codes from spoken titles, hold static 5s on the primary title, and pause on the yellow trial CTA button for the closing upsell.

---

## Corrections & Lessons Learned

### 2026-12-13 — Never Dump Backend Data or Internals into the Public Frontend
- **What went wrong:** The initial Astro build copied the entire normalized `v1` JSON DB into `public/data/v1/` (`active.json`, `by-region/*.json`), linked to it from the nav/footer, and printed internal details (`ventures/tender-sniper/mcp/server.mjs`, `SAM_API_KEY`, `UnifiedTenderV1`, raw connector keys `eu_ted`/`uk_cf`, full score breakdowns) on public customer-facing pages.
- **Rule going forward:** Enforce strict **need-to-know separation**. Public frontends show curated teasers/SEO indexes only. Raw datasets, internal file paths, env/secret names, connector IDs, and proprietary scoring/briefs stay strictly on the backend behind authenticated MCP or paid delivery.

### 2026-12-13 — Normalize Multi-Source Data Before Exporting or Building UI/MCP
- **What went wrong:** Started planning JSON feed exports before defining a unified cross-source schema across EU TED (alpha-3 countries, multilingual dicts, CPV, EUR), UK Contracts Finder (OCDS, GBP), and US SAM.gov (NAICS, USD).
- **Rule going forward:** Always lock the unified schema (`UnifiedTenderV1`) and normalization layer (`sniper/normalize.py`) first so every downstream consumer shares one clean contract.

### 2026-12-13 — Avoid Anchoring / Tunnel Vision on Early Search Results
- **What went wrong:** Initially fixated on only two niches (AEO `llms.txt` fix desk and REScheck permits) and pitched a `$49 llms.txt` bundle that verified market data later proved had near-zero willingness to pay.
- **Rule going forward:** Map the full landscape of business archetypes first, stress-test **Sourcing → Delivery → CX** end-to-end, and verify willingness-to-pay against real Stripe/TrustMRR revenue data before recommending a direction.

### 2026-12-13 — Always Inspect Live Output for Substring & Truncation Bugs
- **What went wrong:** Substring matching allowed `"ai"` to match inside `"maintenance"` (pulling in non-IT tenders), and fixed-character slicing cut summaries mid-word.
- **Rule going forward:** Always use word-boundary regexes (`\b`) for keyword filters and word-boundary truncation in `clean_text()`, and verify real live API outputs before opening a PR.

### 2026-12-13 — Never Divulge Tech Stack or Backend Internals in Any Public or Outbound Copy (OpSec)
- **What went wrong:** Public Astro web copy and outreach draft packs mentioned backend/technical details (`MCP`, `webhooks`, `Claude Code / Cursor / Codex / Antigravity`, `PDF requirement extraction`, `scoring rationale`, `"Tender Sniper's research agent"`, and `sluxia.github.io/labs`). Exposing tech stack and backend mechanics makes the platform easy to fingerprint, attack, or hijack.
- **Rule going forward:** Zero tech-stack or backend disclosure in ANY public web page or customer/outbound copy. Never mention hosting, repos (`github.io`), protocols (`MCP`, `webhooks`, `APIs`), extraction/scoring mechanics, or internal agent architecture. Describe **customer outcomes only** (daily alerts, structured tender briefs, eligibility checklists, preference-matched shortlists, private workspace access). `@mgr-reviewer` must automatically **REJECT** any PR containing stack/backend copy leaks.

### 2026-12-13 — Replace Prescriptive "Go/No-Go" With Preference-Driven Tender Briefs
- **Founder insight:** We should NOT make the Go/No-Go decision for the customer's business. Every agency has different capacity, certifications, deal-size floors, and risk appetite.
- **Rule going forward:** Provide objective, decision-ready **Tender Briefs** (scope, budget, timeline, requirements, buyer context, notable considerations) and let the customer set their own **Match Preferences** (target markets, capabilities/categories, budget range, minimum lead time, must-have & exclude keywords). Rank and display opportunities against *their* stated criteria so *they* decide what to pursue. Retire prescriptive "Go/No-Go" framing across web UI, signup flow, briefs, and outreach copy.

### 2026-12-13 — Always Reply on the Original Slack Thread for Task Status Updates
- **Founder correction:** Tasks assigned in Slack had no threaded replies confirming when work started, opened a PR, was approved/rejected, or was completed — making it hard to see where things stand by looking at a thread.
- **Rule going forward:** Every task assignment, PR submission, review verdict (`APPROVED` / `CHANGES_REQUESTED`), merge, and closure MUST post a **threaded reply** on the original Slack post (automated via `.github/workflows/agent-slack-notify.yml` using `<!-- slack-thread:CH:TS -->` markers + `Closes #<issue>` / `Refs #<issue>` in every PR description). Always link PRs to their Issue so the full lifecycle stays in one thread.

### 2026-12-13 — Multi-Portal Resilience (Min 5 Per Market), 1 File Per Domain & Cross-Portal Deduplication
- **Founder rule:** Never rely on a single procurement source per market. Every covered market must have at least **5 independent portal sources**, with **each domain isolated in its own file** under `sniper/portals/<market>/<domain>.py` (sharing `sniper/platforms/` helpers only when the portal engine is 100% identical) so terminating or disabling any broken portal is a single-line/single-file change. All HTTP requests must go through the standardized `sniper/http_client.py` (rotating full browser headers, gzip decompression, retry/backoff, optional `TENDER_SNIPER_PROXIES`), every run must pass through deterministic cross-portal deduplication (`sniper/dedup.py`), and failing/degraded portals must be logged and flagged (`sniper/health.py`) while remaining portals keep the market live.

### 2026-12-13 — Standardize Full Browser HTTP Headers & Proxy-Rotation Readiness for External Requests

- **Founder rule:** Never send bare custom bot User-Agents (like `SluxiaTenderSniper/0.1`) to external portals — AusTender and CanadaBuys both returned `HTTP 403` solely because of the bot User-Agent, while returning `HTTP 200` immediately with standard browser headers.
- **Rule going forward:** Every external HTTP request must send a complete, realistic browser header profile (`User-Agent`, `Accept`, `Accept-Language`, `Cache-Control`, `Sec-Fetch-*` where appropriate) plus polite pacing and retry/backoff on `429`/`503`. Build clean optional rotating-proxy support (via env/secret pool, e.g. `TENDER_SNIPER_PROXIES`, defaulting to direct when unset) so if a GitHub Actions IP is ever throttled or blocked, proxy rotation activates with zero code changes (any paid proxy service still requires a Founder `PAYMENT` gate).

### 2026-12-15 — Permanent Build-Time Live D1 Snapshot Sync (`prebuild`) for Cloudflare Pages
- **What went wrong:** Pushing non-data commits to `main` triggered Cloudflare Pages' automatic GitHub build against git's committed `output/data/v1/active.json` (`2026-12-13`), reverting the live site's tender count and date; and the initial `/api/public/active-snapshot` response omitted `days_remaining` and saved `score = 0` instead of `fit_score`.
- **Rule going forward:** Keep `prebuild` (`web/scripts/sync-live-snapshot.mjs` -> `GET /api/public/active-snapshot`) wired into `web/package.json` with a `< 6h` local freshness guard, dynamic UTC `days_remaining`, expired (`days_remaining < 0`) and foreign-titled EU filtering, and `fit_score` preservation so every local, CI, and Cloudflare Pages build compiles fresh live D1 tenders with zero subscriber `analysis_json` leakage.

### 2026-12-15 — 3-Gate Partner Lead Discovery (Zero AI Discovery + Mandatory DNS `MX` Verification)
- **Founder rule:** Never use LLMs to search or invent partner leads, never allow bounceable emails into D1 `partner_leads`, enforce a strict 2-email outreach cap with automatic 14-day stale-lead deletion, and rotate gently across official directories without hammering a single site.
- **Rule going forward:** `sniper/partner_lead_finder.py` runs strictly via git-backed round-robin cursor state (`output/partner-leads/lead_source_state.json`), pre-skipping domains already in D1 (`GET /api/internal/leads/domains`) and passing every candidate through three gates before D1 insert: (1) deterministic ICP/mega-corp/university/asset filtering, (2) Cloudflare DoH DNS `MX` mail-server verification, and (3) a `<= 20`-lead batch AI ICP & irregularity audit using the comma-separated `GEMINI_*` / `GROQ_*` CSV slot rotator (`400`/`401`/`403`/`404`/`429` circuit breaker, zero hardcoded model names).

### 2026-12-15 — Use Connected Chrome (`tools.browse`) for Logged-In Project Accounts & Isolate Outreach on `connect.openittenders.com`
- **Founder correction:** Always use the connected Chrome `tools.browse` browser (`keepVisible: true`) — where Resend, Cloudflare, Stripe, GSC, and project dashboards are signed in — rather than opening the blank embedded `tools.browser` pane when operating external web accounts.
- **Outreach subdomain isolation:** Partner outreach sends and receives strictly via **`robert.m@connect.openittenders.com`** (`connect.openittenders.com` on Resend `eu-west-1`, DKIM + SPF + Inbound `MX` + `_dmarc` verified), never via `maria@mail.openittenders.com` (`mail.openittenders.com`), so outreach sender reputation stays completely isolated from subscriber transactional/digest delivery.
- **Partner commission rate & 2-email format (Locked 2026-12-15):** Partner commission is locked at **`10%` recurring (`$7.90/month` on `$79/month` Pro Plan)** after a 30-day refund hold (`$50` min Wise/PayPal payout floor). Outreach Email 1 uses **2 substantive plain-text paragraphs** (personalized grounding + product value in Paragraph 1, clear `10%` commercial value + free Readiness Checker + direct UTM-tagged `<a href="https://openittenders.com/partners/?utm_source=partner_outreach&utm_medium=email&utm_campaign=email_1">partner program</a>` link + workspace access offer in Paragraph 2); Email 2 (final follow-up) uses a direct UTM-tagged Readiness Checker link (`https://openittenders.com/tools/readiness-check/?utm_source=partner_outreach&utm_medium=email&utm_campaign=email_2`) so prospects get 1-click utility + full `email_2` UTM tracking without hitting Google AI Overview entity-cache lag.

### 2026-12-16 — Authenticated `/workspace/` & `/ops-desk/` Views Cannot Be Signed Into on `127.0.0.1` (Cloudflare Turnstile + `HttpOnly` Cookie Scope)
- **Founder correction:** Cloudflare Turnstile hostname enforcement and `openittenders.com` `HttpOnly` session cookies block logging in on `http://127.0.0.1:4323/`.
- **Rule going forward:** Never tell the founder to inspect logged-in `/workspace/` or `/ops-desk/` changes on `127.0.0.1:4323/`. For authenticated screens, either render a pre-authenticated mockup preview/screenshot in `ventures/tender-sniper/tests/` for visual review before pushing, or deploy straight to `https://openittenders.com` once approved. Always render API tokens in a structured table/ledger (`X / 5` active count, Name, masked prefix, Created, Last used, per-row Revoke), show quotas in dedicated metric blocks, and keep multi-client setup configs inside a collapsed-by-default `<details>` accordion.






