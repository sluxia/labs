# Company Core — Autonomous Operating System

`company-core/` is the shared deterministic control plane for all autonomous ventures inside `sluxia/labs`.

## Operating Model

- **AI Agents run execution end-to-end:** data ingestion, product builds, quality verification, organic/inbound distribution, and frontline CX.
- **Human Founder holds exactly two gates:**
  1. **`PAYMENT` approvals** — any outbound spend (domains, hosting, APIs, paid acquisition, refunds, contractor payouts).
  2. **`RECRUITMENT` approvals** — hiring human contractors or spawning new specialized autonomous agent roles.

## Agent Roster

| Role | Responsibility | Autonomy Boundary |
| :--- | :--- | :--- |
| **Orchestrator (CEO)** | Prioritizes roadmap, enforces 14-day kill rules, routes tasks | Cannot spend money or add roles without Founder Gate |
| **Data & Ingestion Agent** | Runs deterministic official API connectors (EU TED, UK Contracts Finder, SAM.gov) | Read-only public APIs + local SQLite writes |
| **Brief & QA Verifier** | Generates 1-page Go/No-Go briefs with mandatory source citations and schema validation | Blocks any output missing source URL or deadline |
| **Distribution Agent** | Publishes free public SEO/digest pages and weekly curated summaries | Must disclose AI authorship in any outbound message |
| **CX Support Agent** | Self-serve onboarding, filter adjustments, and billing-portal guidance | Zero autonomous refund authority (routes to `PAYMENT` gate) |

## Using the Governance Ledger CLI

```bash
# Record a payment approval request (and optionally open a GitHub Issue)
python3 company-core/governance/ledger.py request \
  --type PAYMENT \
  --venture tender-sniper \
  --agent orchestrator \
  --title "Register tendersniper.eu domain" \
  --amount 12.00 \
  --vendor "Cloudflare Registrar" \
  --kill-rule "Do not renew if <30 signups in 14 days"

# List pending founder approvals and ledger summary
python3 company-core/governance/ledger.py status
```
