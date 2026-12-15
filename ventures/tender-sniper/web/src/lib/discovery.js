import {
  PHASE_1_MARKETS,
  formatBudget,
  formatCategoryLabel,
  loadActiveTenders,
  loadManifest,
} from './tenders.js';
import { loadWeeklyDigests } from './digests.js';

export const CATEGORY_SLUGS = [
  'software-dev',
  'web-mobile-ux',
  'cloud-infra',
  'managed-it',
  'networking-telecom',
  'data-analytics',
  'ai-ml',
  'cybersecurity',
  'crm-erp',
  'gis-iot',
  'hardware-infra',
  'it-consulting',
];

export const AEO_GUIDES = [
  {
    slug: 'how-software-agencies-find-it-tenders',
    href: '/guides/how-software-agencies-find-it-tenders/',
    title: 'How Software, Cloud, and AI Agencies Find and Qualify Public IT Tenders',
    summary:
      'A practical qualification framework for software consultancies, cloud practices, and AI agencies evaluating public and institutional technology tenders across English-speaking markets.',
  },
  {
    slug: 'uk-it-tenders-guide',
    href: '/guides/uk-it-tenders-guide/',
    title: 'UK Software, Cloud, and AI Tenders: Agency Qualification Guide',
    summary:
      'How digital and software agencies triage high-value and sub-threshold UK technology procurement notices across central departments, NHS trusts, universities, and local councils.',
  },
  {
    slug: 'canada-and-australia-it-tenders-guide',
    href: '/guides/canada-and-australia-it-tenders-guide/',
    title: 'Canada and Australia IT Tenders: Practical Guide for Software and Cloud Agencies',
    summary:
      'Procurement structures, panel vs. open solicitation rules, security clearance signals, and budget benchmarks across Canadian federal/provincial and Australian federal/state ICT buyers.',
  },
  {
    slug: 'ireland-and-eu-english-it-tenders-guide',
    href: '/guides/ireland-and-eu-english-it-tenders-guide/',
    title: 'Ireland and English-Language European IT Tenders: Agency Briefing Guide',
    summary:
      'How English-speaking technology agencies evaluate Irish public-sector frameworks and English-language European institutional software, data, cybersecurity, and cloud tenders.',
  },
  {
    slug: 'uk-software-development-tenders',
    href: '/tenders/uk/software-development/',
    title: 'UK Public-Sector Software Development Tenders',
    summary:
      'Live UK government, NHS, university, and council software development tenders paired with a practical guide to GDS delivery, WCAG 2.2 AA, Cyber Essentials, and bid scoring.',
  },
  {
    slug: 'uk-local-council-it-tenders',
    href: '/buyers/uk-local-council-it-tenders/',
    title: 'UK Local Council IT and Software Tenders',
    summary:
      'Live UK county, borough, and combined authority IT contracts with guidance on sub-threshold awards, regional council portals, and National TOMs Social Value scoring.',
  },
  {
    slug: 'uk-nhs-it-tenders',
    href: '/buyers/uk-nhs-it-tenders/',
    title: 'UK NHS and Public Health IT Tenders',
    summary:
      'Live UK NHS trust and Integrated Care Board software, cloud, cybersecurity, and AI tenders with practical guidance on Atamis, DTAC, DSPT, and DCB0129 compliance.',
  },
];

export const CORE_PAGES = [
  { href: '/', label: 'Open IT Tenders Directory', priority: '1.0', changefreq: 'daily' },
  { href: '/mcp/', label: 'AI Workspace and MCP Integration', priority: '0.9', changefreq: 'weekly' },
  { href: '/tools/readiness-check/', label: 'Public IT Tender Readiness Checker', priority: '0.9', changefreq: 'daily' },
  { href: '/digest/', label: 'Weekly Public IT Tenders Digest', priority: '0.9', changefreq: 'weekly' },
  { href: '/feeds/', label: 'Public IT Tender RSS Feeds', priority: '0.8', changefreq: 'daily' },
  { href: '/how-matching-works/', label: 'How Preference-Matched Briefings Work', priority: '0.9', changefreq: 'weekly' },
  { href: '/guides/', label: 'Agency IT Tender Guides', priority: '0.9', changefreq: 'weekly' },
  { href: '/faq/', label: 'Frequently Asked Questions', priority: '0.8', changefreq: 'weekly' },
  { href: '/about/', label: 'About Open IT Tenders', priority: '0.7', changefreq: 'monthly' },
  { href: '/partners/', label: 'Partner Program for Assessors and Bid Writers', priority: '0.7', changefreq: 'monthly' },
  { href: '/contact/', label: 'Contact Open IT Tenders', priority: '0.7', changefreq: 'monthly' },
  { href: '/sitemap/', label: 'HTML Sitemap', priority: '0.6', changefreq: 'daily' },
];

