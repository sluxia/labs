import {
  AEO_GUIDES,
  CATEGORY_SLUGS,
  LEGAL_PAGES,
  PHASE_1_MARKETS,
  absUrl,
  formatCategoryLabel,
  isoDateOnly,
  loadActiveTenders,
  loadManifest,
} from '../lib/discovery.js';
import { filterTendersByMarket } from '../lib/tenders.js';

export function GET({ site }) {
  const manifest = loadManifest();
  const tenders = loadActiveTenders();
  const updated = isoDateOnly(manifest.generated_at);

  const lines = [
    '# Open IT Tenders',
    '',
    '> Daily software, cloud, data, cybersecurity, CRM/ERP, and AI procurement intelligence across English-speaking markets (United Kingdom, Ireland, Australia, Canada, and English-language European institutions).',
    '',
    `Open IT Tenders (${absUrl(site, '/')}) consolidates fragmented technology procurement portals into one deduplicated daily directory and delivers structured qualification briefs matched to each agency's stated preferences (target markets, IT capabilities, minimum contract value, minimum lead time, and keyword filters).`,
    '',
    `- Updated: ${updated}`,
    `- Active open IT tenders indexed today: ${tenders.length}`,
    '- Trial and pricing: 3-day free trial via secure checkout ($0 charged for 3 days, cancel anytime before day 3), then $79/month Pro Plan with anytime monthly cancellation.',
    '- Subscriber workspace: Matched tender feed with inline filters, Saved shortlist, Business Profile alignment checks (turnover, jurisdiction, certifications), structured bid briefs, and flexible email alert schedules.',
    '- Contacts: support@openittenders.com (support), editorial@openittenders.com (coverage), billing@openittenders.com (billing), legal@openittenders.com (DPA/legal), privacy@openittenders.com (privacy), security@openittenders.com (security).',
    '',
    '## Core Directory & Product',
    `- [All Open IT Tenders](${absUrl(site, '/')}): Filter active software, cloud, data, cybersecurity, and AI tenders by market, capability, budget, and lead time.`,
    `- [AI Workspace & MCP Integration](${absUrl(site, '/mcp/')}): Connect OpenCode, Claude Code, Claude Desktop, Cursor, Codex, and VS Code directly to your matched shortlist and structured bid briefs on the Pro Plan.`,
    `- [Public IT Tender Readiness Checker](${absUrl(site, '/tools/readiness-check/')}): Free multi-market certification, turnover, and framework readiness check for IT agencies.`,
    `- [How Preference-Matched Briefings Work](${absUrl(site, '/how-matching-works/')}): How multi-market consolidation, deduplication, and custom agency match criteria work.`,
    `- [Frequently Asked Questions](${absUrl(site, '/faq/')}): Direct answers on coverage, budgets, trial access, SME eligibility, and daily digests.`,
    `- [About Open IT Tenders](${absUrl(site, '/about/')}): Editorial standards and market focus.`,
    `- [Contact](${absUrl(site, '/contact/')}): Support, coverage inquiries, and enterprise DPA requests.`,
    `- [Extended AI Knowledge Base](${absUrl(site, '/llms-full.txt')}): Complete market guides, qualification checklist criteria, and full Q&A reference.`,
    '',
    '## Procurement Markets Covered',
    ...PHASE_1_MARKETS.map((m) => {
      const count = filterTendersByMarket(tenders, m).length;
      return `- [${m.fullName} IT Tenders](${absUrl(site, `/region/${m.slug}/`)}): ${count} active technology notices.`;
    }),
    '',
    '## IT Capability Categories',
    ...CATEGORY_SLUGS.map((cat) => {
      const count = tenders.filter((t) => (t.taxonomy?.categories || []).includes(cat)).length;
      return `- [${formatCategoryLabel(cat)} Tenders](${absUrl(site, `/category/${cat}/`)}): ${count} active notices.`;
    }),
    '',
    '## Agency Qualification Guides',
    ...AEO_GUIDES.map((g) => `- [${g.title}](${absUrl(site, g.href)}): ${g.summary}`),
    '',
    '## Public RSS Feeds (Slack, Teams & Readers)',
    `- [All RSS Feeds Directory](${absUrl(site, '/feeds/')})`,
    `- [Weekly Digest Full-Text Syndication RSS](${absUrl(site, '/digest/rss.xml')})`,
    `- [All 5 English Markets RSS](${absUrl(site, '/rss.xml')})`,
    ...PHASE_1_MARKETS.map((m) => `- [${m.fullName} IT Tenders RSS](${absUrl(site, `/rss/${m.slug}.xml`)})`),
    ...CATEGORY_SLUGS.map((cat) => `- [${formatCategoryLabel(cat)} RSS](${absUrl(site, `/rss/${cat}.xml`)})`),
    '',
    '## Legal & Compliance',
    ...LEGAL_PAGES.map((l) => `- [${l.label}](${absUrl(site, l.href)})`),
    '',
  ];

  return new Response(lines.join('\n'), {
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
  });
}
