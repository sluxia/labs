# Agents.md — Operating Instructions for AI Agents in `sluxia/labs`

Read this file and [`memory.md`](./memory.md) before starting any task in `sluxia/labs`.

## 1. Mission & Autonomy Model

- `sluxia/labs` is a monorepo for small experimental projects and **end-to-end AI-agent-run businesses**.
- **Agents own execution end-to-end:** market research, data ingestion, normalization, product engineering, QA verification, organic/inbound distribution, and frontline CX.
- **Founder holds exactly two gates (hard boundary):**
  1. **`PAYMENT`** — any outbound spend (domains, hosting, paid APIs, ad budgets, refunds, contractor payouts). Autonomous spend cap is **$0.00**. Every request must include a concrete kill rule.
  2. **`RECRUITMENT`** — hiring human contractors or spawning new specialized agent roles.
- Use [`company-core/governance/ledger.py`](./company-core/governance/ledger.py) and `.github/ISSUE_TEMPLATE/approval_*.md` for all gate requests.

## 2. Non-Negotiable Architecture Rules

1. **Strict Frontend vs. Backend Separation & Zero Tech-Stack Disclosure (OpSec Rule):**
   - **NEVER** divulge the platform's tech stack, hosting/repo infrastructure (`Astro`, `GitHub Pages`, `github.io`, `SQLite`, `Python`, `Node`, `GitHub Actions`), backend architecture or mechanics (`MCP`, `webhooks`, `OCDS`, `CSV`, `JSON`, `APIs`, `PDF extraction`, `pipelines`, `scrapers`, `research agents`, `scoring weights`), internal schema/connector names (`UnifiedTenderV1`, `uk_fts`, `uk_cf`, `eu_ted`, `au_austender`, `ca_canadabuys`), env/secret names, or specific internal tools/harnesses (`Claude Code`, `Cursor`, `Codex`, `Antigravity`) in **any public web page, `dist/` bundle, or outbound/customer-facing copy**.
   - Exposing stack or backend internals makes the platform easy to fingerprint, hijack, or attack. Public copy must speak **strictly in customer outcomes** (curated tenders, structured tender briefs, eligibility checklists, preference-matched daily alerts, private workspace access). Never make prescriptive "Go/No-Go" decisions for the customer; instead surface objective information matched to their stated preferences so they can decide.
   - Public web frontends serve **curated customer-facing teasers and SEO indexes only**. Any copy violation is an **automatic `REJECTED` (1/5)** from `@mgr-reviewer`.
2. **Normalize Before Exporting:**
   - Always design a versioned unified schema (`schema/*.schema.json`) and deterministic normalization layer before wiring frontends, APIs, or MCP servers.
   - Standardize ISO-3166 alpha-2 countries, ISO-639-1 languages, dual-currency EUR normalization, unified category taxonomies, clean word-boundary text truncation, and SHA-256 content hashes.
3. **Deterministic Backbone, Narrow LLM Judgment:**
   - Keep state machines, ingestion, scoring, deduplication, retry caps, and billing rules in deterministic code. Reserve LLMs strictly for unstructured extraction, synthesis, and drafting.
4. **Zero-Portal V1 & Harness-Native Distribution:**
   - Default to **Astro** (zero-JS static output) for speed and SEO.
   - Skip custom login/user portals for V1; use Stripe Checkout + Stripe Customer Portal + automated email/webhook alerts + **MCP servers** for users on agent harnesses.
5. **Phase 1 Market Focus Lock (Anti-Divergence Rule):**
   - **In Scope (Phase 1):** **Rich English markets only** — **UK** (Find a Tender Service + Contracts Finder), **Ireland** (TED IE / eTenders), **Australia** (AusTender), **Canada** (CanadaBuys), and **English-language EU/TED notices (`language == "en"`)**.
   - **Out of Scope until Phase 2:** Do **not** invest agent cycles in US federal (`SAM.gov`) or non-English EU translation/cross-border pitching until Phase 1 hits its validation milestone (`30 agency signups / 2 paid trials`) and the founder explicitly unlocks Phase 2.
   - Keep `UnifiedTenderV1` country (`ISO-3166`) and language (`ISO-639-1`) fields intact so Phase 2 Location + Language EU clusters (DACH / Benelux / Nordics) plug in with zero schema rewrite.

## 3. Research, Product & QA Standards

- **Evidence over hype:** Back business and product recommendations with verified revenue data, customer journeys, clear USPs, upsells, and 14-day kill rules. Do not anchor on the first 1–2 case studies.
- **Inspect real outputs:** Always test connectors and renderers on real live data, not just mocks. Check for substring false positives (use word-boundary regexes) and mid-word text truncation.
- **External HTTP resilience (standard practice):** Never send bare custom bot User-Agents to external public portals. Always load complete, realistic browser HTTP headers (`User-Agent`, `Accept`, `Accept-Language`, etc.), polite pacing/backoff on `429`/`503`, and support optional rotating proxies via env/secret pool (`TENDER_SNIPER_PROXIES`, falling back to direct when unset) so IP throttling can be mitigated immediately without code changes.
- **Visual QA & Preview Sync:** Apply the `gemini-frontend-design` skill for UI work—editorial clarity, high contrast, zero decorative clutter—and visually verify desktop and mobile (`390x844`) layouts before shipping. Whenever a web UI is updated in a remote session, always sync the interactive HTML preview artifact so both versions match in design and public-only data boundaries.
- **Git & Slack thread hygiene:** Work in scoped directories (`company-core/`, `ventures/<name>/`), run unit tests before committing, push to feature branches, and open Pull Requests rather than pushing directly to `main`. Always include `Closes #<issue>` or `Refs #<issue>` in PR descriptions so `.github/workflows/agent-slack-notify.yml` automatically posts threaded status replies (PR opened, approved/changes requested, merged, closed) on the original Slack assignment thread.

## 4. Updating Memory

Whenever the founder gives a correction, architectural constraint, or preference, append a dated entry to [`memory.md`](./memory.md) and update this file if it establishes a standing operating rule.