export const LEGAL_PAGES = [
  { href: '/legal/', label: 'Legal and Compliance Center' },
  { href: '/privacy/', label: 'Privacy Policy' },
  { href: '/terms/', label: 'Terms of Service' },
  { href: '/gdpr/', label: 'GDPR and UK Data Protection Notice' },
  { href: '/california-privacy/', label: 'California and US State Privacy Notice' },
  { href: '/cookies/', label: 'Cookie and Storage Policy' },
  { href: '/accessibility/', label: 'Accessibility Statement' },
  { href: '/acceptable-use/', label: 'Acceptable Use Policy' },
  { href: '/refunds/', label: 'Refund and Cancellation Policy' },
  { href: '/security/', label: 'Security and Subprocessors' },
  { href: '/disclaimer/', label: 'Procurement Disclaimer' },
];

export const FAQ_ITEMS = [
  {
    question: 'What is Open IT Tenders?',
    answer:
      'Open IT Tenders (openittenders.com) is a procurement directory, structured bid-brief service, and subscriber workspace dedicated strictly to software development, cloud infrastructure, data engineering, cybersecurity, CRM/ERP, and AI contracts across English-speaking markets.',
  },
  {
    question: 'Which countries and procurement markets does Open IT Tenders cover?',
    answer:
      'Open IT Tenders covers active public and institutional technology procurement across the United Kingdom, Ireland, Australia, Canada, and English-language European contracting authorities, consolidating federal, national, devolved, provincial, state, utility, education, and healthcare buyers into one normalized index.',
  },
  {
    question: 'What is included inside every structured bid brief?',
    answer:
      'Each qualifying notice is structured into plain English with executive scope, concrete deliverables, technical stack signals, evaluation weightings, mandatory certifications or clearances, direct submission portal instructions, copyable buyer reference codes, official tender documents, and suggested clarification questions.',
  },
  {
    question: 'How does Open IT Tenders filter out non-IT procurement noise?',
    answer:
      'General procurement portals mix software contracts with construction, catering, medical supplies, fleet maintenance, and facilities hardware. Open IT Tenders isolates software, cloud, data, cybersecurity, digital consulting, and AI opportunities, merges duplicate cross-listed notices, and organizes each listing into a clean qualification brief.',
  },
  {
    question: 'Does Open IT Tenders make bid or no-bid decisions for our agency?',
    answer:
      'No. Every agency holds its own delivery capacity, security clearances, insurance thresholds, and minimum deal floor. Open IT Tenders presents objective tender facts ranked against your Match Preferences and runs turnover, jurisdiction, and certification alignment checks against your optional Business Profile so your partners make the final call.',
  },
  {
    question: 'How do Match Preferences, Saved Shortlists, and alerts work?',
    answer:
      'Inside your private workspace, choose target markets (UK, Ireland, Australia, Canada, or EU English), core IT capabilities, minimum contract value, minimum submission lead time, and must-have or excluded keywords. Bookmark priority notices to your Saved shortlist and set your email alert schedule (daily, weekly, or paused) at any time.',
  },
  {
    question: 'How much does Open IT Tenders cost and how does the 3-day free trial work?',
    answer:
      'New accounts start with a 3-day free trial via secure checkout with $0 charged during the 3-day trial window and full access to matched alerts, structured bid briefs, and your private workspace. Cancel anytime in Account and Billing before day 3 ends to pay $0. After day 3, the Pro Plan is $79 per month with anytime monthly cancellation and zero annual lock-in.',
  },
  {
    question: 'How often are open tenders updated on openittenders.com?',
    answer:
      'The tender directory and subscriber briefings refresh daily, adding newly published IT notices and removing expired deadlines so your agency reviews only active opportunities.',
  },
  {
    question: 'Are links to the official contracting authority notice included on every tender?',
    answer:
      'Yes. Every tender detail page and subscriber briefing links directly to the originating contracting authority publication so your agency can download the official specification pack, check addenda, and submit through the buyer portal.',
  },
  {
    question: 'Can small and mid-sized software or AI agencies win public-sector IT tenders?',
    answer:
      'Yes. Alongside large multi-year enterprise frameworks, local councils, universities, research bodies, utilities, healthcare trusts, and Crown agencies regularly publish direct software, data, cybersecurity, and AI engagements valued between $50,000 and $1,500,000 open to specialist SMEs.',
  },
  {
    question: 'How are contract budgets handled across GBP, EUR, CAD, and AUD?',
    answer:
      'Whenever a contracting authority discloses an estimated value or framework ceiling, Open IT Tenders preserves the exact original currency alongside a reference comparison value so multi-market agencies can filter by consistent minimum deal thresholds. When a buyer omits a figure, the budget is marked Undisclosed rather than guessed.',
  },
  {
    question: 'Does Open IT Tenders sell subscriber data or run ad trackers?',
    answer:
      'No. Open IT Tenders runs zero advertising pixels, never sells or shares subscriber information for cross-context behavioral advertising, and uses your work email, preferences, and Business Profile strictly to operate your workspace and matched alerts.',
  },
  {
    question: 'How can we contact Open IT Tenders for enterprise onboarding, DPA requests, or support?',
    answer:
      'Email support@openittenders.com (general support), billing@openittenders.com (subscriptions), editorial@openittenders.com (market coverage), or legal@openittenders.com (DPA and enterprise onboarding), or write via https://openittenders.com/contact/.',
  },
];

