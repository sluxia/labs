import fs from 'node:fs';
import path from 'node:path';

const DATA_ROOT = path.resolve(process.cwd(), '../output/data/v1');

export function loadManifest() {
  return JSON.parse(fs.readFileSync(path.join(DATA_ROOT, 'manifest.json'), 'utf-8'));
}

export function loadActiveTenders() {
  return JSON.parse(fs.readFileSync(path.join(DATA_ROOT, 'active.json'), 'utf-8'));
}

export function formatBudget(budget) {
  if (!budget || budget.amount == null) return 'Undisclosed';
  const raw = `${budget.currency} ${Number(budget.amount).toLocaleString('en-US', { maximumFractionDigits: 0 })}`;
  if (budget.currency !== 'EUR' && budget.amount_eur != null) {
    return `${raw} (~€${Number(budget.amount_eur).toLocaleString('en-US', { maximumFractionDigits: 0 })})`;
  }
  return raw;
}

export function formatCategoryLabel(slug) {
  const labels = {
    'ai-ml': 'AI & ML',
    'software-dev': 'Software Dev',
    'cloud-infra': 'Cloud & Infra',
    'crm-erp': 'CRM & ERP',
    'data-analytics': 'Data & Analytics',
    cybersecurity: 'Cybersecurity',
    'it-consulting': 'IT Consulting',
  };
  return labels[slug] || slug;
}

export function countryFlag(code) {
  if (!code || typeof code !== 'string') return '';
  const clean = code.trim().toUpperCase();
  if (clean === 'EU') return '🇪🇺';
  if (!/^[A-Z]{2}$/.test(clean)) return '';
  return String.fromCodePoint(...[...clean].map((c) => 0x1f1e6 + c.charCodeAt(0) - 65));
}

export const PHASE_1_MARKETS = [
  { slug: 'uk', label: 'UK', fullName: 'United Kingdom', flagCode: 'GB', matchType: 'region', matchValue: 'uk' },
  { slug: 'eu', label: 'EU (English)', fullName: 'EU (English)', flagCode: 'EU', matchType: 'region', matchValue: 'eu' },
  { slug: 'ie', label: 'Ireland', fullName: 'Ireland', flagCode: 'IE', matchType: 'country', matchValue: 'IE' },
  { slug: 'au', label: 'Australia', fullName: 'Australia', flagCode: 'AU', matchType: 'country', matchValue: 'AU' },
  { slug: 'ca', label: 'Canada', fullName: 'Canada', flagCode: 'CA', matchType: 'country', matchValue: 'CA' },
];

export function filterTendersByMarket(tenders, market) {
  if (!market) return [];
  if (market.matchType === 'region') {
    return tenders.filter((t) => (t.region || '').toLowerCase() === market.matchValue);
  }
  return tenders.filter((t) => (t.country_code || '').toUpperCase() === market.matchValue);
}

export function withBase(href) {
  const base = (import.meta.env.BASE_URL || '/').replace(/\/$/, '');
  const clean = href.startsWith('/') ? href : `/${href}`;
  return `${base}${clean}`;
}
