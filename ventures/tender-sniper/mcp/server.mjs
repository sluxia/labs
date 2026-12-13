#!/usr/bin/env node
/**
 * Tender Sniper Free-Tier MCP Server (stdio)
 *
 * Reads the normalized UnifiedTenderV1 static JSON DB from either:
 *   1. Remote URL via TENDER_SNIPER_DATA_URL (e.g. GitHub Pages / Raw CDN), or
 *   2. Local repo export at ../output/data/v1/
 */

import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { z } from 'zod';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const LOCAL_DATA_DIR = path.resolve(__dirname, '../output/data/v1');
const REMOTE_BASE_URL = (process.env.TENDER_SNIPER_DATA_URL || '').replace(/\/$/, '');

const PHASE1_REGIONS = ['UK', 'EU', 'AU', 'CA'];

async function loadJson(relPath, { fallback } = {}) {
  if (REMOTE_BASE_URL) {
    const res = await fetch(`${REMOTE_BASE_URL}/${relPath}`, {
      headers: { Accept: 'application/json', 'User-Agent': 'TenderSniperMCP/0.1' },
    });
    if (res.status === 404 && fallback !== undefined) {
      return fallback;
    }
    if (!res.ok) {
      throw new Error(`Failed to fetch ${relPath}: HTTP ${res.status}`);
    }
    return res.json();
  }
  const fullPath = path.join(LOCAL_DATA_DIR, relPath);
  try {
    const raw = await fs.readFile(fullPath, 'utf-8');
    return JSON.parse(raw);
  } catch (err) {
    if (err?.code === 'ENOENT' && fallback !== undefined) {
      return fallback;
    }
    throw err;
  }
}

async function loadTenders(region) {
  if (region) {
    return loadJson(`by-region/${region.toLowerCase()}.json`, { fallback: [] });
  }
  return loadJson('active.json', { fallback: [] });
}

const server = new McpServer({
  name: 'tender-sniper',
  version: '0.1.0',
});

server.tool(
  'get_manifest',
  'Return Tender Sniper v1 JSON DB metadata: schema version, last update time, active counts by Phase 1 region (uk/eu/au/ca) and category.',
  {},
  async () => {
    const manifest = await loadJson('manifest.json');
    return {
      content: [{ type: 'text', text: JSON.stringify(manifest, null, 2) }],
    };
  },
);

server.tool(
  'search_tenders',
  'Search active normalized Phase 1 (UK, EU, AU, CA) IT/Software/AI public tenders by region, ISO-2 country code, category, EUR budget range, keyword, or minimum fit score.',
  {
    region: z.enum(PHASE1_REGIONS).optional().describe('Phase 1 region filter: UK, EU, AU, or CA'),
    country_code: z.string().length(2).optional().describe('ISO-3166 alpha-2 country code, e.g. GB, IE, AU, CA'),
    category: z
      .enum(['ai-ml', 'software-dev', 'cloud-infra', 'crm-erp', 'data-analytics', 'cybersecurity', 'it-consulting'])
      .optional()
      .describe('Unified IT category slug'),
    query: z.string().optional().describe('Case-insensitive keyword search across title, buyer, and summary'),
    min_budget_eur: z.number().nonnegative().optional().describe('Minimum EUR-normalized budget'),
    max_budget_eur: z.number().nonnegative().optional().describe('Maximum EUR-normalized budget'),
    min_score: z.number().int().min(0).max(100).default(40).describe('Minimum agency fit score (0-100)'),
    limit: z.number().int().min(1).max(50).default(10).describe('Maximum results to return (1-50)'),
  },
  async ({ region, country_code, category, query, min_budget_eur, max_budget_eur, min_score, limit }) => {
    let tenders = await loadTenders(region);
    const q = query ? query.toLowerCase().trim() : '';
    const cc = country_code ? country_code.toUpperCase() : '';

    tenders = tenders.filter((t) => {
      if (t.fit_score < min_score) return false;
      if (region && t.region !== region) return false;
      if (cc && t.country_code?.toUpperCase() !== cc) return false;
      if (category && !(t.taxonomy?.categories || []).includes(category)) return false;
      if (min_budget_eur != null && (t.budget?.amount_eur == null || t.budget.amount_eur < min_budget_eur)) {
        return false;
      }
      if (max_budget_eur != null && (t.budget?.amount_eur == null || t.budget.amount_eur > max_budget_eur)) {
        return false;
      }
      if (q) {
        const hay = `${t.title} ${t.buyer?.name || ''} ${t.summary}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const sliced = tenders.slice(0, limit).map((t) => ({
      uid: t.uid,
      slug: t.slug,
      fit_score: t.fit_score,
      verdict: t.verdict,
      region: t.region,
      country_code: t.country_code,
      country_name: t.country_name,
      buyer: t.buyer?.name,
      title: t.title,
      budget: t.budget,
      deadline_at: t.deadline_at,
      days_remaining: t.days_remaining,
      categories: t.taxonomy?.categories,
      portal_url: t.portal_url,
    }));

    return {
      content: [
        {
          type: 'text',
          text: JSON.stringify({ total_matched: tenders.length, returned: sliced.length, tenders: sliced }, null, 2),
        },
      ],
    };
  },
);

server.tool(
  'get_tender_brief',
  'Fetch the full normalized 1-page Go/No-Go brief for a specific tender by uid (e.g. uk_cf:...) or slug.',
  {
    identifier: z.string().min(2).describe('Tender uid or URL slug'),
  },
  async ({ identifier }) => {
    const tenders = await loadJson('active.json', { fallback: [] });
    const match = tenders.find((t) => t.uid === identifier || t.slug === identifier);
    if (!match) {
      return {
        isError: true,
        content: [{ type: 'text', text: `Tender not found for identifier: ${identifier}` }],
      };
    }
    return {
      content: [{ type: 'text', text: JSON.stringify(match, null, 2) }],
    };
  },
);

server.tool(
  'list_closing_soon',
  'List active Phase 1 (UK, EU, AU, CA) tenders closing within max_days (default 14 days), optionally filtered by region or ISO-2 country_code, sorted by fit_score descending.',
  {
    max_days: z.number().int().min(1).max(90).default(14).describe('Maximum days remaining until deadline (1-90)'),
    region: z.enum(PHASE1_REGIONS).optional().describe('Phase 1 region filter: UK, EU, AU, or CA'),
    country_code: z.string().length(2).optional().describe('ISO-3166 alpha-2 country code, e.g. GB, IE, AU, CA'),
    limit: z.number().int().min(1).max(30).default(10).describe('Maximum results to return (1-30)'),
  },
  async ({ max_days, region, country_code, limit }) => {
    const tenders = await loadTenders(region);
    const cc = country_code ? country_code.toUpperCase() : '';
    const filtered = tenders
      .filter((t) => {
        if (region && t.region !== region) return false;
        if (cc && t.country_code?.toUpperCase() !== cc) return false;
        return t.days_remaining != null && t.days_remaining >= 0 && t.days_remaining <= max_days;
      })
      .slice(0, limit);

    return {
      content: [
        {
          type: 'text',
          text: JSON.stringify({ max_days, count: filtered.length, tenders: filtered }, null, 2),
        },
      ],
    };
  },
);

const transport = new StdioServerTransport();
await server.connect(transport);