export function resolveSiteOrigin(site) {
  const origin = (site ? site.origin : 'https://openittenders.com').replace(/\/$/, '');
  const base = (import.meta.env.BASE_URL || '/').replace(/\/$/, '');
  return `${origin}${base}`;
}

export function absUrl(site, href) {
  const root = resolveSiteOrigin(site);
  const clean = href.startsWith('/') ? href : `/${href}`;
  return `${root}${clean}`;
}

export function escapeXml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

export function isoDateOnly(ts, fallback) {
  const raw = ts || fallback || new Date().toISOString();
  const match = String(raw).match(/^\d{4}-\d{2}-\d{2}/);
  return match ? match[0] : new Date().toISOString().slice(0, 10);
}

export function collectStaticPageEntries(site) {
  const manifest = loadManifest();
  const today = isoDateOnly(manifest.generated_at);
  const entries = [];

  for (const p of CORE_PAGES) {
    entries.push({
      loc: absUrl(site, p.href),
      lastmod: today,
      changefreq: p.changefreq,
      priority: p.priority,
    });
  }

  for (const m of PHASE_1_MARKETS) {
    entries.push({
      loc: absUrl(site, `/region/${m.slug}/`),
      lastmod: today,
      changefreq: 'daily',
      priority: '0.9',
    });
  }

  for (const cat of CATEGORY_SLUGS) {
    entries.push({
      loc: absUrl(site, `/category/${cat}/`),
      lastmod: today,
      changefreq: 'daily',
      priority: '0.9',
    });
  }

  for (const g of AEO_GUIDES) {
    entries.push({
      loc: absUrl(site, g.href),
      lastmod: today,
      changefreq: 'weekly',
      priority: '0.8',
    });
  }

  for (const d of loadWeeklyDigests()) {
    entries.push({
      loc: absUrl(site, `/digest/${d.slug}/`),
      lastmod: d.date || today,
      changefreq: 'monthly',
      priority: '0.8',
    });
  }

  for (const l of LEGAL_PAGES) {
    entries.push({
      loc: absUrl(site, l.href),
      lastmod: today,
      changefreq: 'monthly',
      priority: '0.4',
    });
  }

  return entries;
}

export function collectTenderEntries(site) {
  const manifest = loadManifest();
  const today = isoDateOnly(manifest.generated_at);
  const tenders = loadActiveTenders();
  return tenders.map((t) => ({
    loc: absUrl(site, `/tender/${t.slug}/`),
    lastmod: isoDateOnly(t.published_at, today),
    changefreq: 'daily',
    priority: '0.7',
  }));
}

export function renderUrlSetXml(entries) {
  const rows = entries
    .map(
      (e) =>
        `  <url>\n    <loc>${escapeXml(e.loc)}</loc>\n    <lastmod>${escapeXml(e.lastmod)}</lastmod>\n    <changefreq>${escapeXml(e.changefreq)}</changefreq>\n    <priority>${escapeXml(e.priority)}</priority>\n  </url>`
    )
    .join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${rows}\n</urlset>\n`;
}

export { formatBudget, formatCategoryLabel, loadActiveTenders, loadManifest, PHASE_1_MARKETS };
