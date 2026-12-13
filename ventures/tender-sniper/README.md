# Tender Sniper — Autonomous EU, UK & US Public Tender Intelligence

An end-to-end AI-agent-operated B2B intelligence service that monitors official public procurement APIs, filters for IT, software, cloud, data, and AI contracts, and turns dense multi-language tender notices into **1-page Go/No-Go briefs** and a **free public weekly digest**.

## Customer Journey & Pricing

1. **Inbound Acquisition (Free Public Digest):** Agents publish weekly curated pages (*"Open EU & UK IT/AI Tenders Closing Soon"*) with direct official links and plain-English summaries.
2. **Core Subscription (\$79/mo):** Custom-filtered daily alerts by CPV code, country, budget band, and capability keywords + 1-page Go/No-Go brief per tender.
3. **Pro Upsell (\$249/mo):** Automated compliance checklist, draft RFP response outline, and JSON/webhook feed.
4. **Governance & 14-Day Kill Rule:** Enforced via [`company-core/governance/policy.json`](../../company-core/governance/policy.json). Zero autonomous spend; kill or pivot if `<30` agency signups or `<2` paid trials within 14 days of public launch.

## Official Data Sources

- **EU TED Search API v3** (`https://api.ted.europa.eu/v3/notices/search`) — Free, keyless, official EU procurement portal.
- **UK Contracts Finder OCDS API** (`https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search`) — Free, keyless, official UK Cabinet Office Open Contracting feed.
- **US SAM.gov Opportunities API** (`https://api.sam.gov/opportunities/v2/search`) — Optional official US federal API (automatically enabled when `SAM_API_KEY` is set in the environment).

## Quickstart

```bash
# Run full live pipeline (ingest EU TED + UK Contracts Finder -> score -> generate Markdown & HTML digest)
python3 ventures/tender-sniper/cli.py run --limit 25 --out-dir ventures/tender-sniper/output
```
