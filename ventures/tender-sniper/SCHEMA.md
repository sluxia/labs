# Tender Sniper — Unified Data Model & Static JSON DB (`v1`)

Every procurement source (`EU_TED`, `UK_CF`, `US_SAM`, and future national portals) is normalized into a single deterministic contract (`schema_version: "1.0"`) before persistence or export.

## Why Normalize First

| Raw Source Quirk | Unified `v1` Normalization |
| :--- | :--- |
| EU TED uses ISO-3166 alpha-3 (`FRA`, `DEU`, `ROU`), UK uses `GBR`, US uses `USA` | Normalized `country_code` (ISO-3166 alpha-2: `FR`, `DE`, `RO`, `GB`, `US`), `country_name`, and `region` (`EU` \| `UK` \| `US`) |
| EU TED returns 3-letter language keys (`eng`, `fra`, `ces`) | Normalized ISO-639-1 `language` (`en`, `fr`, `cs`, `und`) |
| Mixed currencies (`EUR`, `GBP`, `USD`, `CZK`, `PLN`, `SEK`) | Preserves original `budget.amount` + `budget.currency` AND computes `budget.amount_eur` + `budget.band` (`micro`, `sme`, `mid`, `enterprise`, `undisclosed`) |
| EU/UK use CPV codes (`72*`, `48*`); US SAM uses NAICS (`541511`, `541512`) | Unified `taxonomy.categories` (`ai-ml`, `software-dev`, `cloud-infra`, `crm-erp`, `data-analytics`, `cybersecurity`, `it-consulting`) while preserving raw `cpv_codes` and `naics_codes` |
| Raw HTML entities (`&#8217;`) and `\r\n` line breaks in summaries | Unescaped, whitespace-normalized plain text + deterministic SEO `slug` + SHA-256 `content_hash` for change detection |

## Partitioned Static JSON DB Layout (GitHub / Astro / MCP)

```text
output/data/v1/
├── manifest.json            # Schema version, build timestamp, counts by region & category, FX reference table
├── active.json              # All active normalized tenders (sorted by fit_score DESC, deadline ASC)
├── by-region/
│   ├── eu.json
│   ├── uk.json
│   └── us.json
└── by-category/
    ├── ai-ml.json
    ├── software-dev.json
    ├── cloud-infra.json
    ├── crm-erp.json
    ├── data-analytics.json
    ├── cybersecurity.json
    └── it-consulting.json
```

- **Astro** reads `manifest.json`, `active.json`, and `by-region/` / `by-category/` at build time to generate zero-JS static SEO pages.
- **Free MCP Server** fetches `manifest.json` + `active.json` directly from GitHub Raw / Pages CDN with zero database hosting cost.
- **Private Subscriber State** (emails, Stripe IDs, API keys, custom filters) is **never** stored in this JSON DB.
