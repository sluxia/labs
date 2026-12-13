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

export const PHASE1_REGIONS = ['uk', 'eu', 'au', 'ca'];

export function regionFlagCode(region) {
  const map = {
    uk: 'GB',
    eu: 'EU',
    au: 'AU',
    ca: 'CA',
  };
  return map[(region || '').toLowerCase()] || 'EU';
}

export function getPhase1RegionCounts(manifest) {
  const counts = manifest?.counts_by_region || {};
  return PHASE1_REGIONS.map((reg) => [reg, Number(counts[reg] || 0)]);
}

export function countryFlag(code) {
  if (!code || typeof code !== 'string') return '';
  const raw = code.trim().toUpperCase();
  const clean = raw === 'UK' ? 'GB' : raw;
  if (clean === 'EU') return '🇪🇺';
  if (!/^[A-Z]{2}$/.test(clean)) return '';
  return String.fromCodePoint(...[...clean].map((c) => 0x1f1e6 + c.charCodeAt(0) - 65));
}

export function withBase(href) {
  const base = (import.meta.env.BASE_URL || '/').replace(/\/$/, '');
  const clean = href.startsWith('/') ? href : `/${href}`;
  return `${base}${clean}`;
}
