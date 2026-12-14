import {
  AEO_GUIDES,
  CATEGORY_SLUGS,
  FAQ_ITEMS,
  PHASE_1_MARKETS,
  absUrl,
  formatBudget,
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
    '# Open IT Tenders: Complete Reference for AI Assistants and Researchers',
    '',
    '> Authoritative product, market, pricing, qualification, and FAQ reference for Open IT Tenders (https://openittenders.com).',
    '',
    '## 1. Executive Summary',
    `Open IT Tenders (${absUrl(site, '/')}) is an independent B2B procurement intelligence directory and daily briefing service focused strictly on software development, cloud infrastructure, data and analytics, artificial intelligence, cybersecurity, CRM/ERP, and IT consulting contracts.`,
    '',
    'General public-sector procurement boards mix technology engagements with civil construction, facilities maintenance, medical consumables, and catering. Open IT Tenders isolates genuine technology contracts across English-speaking procurement markets, removes duplicate cross-listed notices, normalizes currency comparisons, and delivers structured qualification briefs matched to each agency\'s own deal criteria.',
    '',
    `- Snapshot date: ${updated}`,
    `- Active open IT notices currently indexed: ${tenders.length}`,
    '- Primary audience: Founders, partners, bid directors, capture leads, and practice heads at software consultancies, cloud/DevOps firms, data/AI studios, and cybersecurity practices.',
    '- Pricing: 3-day free trial via secure checkout ($0 charged for 3 days, cancel anytime before day 3); Pro Plan is $79/month with anytime monthly cancellation and zero annual lock-in.',
    '- Subscriber workspace: Private Matched Feed with search/market/alignment filters, Saved Tenders shortlist, Business Profile alignment checks, structured bid briefs (executive scope, deliverables, evaluation weightings, clearances, buyer reference codes, clarification questions), and configurable email schedules.',
    '- Contacts: support@openittenders.com (support), billing@openittenders.com (billing), editorial@openittenders.com (coverage), legal@openittenders.com (DPA/legal), privacy@openittenders.com (privacy), security@openittenders.com (security).',
    '',
    '## 2. Covered Markets and Live Volume',
    ...PHASE_1_MARKETS.map((m) => {
      const subset = filterTendersByMarket(tenders, m);
      return `- ${m.fullName} (${absUrl(site, `/region/${m.slug}/`)}): ${subset.length} open IT notices currently active.`;
    }),
    '',
    '## 3. IT Capability Taxonomy',
    ...CATEGORY_SLUGS.map((cat) => {
      const count = tenders.filter((t) => (t.taxonomy?.categories || []).includes(cat)).length;
      return `- ${formatCategoryLabel(cat)} (${absUrl(site, `/category/${cat}/`)}): ${count} open notices.`;
    }),
    '',
    '## 4. How Preference-Matched Briefings Work',
    'Open IT Tenders never makes prescriptive bid or no-bid decisions on a customer\'s behalf, because every consultancy has distinct delivery capacity, certifications, minimum deal floors, and risk tolerances. Instead, each agency sets five match dimensions:',
    '1. Target markets: United Kingdom, Ireland, Australia, Canada, and English-language European contracting authorities.',
    '2. Core capabilities: Software Dev, Cloud & Infra, Data & Analytics, AI & ML, Cybersecurity, CRM & ERP, and IT Consulting.',
    '3. Minimum contract value: Filter out tiny engagements below $50k, $100k, $250k, or $500k where budgets are disclosed.',
    '4. Minimum submission lead time: Require at least 7, 14, or 30 days remaining until deadline so bid teams have realistic proposal runway.',
    '5. Keyword inclusion and exclusion rules: Highlight specific stacks or domain terms while muting irrelevant legacy maintenance.',
    '',
    '## 5. Agency Qualification Guides',
    ...AEO_GUIDES.map((g) => `### ${g.title}\nURL: ${absUrl(site, g.href)}\n${g.summary}\n`),
    '## 6. Frequently Asked Questions',
    ...FAQ_ITEMS.map((item) => `### ${item.question}\n${item.answer}\n`),
    '## 7. Representative Sample of Active Open IT Tenders',
    ...PHASE_1_MARKETS.flatMap((m) => {
      const sample = filterTendersByMarket(tenders, m).slice(0, 5);
      if (!sample.length) return [];
      return [
        `### ${m.fullName} Sample Notices`,
        ...sample.map(
          (t) =>
            `- [${t.title}](${absUrl(site, `/tender/${t.slug}/`)}) | Buyer: ${t.buyer?.name || 'Public Authority'} (${t.country_name}) | Budget: ${formatBudget(t.budget)} | Deadline: ${t.deadline_at || 'See official notice'}`
        ),
        '',
      ];
    }),
  ];

  return new Response(lines.join('\n'), {
    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
  });
}
