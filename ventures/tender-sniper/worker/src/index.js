/**
 * Open IT Tenders — Same-Origin API Worker (https://openittenders.com/api/*)
 * Handles Auth, Match Preferences, Business Profiles, Crowdsourced Credential Catalog,
 * Tailored Bid-Readiness ("Go / Review / Blocker"), Outbound Webhooks, Pro MCP Keys,
 * Stripe 3-Day Trial Checkout/Portal/Webhooks, and Watermark-Driven Batch Dispatch.
 */

const ALLOWED_ORIGINS = new Set([
  'https://openittenders.com',
  'https://www.openittenders.com',
  'http://127.0.0.1:4323',
  'http://localhost:4323',
]);

const SESSION_COOKIE = 'oit_session';
const HINT_COOKIE = 'oit_logged_in';
const SESSION_TTL_SECONDS = 60 * 60 * 24 * 30;
const MAGIC_LINK_TTL_MS = 1000 * 60 * 30;
const PBKDF2_ITERATIONS = 100000;

const CONSUMER_EMAIL_DOMAINS = new Set([
  'gmail.com',
  'googlemail.com',
  'outlook.com',
  'hotmail.com',
  'live.com',
  'yahoo.com',
  'icloud.com',
  'me.com',
  'proton.me',
  'protonmail.com',
  'aol.com',
]);

export function extractBusinessDomain(email) {
  const parts = String(email || '').trim().toLowerCase().split('@');
  if (parts.length !== 2 || !parts[1] || !parts[1].includes('.')) return '';
  return CONSUMER_EMAIL_DOMAINS.has(parts[1]) ? '' : parts[1];
}

export function isSelfReferral(signupEmail, partner) {
  if (!partner) return false;
  const sEmail = String(signupEmail || '').trim().toLowerCase();
  const pEmail = String(partner.email || '').trim().toLowerCase();
  if (sEmail && pEmail && sEmail === pEmail) return true;
  const sDomain = extractBusinessDomain(sEmail);
  const pDomain = String(partner.domain || '').trim().toLowerCase() || extractBusinessDomain(pEmail);
  if (sDomain && pDomain && sDomain === pDomain) return true;
  return false;
}

export function computeCommissionCents(grossCents, commissionPct = 10) {
  const gross = Math.max(0, Number(grossCents) || 0);
  const pct = Math.max(0, Math.min(100, Number(commissionPct) || 0));
  return Math.round((gross * pct) / 100);
}

export function summarizeMonthlyPayouts(commissionRows, partnerMap, nowIso, minPayoutCents = 5000) {
  const grouped = new Map();
  for (const row of commissionRows || []) {
    if (row.status !== 'pending_hold') continue;
    if (String(row.eligible_at || '') > nowIso) continue;
    const code = String(row.partner_code || '').trim().toLowerCase();
    if (!code) continue;
    if (!grouped.has(code)) {
      const p = partnerMap instanceof Map ? partnerMap.get(code) : partnerMap?.[code];
      grouped.set(code, {
        partner_code: code,
        partner_name: p?.name || code,
        partner_email: p?.email || '',
        payout_method: p?.payout_method || 'wise',
        payout_details: p?.payout_details || '',
        invoice_count: 0,
        gross_cents: 0,
        commission_cents: 0,
        currency: String(row.currency || 'USD').toUpperCase(),
        commission_ids: [],
        stripe_invoice_ids: [],
      });
    }
    const entry = grouped.get(code);
    entry.invoice_count += 1;
    entry.gross_cents += Number(row.gross_cents || 0);
    entry.commission_cents += Number(row.commission_cents || 0);
    entry.commission_ids.push(row.id);
    if (row.stripe_invoice_id) entry.stripe_invoice_ids.push(row.stripe_invoice_id);
  }
  const items = Array.from(grouped.values()).map((entry) => ({
    ...entry,
    payable: entry.commission_cents >= minPayoutCents,
    rollover_reason: entry.commission_cents < minPayoutCents ? `Below $${(minPayoutCents / 100).toFixed(0)} minimum payout threshold` : '',
  }));
  items.sort((a, b) => b.commission_cents - a.commission_cents);
  return {
    as_of: nowIso,
    min_payout_cents: minPayoutCents,
    payable_partners: items.filter((i) => i.payable),
    rollover_partners: items.filter((i) => !i.payable),
    total_payable_cents: items.filter((i) => i.payable).reduce((acc, i) => acc + i.commission_cents, 0),
  };
}

const BASE32_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

export function generateTotpSecret(byteLen = 20) {
  const bytes = new Uint8Array(byteLen);
  crypto.getRandomValues(bytes);
  let bits = 0;
  let value = 0;
  let output = '';
  for (let i = 0; i < bytes.length; i += 1) {
    value = (value << 8) | bytes[i];
    bits += 8;
    while (bits >= 5) {
      output += BASE32_ALPHABET[(value >>> (bits - 5)) & 31];
      bits -= 5;
    }
  }
  if (bits > 0) {
    output += BASE32_ALPHABET[(value << (5 - bits)) & 31];
  }
  return output;
}

export function base32Decode(str) {
  const clean = String(str || '')
    .toUpperCase()
    .replace(/=+$/, '')
    .replace(/[^A-Z2-7]/g, '');
  let bits = 0;
  let value = 0;
  const out = [];
  for (let i = 0; i < clean.length; i += 1) {
    const idx = BASE32_ALPHABET.indexOf(clean[i]);
    if (idx === -1) continue;
    value = (value << 5) | idx;
    bits += 5;
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 255);
      bits -= 8;
    }
  }
  return new Uint8Array(out);
}

export async function generateTotpCode(secretBase32, timeMs = Date.now(), stepSec = 30) {
  const keyBytes = base32Decode(secretBase32);
  if (!keyBytes.length) return '';
  const counter = Math.floor(timeMs / 1000 / stepSec);
  const msg = new Uint8Array(8);
  let c = counter;
  for (let i = 7; i >= 0; i -= 1) {
    msg[i] = c & 0xff;
    c = Math.floor(c / 256);
  }
  const cryptoKey = await crypto.subtle.importKey(
    'raw',
    keyBytes,
    { name: 'HMAC', hash: 'SHA-1' },
    false,
    ['sign']
  );
  const sig = new Uint8Array(await crypto.subtle.sign('HMAC', cryptoKey, msg));
  const offset = sig[sig.length - 1] & 0x0f;
  const binary =
    ((sig[offset] & 0x7f) << 24) |
    ((sig[offset + 1] & 0xff) << 16) |
    ((sig[offset + 2] & 0xff) << 8) |
    (sig[offset + 3] & 0xff);
  return String(binary % 1000000).padStart(6, '0');
}

export async function verifyTotpCode(secretBase32, code, timeMs = Date.now(), windowSteps = 1) {
  const clean = String(code || '').replace(/\s+/g, '');
  if (!/^\d{6}$/.test(clean) || !secretBase32) return false;
  for (let w = -windowSteps; w <= windowSteps; w += 1) {
    const expected = await generateTotpCode(secretBase32, timeMs + w * 30000, 30);
    if (expected && constantTimeEqual(clean, expected)) return true;
  }
  return false;
}

export function isAdminEmail(email, env) {
  const target = String(email || '').trim().toLowerCase();
  if (!target) return false;
  const allowRaw = String(env?.ADMIN_EMAILS || '').trim();
  if (!allowRaw) return false;
  const allowed = allowRaw
    .split(/[,\n]+/)
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
  return allowed.includes(target);
}

const OPT_OUT_REPLY_RE =
  /\b(unsubscribe|remove\s+me|take\s+me\s+off|opt[\s-]?out|stop\s+emailing|do\s+not\s+contact|don'?t\s+contact|don'?t\s+email|please\s+remove)\b/i;

export function isOptOutReplyText(subject, bodyText) {
  const combined = `${String(subject || '').slice(0, 200)}\n${String(bodyText || '').slice(0, 800)}`;
  return OPT_OUT_REPLY_RE.test(combined);
}

export function extractEmailAddress(raw) {
  const s = String(raw || '').trim();
  const angle = s.match(/<([^<>\s]+@[^<>\s]+)>/);
  const candidate = (angle ? angle[1] : s).trim().toLowerCase();
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(candidate) ? candidate : '';
}

export async function signOutreachUnsubToken(email, secret) {
  const clean = String(email || '').trim().toLowerCase();
  return hmacSha256Hex(String(secret || ''), `outreach-unsub:${clean}`);
}

export async function verifyOutreachUnsubToken(email, sig, secret) {
  const clean = String(email || '').trim().toLowerCase();
  const s = String(secret || '').trim();
  const provided = String(sig || '').trim().toLowerCase();
  if (!clean || !s || !provided) return false;
  const expected = await signOutreachUnsubToken(clean, s);
  return constantTimeEqual(provided, expected);
}

export async function verifySvixSignature(rawBody, headers, webhookSecret, nowMs = Date.now()) {
  const secretStr = String(webhookSecret || '').trim();
  if (!secretStr) return false;
  const getH = (k) => (typeof headers?.get === 'function' ? headers.get(k) : headers?.[k] || headers?.[k.toLowerCase()]);
  const svixId = String(getH('svix-id') || '').trim();
  const svixTs = String(getH('svix-timestamp') || '').trim();
  const svixSig = String(getH('svix-signature') || '').trim();
  if (!svixId || !svixTs || !svixSig) return false;

  const tsSec = Number(svixTs);
  if (!Number.isFinite(tsSec) || Math.abs(nowMs / 1000 - tsSec) > 300) return false;

  const base64Secret = secretStr.startsWith('whsec_') ? secretStr.slice(6) : secretStr;
  let keyBytes;
  try {
    const bin = atob(base64Secret);
    keyBytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i += 1) keyBytes[i] = bin.charCodeAt(i);
  } catch {
    return false;
  }

  const cryptoKey = await crypto.subtle.importKey('raw', keyBytes, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const signedPayload = new TextEncoder().encode(`${svixId}.${svixTs}.${rawBody}`);
  const macBuf = await crypto.subtle.sign('HMAC', cryptoKey, signedPayload);
  const macBytes = new Uint8Array(macBuf);
  let binOut = '';
  for (let i = 0; i < macBytes.length; i += 1) binOut += String.fromCharCode(macBytes[i]);
  const expectedB64 = btoa(binOut);

  const candidates = svixSig.split(/\s+/).filter(Boolean);
  for (const token of candidates) {
    const [ver, val] = token.split(',', 2);
    if (ver === 'v1' && val && constantTimeEqual(val, expectedB64)) {
      return true;
    }
  }
  return false;
}

async function suppressAndDeleteLead(env, rawEmail, reason = 'unsubscribed') {
  const email = extractEmailAddress(rawEmail);
  if (!email) return { ok: false, deleted: 0 };
  const domain = extractBusinessDomain(email);
  const cleanReason = ['bounced', 'complained', 'unsubscribed'].includes(reason) ? reason : 'unsubscribed';
  const nowIso = new Date().toISOString();

  await env.DB.prepare(
    `INSERT INTO outreach_suppressions (email, domain, reason, created_at)
     VALUES (?, ?, ?, ?)
     ON CONFLICT(email) DO UPDATE SET domain = excluded.domain, reason = excluded.reason`
  )
    .bind(email, domain, cleanReason, nowIso)
    .run();

  const delRes = await env.DB.prepare('DELETE FROM partner_leads WHERE lower(email) = ?').bind(email).run();

  if (cleanReason === 'bounced' || cleanReason === 'complained') {
    const u = await env.DB.prepare('SELECT id FROM users WHERE lower(email) = ?').bind(email).first().catch(() => null);
    if (u?.id) {
      await env.DB.prepare("UPDATE preferences SET digest_frequency = 'paused', updated_at = ? WHERE user_id = ?")
        .bind(nowIso, u.id)
        .run()
        .catch(() => null);
    }
  }

  return { ok: true, email, domain, reason: cleanReason, deleted: delRes?.meta?.changes ?? 0 };
}

export const MCP_MAX_RPM = 10;
export const MCP_MAX_DAILY_UNIQUE_BRIEFS = 15;
export const MCP_MAX_MONTHLY_UNIQUE_BRIEFS = 60;
export const MCP_VELOCITY_WINDOW_MS = 5 * 60 * 1000;
export const MAX_PREF_EDITS_PER_DAY = 5;
export const MAX_ACTIVE_API_KEYS = 5;

export function sanitizeApiKeyLabel(raw) {
  const cleaned = String(raw || '')
    .replace(/[\r\n\t]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 48);
  return cleaned || 'Workspace Token';
}

const LIFECYCLE_UTM_SOURCES = new Set([
  'subscriber_webhook',
  'briefing_email',
  'transactional_email',
  'mcp_workspace',
]);

export function sanitizeUtmToken(raw, maxLen = 48) {
  return String(raw || '')
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, maxLen);
}

export function isLifecycleUtmSource(rawSource) {
  const s = sanitizeUtmToken(rawSource, 48);
  return LIFECYCLE_UTM_SOURCES.has(s);
}

export function classifyUtmTargetGroup(rawPath) {
  const p = String(rawPath || '/').trim().toLowerCase();
  if (p.startsWith('/tender/')) return 'tender_brief';
  if (p.startsWith('/workspace')) return 'workspace';
  if (p.startsWith('/signin')) return 'signin';
  if (p.startsWith('/partners')) return 'partners';
  if (p.startsWith('/tools/readiness-check')) return 'readiness_tool';
  if (p.startsWith('/mcp')) return 'mcp_page';
  if (p === '/' || p.startsWith('/region/') || p.startsWith('/category/') || p.startsWith('/tenders/') || p.startsWith('/buyers/')) {
    return 'directory';
  }
  if (p.startsWith('/guides') || p.startsWith('/digest')) return 'editorial';
  return 'other';
}

export function isBotPreviewUserAgent(ua) {
  return /\b(bot|crawler|spider|slurp|facebookexternalhit|slackbot|twitterbot|linkedinbot|discordbot|whatsapp|telegrambot|headlesschrome|preview)\b/i.test(
    String(ua || '')
  );
}

export async function computeBriefCanaryRef(userId, slug, secret) {
  const key = String(secret || 'oit-canary-v1');
  const hex = await hmacSha256Hex(key, `brief-canary:${String(userId || '').trim()}:${String(slug || '').trim()}`);
  return `OIT-${hex.slice(0, 10).toUpperCase()}`;
}

export function shouldTriggerVelocityRevoke(
  accessTimestampsIso,
  dailyCap = MCP_MAX_DAILY_UNIQUE_BRIEFS,
  windowMs = MCP_VELOCITY_WINDOW_MS
) {
  if (!Array.isArray(accessTimestampsIso) || accessTimestampsIso.length < dailyCap) return false;
  const parsed = accessTimestampsIso
    .map((t) => Date.parse(String(t || '')))
    .filter((n) => Number.isFinite(n))
    .sort((a, b) => a - b);
  if (parsed.length < dailyCap) return false;
  const spanMs = parsed[parsed.length - 1] - parsed[parsed.length - dailyCap];
  return spanMs >= 0 && spanMs <= windowMs;
}

export function sanitizeMcpTenderSummary(tender, readiness, appOrigin = 'https://openittenders.com') {
  const origin = String(appOrigin || 'https://openittenders.com').replace(/\/$/, '');
  const b = tender?.budget || null;
  const budgetText =
    b && b.amount != null
      ? `${b.currency || 'EUR'} ${Number(b.amount).toLocaleString('en-US')}${
          b.currency && b.currency !== 'EUR' && b.amount_eur != null
            ? ` (~EUR ${Math.round(Number(b.amount_eur)).toLocaleString('en-US')})`
            : ''
        }`
      : 'Not disclosed in notice';
  const cats = Array.isArray(tender?.taxonomy?.categories)
    ? tender.taxonomy.categories.map(formatHumanCategory)
    : [];
  const daysRemaining = computeUtcDaysRemaining(tender?.deadline_at);
  return {
    slug: String(tender?.slug || ''),
    title: String(tender?.title || ''),
    buyer_name: String(tender?.buyer?.name || 'Public Buyer'),
    region: String(tender?.region || ''),
    country_code: String(tender?.country_code || ''),
    country_name: String(tender?.country_name || ''),
    categories: cats,
    budget: budgetText,
    published_at: tender?.published_at || null,
    deadline_at: tender?.deadline_at || null,
    days_remaining: daysRemaining,
    readiness_verdict: readiness?.verdict || 'REVIEW',
    readiness_label: readiness?.verdict_label || (readiness?.verdict === 'GO' ? 'Aligned with your profile' : readiness?.verdict === 'NO_GO_BLOCKER' ? 'Potential blocker flagged' : 'Worth review'),
    contract_vehicle: readiness?.vehicle || 'Direct Open Tender (RFP / RFT)',
    brief_url: `${origin}/tender/${encodeURIComponent(String(tender?.slug || ''))}/?utm_source=mcp_workspace&utm_medium=mcp&utm_campaign=pro_connector`,
    official_notice_url: String(tender?.portal_url || ''),
  };
}

export function sanitizeMcpFullBrief(tender, brief, analysis, canaryRef, appOrigin = 'https://openittenders.com') {
  const base = sanitizeMcpTenderSummary(tender, brief?.readiness, appOrigin);
  const a = analysis && typeof analysis === 'object' ? analysis : null;
  return {
    brief_ref: canaryRef,
    ...base,
    public_summary: String(tender?.summary || ''),
    readiness_checks: Array.isArray(brief?.readiness?.checks) ? brief.readiness.checks : [],
    action_checklist: Array.isArray(brief?.action_checklist) ? brief.action_checklist : [],
    executive_summary: a?.executive_summary || null,
    deliverables: Array.isArray(a?.deliverables) ? a.deliverables : [],
    how_to_bid: a?.how_to_bid
      ? {
          buyer_reference: a.how_to_bid.buyer_reference || null,
          portal_name: a.how_to_bid.portal_name || null,
          submission_portal_url: a.how_to_bid.submission_portal_url || null,
          contact_name: a.how_to_bid.contact_name || null,
          contact_email: a.how_to_bid.contact_email || null,
          instructions: a.how_to_bid.instructions || null,
        }
      : null,
    award_criteria: Array.isArray(a?.award_criteria) ? a.award_criteria : [],
    key_dates: a?.key_dates || null,
    tech_stack_signals: Array.isArray(a?.tech_stack_signals) ? a.tech_stack_signals : [],
    mandatory_requirements: Array.isArray(a?.mandatory_requirements) ? a.mandatory_requirements : [],
    bid_strategy: a?.bid_strategy
      ? {
          ideal_agency_profile: a.bid_strategy.ideal_agency_profile || null,
          pricing_and_scoring_angle: a.bid_strategy.pricing_and_scoring_angle || null,
          clarification_questions: Array.isArray(a.bid_strategy.clarification_questions)
            ? a.bid_strategy.clarification_questions
            : [],
        }
      : null,
    incumbent_signals: a?.incumbent_signals || null,
    cautions: Array.isArray(a?.red_flags) ? a.red_flags : [],
    documents: Array.isArray(a?.documents)
      ? a.documents.map((d) => ({ title: String(d?.title || 'Document'), url: String(d?.url || '') }))
      : [],
  };
}

async function getMcpQuotaUsage(env, userId, nowDate = new Date()) {
  const dayUtc = nowDate.toISOString().slice(0, 10);
  const monthUtc = nowDate.toISOString().slice(0, 7);
  const [dayRow, monthRow] = await Promise.all([
    env.DB.prepare('SELECT COUNT(DISTINCT slug) AS cnt FROM mcp_brief_access WHERE user_id = ? AND day_utc = ?')
      .bind(userId, dayUtc)
      .first()
      .catch(() => ({ cnt: 0 })),
    env.DB.prepare('SELECT COUNT(DISTINCT slug) AS cnt FROM mcp_brief_access WHERE user_id = ? AND month_utc = ?')
      .bind(userId, monthUtc)
      .first()
      .catch(() => ({ cnt: 0 })),
  ]);
  return {
    daily_used: Number(dayRow?.cnt || 0),
    daily_limit: MCP_MAX_DAILY_UNIQUE_BRIEFS,
    monthly_used: Number(monthRow?.cnt || 0),
    monthly_limit: MCP_MAX_MONTHLY_UNIQUE_BRIEFS,
  };
}

export function buildMcpClientConfigs(endpoint, rawToken = '') {
  const cleanEndpoint = String(endpoint || 'https://openittenders.com/api/mcp');
  const tokenPlaceholder = rawToken || '<YOUR_WORKSPACE_TOKEN>';
  return {
    opencode: {
      label: 'OpenCode',
      file: '~/.config/opencode/opencode.jsonc (or project opencode.jsonc)',
      cli: `opencode mcp add open-it-tenders --global --url ${cleanEndpoint} --header "Authorization=Bearer ${tokenPlaceholder}"`,
      config: JSON.stringify(
        {
          $schema: 'https://opencode.ai/config.json',
          mcp: {
            servers: {
              'open-it-tenders': {
                type: 'remote',
                url: cleanEndpoint,
                oauth: false,
                headers: {
                  Authorization: `Bearer ${tokenPlaceholder}`,
                },
              },
            },
          },
        },
        null,
        2
      ),
    },
    claude_code: {
      label: 'Claude Code',
      file: '.mcp.json (or ~/.claude.json via CLI)',
      cli: `claude mcp add --transport http --scope user open-it-tenders ${cleanEndpoint} --header "Authorization: Bearer ${tokenPlaceholder}"`,
      config: JSON.stringify(
        {
          mcpServers: {
            'open-it-tenders': {
              type: 'http',
              url: cleanEndpoint,
              headers: {
                Authorization: `Bearer ${tokenPlaceholder}`,
              },
            },
          },
        },
        null,
        2
      ),
    },
    claude_desktop: {
      label: 'Claude Desktop',
      file: '~/Library/Application Support/Claude/claude_desktop_config.json (macOS) · %APPDATA%\\Claude\\claude_desktop_config.json (Windows)',
      config: JSON.stringify(
        {
          mcpServers: {
            'open-it-tenders': {
              command: 'npx',
              args: ['-y', 'mcp-remote', cleanEndpoint, '--header', 'Authorization:${AUTH_HEADER}'],
              env: {
                AUTH_HEADER: `Bearer ${tokenPlaceholder}`,
              },
            },
          },
        },
        null,
        2
      ),
    },
    cursor: {
      label: 'Cursor',
      file: '~/.cursor/mcp.json (or project .cursor/mcp.json)',
      config: JSON.stringify(
        {
          mcpServers: {
            'open-it-tenders': {
              url: cleanEndpoint,
              headers: {
                Authorization: `Bearer ${tokenPlaceholder}`,
              },
            },
          },
        },
        null,
        2
      ),
    },
    codex: {
      label: 'Codex',
      file: '~/.codex/config.toml (or project .codex/config.toml)',
      config: `[mcp_servers.open-it-tenders]\nurl = "${cleanEndpoint}"\nhttp_headers = { "Authorization" = "Bearer ${tokenPlaceholder}" }`,
    },
    vscode: {
      label: 'VS Code',
      file: '~/.copilot/mcp-config.json (or workspace .mcp.json)',
      config: JSON.stringify(
        {
          mcpServers: {
            'open-it-tenders': {
              type: 'http',
              url: cleanEndpoint,
              tools: ['*'],
              headers: {
                Authorization: `Bearer ${tokenPlaceholder}`,
              },
            },
          },
        },
        null,
        2
      ),
    },
  };
}

export function buildProConnectorInfo(appOrigin, quota, rawToken = '') {
  const endpoint = `${String(appOrigin || 'https://openittenders.com').replace(/\/$/, '')}/api/mcp`;
  const configs = buildMcpClientConfigs(endpoint, rawToken);
  return {
    endpoint,
    ...quota,
    configs,
    config_json: configs.opencode.config,
  };
}

export function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function toHex(bytes) {
  return Array.from(new Uint8Array(bytes))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

function fromHex(hex) {
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) {
    out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

export function constantTimeEqual(a, b) {
  const sa = String(a || '');
  const sb = String(b || '');
  if (sa.length !== sb.length) return false;
  let diff = 0;
  for (let i = 0; i < sa.length; i++) {
    diff |= sa.charCodeAt(i) ^ sb.charCodeAt(i);
  }
  return diff === 0;
}

function randomToken(bytes = 32) {
  const buf = new Uint8Array(bytes);
  crypto.getRandomValues(buf);
  return toHex(buf);
}

async function sha256Hex(value) {
  const data = new TextEncoder().encode(String(value));
  const digest = await crypto.subtle.digest('SHA-256', data);
  return toHex(digest);
}

export async function hmacSha256Hex(secret, message) {
  const key = await crypto.subtle.importKey(
    'raw',
    new TextEncoder().encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign']
  );
  const sig = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(message));
  return toHex(sig);
}

export async function hashPassword(password) {
  const salt = new Uint8Array(16);
  crypto.getRandomValues(salt);
  const key = await crypto.subtle.importKey(
    'raw',
    new TextEncoder().encode(password),
    'PBKDF2',
    false,
    ['deriveBits']
  );
  const bits = await crypto.subtle.deriveBits(
    { name: 'PBKDF2', salt, iterations: PBKDF2_ITERATIONS, hash: 'SHA-256' },
    key,
    256
  );
  return `pbkdf2_sha256$${PBKDF2_ITERATIONS}$${toHex(salt)}$${toHex(bits)}`;
}

export async function verifyPassword(password, stored) {
  if (!stored || typeof stored !== 'string') return false;
  const parts = stored.split('$');
  if (parts.length !== 4 || parts[0] !== 'pbkdf2_sha256') return false;
  const iterations = parseInt(parts[1], 10);
  if (!iterations || iterations < 10000) return false;
  const salt = fromHex(parts[2]);
  const expected = parts[3];
  const key = await crypto.subtle.importKey(
    'raw',
    new TextEncoder().encode(password),
    'PBKDF2',
    false,
    ['deriveBits']
  );
  const bits = await crypto.subtle.deriveBits(
    { name: 'PBKDF2', salt, iterations, hash: 'SHA-256' },
    key,
    256
  );
  return constantTimeEqual(toHex(bits), expected);
}

function slugify(text) {
  return String(text || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 80);
}

export function isSafeWebhookUrl(rawUrl) {
  try {
    const u = new URL(rawUrl);
    if (u.protocol !== 'https:') return false;
    const host = u.hostname.toLowerCase();
    if (
      host === 'localhost' ||
      host.endsWith('.local') ||
      host.endsWith('.internal') ||
      /^(\d{1,3}\.){3}\d{1,3}$/.test(host) ||
      host.includes(':')
    ) {
      return false;
    }
    return true;
  } catch {
    return false;
  }
}

function parseMinValueEur(raw) {
  if (typeof raw === 'number' && Number.isFinite(raw)) return Math.max(0, Math.round(raw));
  const s = String(raw || '').trim().toLowerCase();
  if (!s || s === 'any') return 0;
  const match = s.match(/(\d+(?:\.\d+)?)\s*(k|m)?/);
  if (!match) return 0;
  let num = parseFloat(match[1]);
  if (match[2] === 'k') num *= 1000;
  if (match[2] === 'm') num *= 1000000;
  return Math.max(0, Math.round(num));
}

function parseMinLeadDays(raw) {
  if (typeof raw === 'number' && Number.isFinite(raw)) return Math.max(0, Math.round(raw));
  const match = String(raw || '').match(/(\d+)/);
  return match ? Math.max(0, parseInt(match[1], 10)) : 0;
}

function normalizeMarketCode(val) {
  const s = String(val || '').trim().toUpperCase();
  if (s === 'UK' || s === 'GB' || s === 'UNITED KINGDOM') return 'UK';
  if (s === 'IE' || s === 'IRELAND') return 'IE';
  if (s === 'AU' || s === 'AUSTRALIA') return 'AU';
  if (s === 'CA' || s === 'CANADA') return 'CA';
  if (s.startsWith('EU')) return 'EU';
  return s;
}

function normalizeCategorySlug(val) {
  const s = String(val || '').trim().toLowerCase();
  const map = {
    'cloud & infra': 'cloud-infra',
    'software dev': 'software-dev',
    'web, mobile & ux': 'web-mobile-ux',
    'managed it & licensing': 'managed-it',
    'networking & telecom': 'networking-telecom',
    'data & analytics': 'data-analytics',
    'crm & erp': 'crm-erp',
    'gis, iot & smart tech': 'gis-iot',
    'it hardware & av': 'hardware-infra',
    'ai & automation': 'ai-ml',
    'ai & ml': 'ai-ml',
    'it consulting': 'it-consulting',
  };
  return map[s] || s;
}

export function classifyContractVehicle(tender) {
  const hay = `${tender.title || ''} ${tender.summary || ''}`.toLowerCase();
  if (/\b(?:rfi|request for information|preliminary market consultation|prior information notice|\bpin\b|market engagement|eoi|expression of interest)\b/.test(hay)) {
    return 'Early Market Consultation (RFI / PIN)';
  }
  if (/\b(?:framework|dynamic purchasing system|\bdps\b|multi-use list|supply arrangement|standing offer|tbips|sbips|panel)\b/.test(hay)) {
    return 'Framework / Panel Intake';
  }
  if (/\b(?:renewal|licen[cs]es?\s+(?:and\s+)?support|reseller|subscription renewal)\b/.test(hay)) {
    return 'Software Licensing / Renewal';
  }
  return 'Direct Open Tender (RFP / RFT)';
}

const CATEGORY_HUMAN_LABELS = {
  'software-dev': 'Software Development',
  'cloud-infra': 'Cloud & Infrastructure',
  cybersecurity: 'Cybersecurity',
  'data-analytics': 'Data & Analytics',
  'ai-ml': 'AI & Machine Learning',
  'it-consulting': 'IT Consulting & Advisory',
  'managed-it': 'Managed IT & Support',
  'crm-erp': 'CRM & ERP',
  'web-mobile-ux': 'Web, Mobile & UX',
  'networking-telecom': 'Networking & Telecoms',
  'hardware-infra': 'Hardware & End-User Devices',
  'gis-iot': 'GIS, Spatial & IoT',
};

function formatHumanCategory(slug) {
  const s = normalizeCategorySlug(slug);
  return CATEGORY_HUMAN_LABELS[s] || s;
}

export function formatWebhookTenderItem(tender, appOrigin = 'https://openittenders.com', utmCampaign = 'daily_push') {
  const origin = String(appOrigin || 'https://openittenders.com').replace(/\/$/, '');
  const b = tender?.budget || null;
  const amountNum = b && b.amount != null ? Number(b.amount) : null;
  const eurNum =
    b && b.amount_eur != null
      ? Math.round(Number(b.amount_eur))
      : b && b.currency === 'EUR' && amountNum != null
      ? Math.round(amountNum)
      : null;
  const budgetText =
    typeof tender?.budget_text === 'string' && tender.budget_text
      ? tender.budget_text
      : amountNum != null
      ? `${b.currency || 'EUR'} ${Math.round(amountNum).toLocaleString('en-US')}${
          b.currency && b.currency !== 'EUR' && eurNum != null ? ` (~EUR ${eurNum.toLocaleString('en-US')})` : ''
        }`
      : 'Not disclosed';
  const rawCats = Array.isArray(tender?.taxonomy?.categories)
    ? tender.taxonomy.categories
    : Array.isArray(tender?.categories)
    ? tender.categories
    : [];
  const categories = rawCats.map(formatHumanCategory).filter(Boolean);
  const slug = String(tender?.slug || '').trim();
  const dlRaw = String(tender?.deadline_at || '').trim();
  const deadlineAt = /^\d{4}-\d{2}-\d{2}/.test(dlRaw) ? dlRaw.slice(0, 10) : '';
  const camp = sanitizeUtmToken(utmCampaign, 48) || 'daily_push';
  const utmQs = `?utm_source=subscriber_webhook&utm_medium=webhook&utm_campaign=${encodeURIComponent(camp)}`;
  return {
    slug,
    title: String(tender?.title || ''),
    buyer: String(tender?.buyer?.name || tender?.buyer_name || tender?.buyer || 'Public Authority'),
    region: String(tender?.region || ''),
    country: String(tender?.country_name || tender?.country || ''),
    budget_text: budgetText,
    budget_eur: Number.isFinite(eurNum) ? eurNum : typeof tender?.budget_eur === 'number' ? tender.budget_eur : 0,
    deadline_at: deadlineAt,
    categories,
    categories_text: categories.join(', '),
    url: slug ? `${origin}/tender/${encodeURIComponent(slug)}/${utmQs}` : `${origin}/${utmQs}`,
  };
}

export function buildOutboundWebhookPayload({
  event,
  sentAt,
  company,
  tenders,
  appOrigin = 'https://openittenders.com',
  utmCampaign = '',
}) {
  const effectiveCampaign = utmCampaign || (event === 'tender.test' ? 'webhook_test' : 'daily_push');
  const items = (Array.isArray(tenders) ? tenders : [])
    .slice(0, 25)
    .map((t) => formatWebhookTenderItem(t, appOrigin, effectiveCampaign));
  return {
    event: String(event || 'tenders.new'),
    sent_at: String(sentAt || new Date().toISOString()),
    company: String(company || ''),
    count: items.length,
    latest_tender: items[0] || null,
    tenders: items,
  };
}

function computeUtcDaysRemaining(deadlineRaw, nowMs = Date.now()) {
  if (!deadlineRaw) return null;
  const m = String(deadlineRaw).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (m) {
    const now = new Date(nowMs);
    const todayUtcMs = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
    const dlUtcMs = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return Math.round((dlUtcMs - todayUtcMs) / 86400000);
  }
  const parsed = Date.parse(deadlineRaw);
  if (!Number.isFinite(parsed)) return null;
  return Math.floor((parsed - nowMs) / 86400000);
}

export function evaluateTenderReadiness(tender, prefs, businessProfile, userCreds = []) {
  const checks = [];
  const blockers = [];
  const cautions = [];
  const hay = `${tender.title || ''} ${tender.summary || ''}`.toLowerCase();
  const vehicle = classifyContractVehicle(tender);

  // 1. Market & entity eligibility
  const entityCountries = new Set((businessProfile?.entity_countries || []).map(normalizeMarketCode));
  const tMarket = normalizeMarketCode(tender.country_code || tender.region);
  if (entityCountries.size > 0) {
    if (entityCountries.has(tMarket) || entityCountries.has(normalizeMarketCode(tender.region))) {
      checks.push({ label: 'Entity jurisdiction', status: 'pass', detail: `Entity active in ${tMarket}` });
    } else if (businessProfile?.open_to_consortium) {
      checks.push({ label: 'Entity jurisdiction', status: 'warn', detail: `Outside primary entities (${tMarket}); consortium/partner route needed` });
      cautions.push(`No direct entity in ${tMarket}`);
    } else {
      checks.push({ label: 'Entity jurisdiction', status: 'blocker', detail: `Requires ${tMarket} presence and consortium is disabled` });
      blockers.push(`No entity in ${tMarket}`);
    }
  }

  // 2. Revenue ratio check (public buyers often require turnover >= 1x-2x annual contract value)
  const revCeilingMap = {
    'under-500k': 500000,
    '500k-2m': 2000000,
    '2m-10m': 10000000,
    '10m-50m': 50000000,
    '50m-plus': 250000000,
  };
  const revEst = revCeilingMap[businessProfile?.annual_revenue_band || ''] || 0;
  const budgetEur = tender.budget?.amount_eur ?? tender.budget?.amount ?? null;
  if (revEst > 0 && budgetEur != null) {
    if (budgetEur <= revEst * 1.5) {
      checks.push({ label: 'Turnover ratio', status: 'pass', detail: 'Contract value aligns with your revenue band' });
    } else if (businessProfile?.open_to_consortium) {
      checks.push({ label: 'Turnover ratio', status: 'warn', detail: 'Contract ceiling exceeds typical solo turnover ratio; consider teaming' });
      cautions.push('High turnover ratio (consider teaming)');
    } else {
      checks.push({ label: 'Turnover ratio', status: 'blocker', detail: 'Contract value significantly exceeds declared annual revenue band' });
      blockers.push('Turnover threshold risk');
    }
  }

  // 3. Lead time check
  const minLead = Number(prefs?.min_lead_days || 0);
  if (tender.deadline_at) {
    const daysLeft = computeUtcDaysRemaining(tender.deadline_at);
    if (daysLeft != null) {
      if (daysLeft < 7) {
        checks.push({ label: 'Submission runway', status: 'warn', detail: `Urgent: only ${Math.max(0, daysLeft)} days remaining` });
        cautions.push(`Urgent deadline (${Math.max(0, daysLeft)}d)`);
      } else if (minLead > 0 && daysLeft < minLead) {
        checks.push({ label: 'Submission runway', status: 'warn', detail: `${daysLeft}d left (below your ${minLead}d target)` });
        cautions.push(`Below ${minLead}d lead time`);
      } else {
        checks.push({ label: 'Submission runway', status: 'pass', detail: `${daysLeft} days remaining` });
      }
    }
  }

  // 4. Credential / Clearance detection against user's held catalog items
  const heldSlugs = new Set((userCreds || []).map((c) => c.slug));
  const heldLabelsLower = (userCreds || []).map((c) => String(c.label || '').toLowerCase());
  const DETECTORS = [
    { label: 'ISO 27001', pat: /\biso\s*\/?\s*(?:iec\s*)?27001\b/i, slugHint: 'iso-27001' },
    { label: 'Cyber Essentials', pat: /\bcyber essentials\b/i, slugHint: 'cyber-essentials' },
    { label: 'SOC 2', pat: /\bsoc\s*2\b/i, slugHint: 'soc-2' },
    { label: 'IRAP / ISM', pat: /\b(?:irap|information security manual)\b/i, slugHint: 'irap' },
    { label: 'Security Clearance (SC/DV/Secret/NV1)', pat: /\b(?:sc cleared|dv cleared|secret clearance|top secret|nv1|nv2|facility security clearance)\b/i, slugHint: 'clearance' },
    { label: 'TBIPS / SBIPS Supply Arrangement', pat: /\b(?:tbips|sbips)\b/i, slugHint: 'tbips' },
    { label: 'Indigenous Set-Aside', pat: /\bindigenous set-aside\b/i, slugHint: 'indigenous' },
  ];

  const missingCreds = [];
  for (const d of DETECTORS) {
    if (d.pat.test(hay)) {
      const hasIt =
        Array.from(heldSlugs).some((s) => s.includes(d.slugHint)) ||
        heldLabelsLower.some((l) => l.includes(d.slugHint));
      if (hasIt) {
        checks.push({ label: d.label, status: 'pass', detail: `Matched in your Business Profile` });
      } else {
        missingCreds.push(d.label);
        checks.push({ label: d.label, status: 'blocker', detail: `Mentioned in tender; not in your saved credentials` });
        blockers.push(`Missing ${d.label}`);
      }
    }
  }

  let verdict = 'GO';
  if (blockers.length > 0) verdict = 'NO_GO_BLOCKER';
  else if (cautions.length > 0) verdict = 'REVIEW';

  return {
    verdict,
    vehicle,
    blockers,
    cautions,
    missing_credentials: missingCreds,
    checks,
  };
}

export function buildQualificationBrief(tender, prefs, businessProfile, userCreds = []) {
  const readiness = evaluateTenderReadiness(tender, prefs, businessProfile, userCreds);
  const verdictLabels = {
    GO: 'Aligned with your profile',
    REVIEW: 'Worth review',
    NO_GO_BLOCKER: 'Potential blocker flagged',
  };

  const budgetEur = tender.budget?.amount_eur ?? null;
  const budgetCurrency = tender.budget?.currency || 'EUR';
  const budgetAmount = tender.budget?.amount ?? null;
  const budgetText =
    budgetAmount != null
      ? `${budgetCurrency} ${Number(budgetAmount).toLocaleString('en-US')}${
          budgetCurrency !== 'EUR' && budgetEur != null
            ? ` (~€${Math.round(Number(budgetEur)).toLocaleString('en-US')})`
            : ''
        }`
      : 'Not disclosed in notice';

  let daysLeft = null;
  if (tender.deadline_at) {
    const d = computeUtcDaysRemaining(tender.deadline_at);
    if (d != null) daysLeft = Math.max(0, d);
  }

  // Criteria alignment checks against user's Match Preferences
  const criteriaChecks = [];
  const targetMarkets = (prefs?.target_markets || []).map(normalizeMarketCode);
  const tRegion = normalizeMarketCode(tender.region);
  const tCountry = normalizeMarketCode(tender.country_code);
  if (targetMarkets.length > 0) {
    const mkMatch = targetMarkets.includes(tRegion) || targetMarkets.includes(tCountry);
    criteriaChecks.push({
      label: 'Target market',
      status: mkMatch ? 'pass' : 'warn',
      detail: mkMatch
        ? `Matches your selected market (${tender.country_name || tCountry})`
        : `Outside your selected markets (${tender.country_name || tCountry})`,
    });
  }

  const targetCats = (prefs?.categories || []).map(normalizeCategorySlug);
  const tCats = (tender.taxonomy?.categories || []).map(normalizeCategorySlug);
  const tCatLabels = tCats.map(formatHumanCategory);
  if (targetCats.length > 0) {
    const catMatch = tCats.some((c) => targetCats.includes(c));
    criteriaChecks.push({
      label: 'IT capability',
      status: catMatch ? 'pass' : 'warn',
      detail: catMatch
        ? `Matches your focus categories (${tCatLabels.join(', ')})`
        : `Tagged as ${tCatLabels.join(', ') || 'General IT'}`,
    });
  }

  const minVal = Number(prefs?.min_value_eur || 0);
  if (minVal > 0) {
    if (budgetEur == null) {
      criteriaChecks.push({
        label: 'Budget floor',
        status: 'warn',
        detail: `Budget not disclosed (your floor is €${minVal.toLocaleString('en-US')})`,
      });
    } else if (budgetEur >= minVal) {
      criteriaChecks.push({
        label: 'Budget floor',
        status: 'pass',
        detail: `Meets your €${minVal.toLocaleString('en-US')} minimum`,
      });
    } else {
      criteriaChecks.push({
        label: 'Budget floor',
        status: 'warn',
        detail: `Estimated value below your €${minVal.toLocaleString('en-US')} minimum`,
      });
    }
  }

  const actionChecklist = [
    `Download the full specification and Q&A schedule from the official ${tender.country_name || tender.region} notice.`,
    readiness.missing_credentials.length > 0
      ? `Verify mandatory credentials flagged in this notice: ${readiness.missing_credentials.join(', ')}.`
      : 'Confirm no unlisted mandatory certifications or local registrations appear in the tender pack.',
    daysLeft != null
      ? daysLeft < 10
        ? `Short runway (${daysLeft} days left): assign bid owner immediately and lock internal review dates.`
        : `${daysLeft} days until deadline (${tender.deadline_at}): calendar the buyer clarification cutoff.`
      : 'Check the official notice for exact submission and clarification cutoff dates.',
    readiness.cautions.length > 0 || readiness.blockers.length > 0
      ? 'Review flagged considerations above and decide whether to bid solo, team via consortium, or pass.'
      : 'Prepare capability case studies and pricing structure aligned to the buyer scope.',
  ];

  const profileComplete = Boolean(
    businessProfile &&
      (businessProfile.team_size ||
        businessProfile.annual_revenue_band ||
        (businessProfile.entity_countries || []).length > 0 ||
        (userCreds || []).length > 0)
  );

  return {
    slug: tender.slug,
    uid: tender.uid,
    title: tender.title,
    buyer_name: tender.buyer?.name || 'Public Buyer',
    country_name: tender.country_name || tender.country_code,
    country_code: tender.country_code,
    region: tender.region,
    budget_text: budgetText,
    deadline_at: tender.deadline_at || null,
    days_remaining: daysLeft,
    published_at: tender.published_at || null,
    categories: tender.taxonomy?.categories || [],
    portal_url: tender.portal_url,
    summary: tender.summary || '',
    profile_complete: profileComplete,
    readiness: {
      verdict: readiness.verdict,
      verdict_label: verdictLabels[readiness.verdict] || 'Worth review',
      vehicle: readiness.vehicle,
      blockers: readiness.blockers,
      cautions: readiness.cautions,
      missing_credentials: readiness.missing_credentials,
      checks: [...criteriaChecks, ...readiness.checks],
    },
    action_checklist: actionChecklist,
  };
}

export function matchTendersForPrefs(tenders, prefs, sinceIso = null) {
  const markets = new Set((prefs.target_markets || []).map(normalizeMarketCode).filter(Boolean));
  const cats = new Set((prefs.categories || []).map(normalizeCategorySlug).filter(Boolean));
  const minVal = Number(prefs.min_value_eur || 0);
  const minLead = Number(prefs.min_lead_days || 0);
  const mustWords = String(prefs.must_have_keywords || '')
    .split(',')
    .map((w) => w.trim().toLowerCase())
    .filter(Boolean);
  const exclWords = String(prefs.exclude_keywords || '')
    .split(',')
    .map((w) => w.trim().toLowerCase())
    .filter(Boolean);

  const sinceMs = sinceIso ? Date.parse(sinceIso) : 0;
  const nowMs = Date.now();
  const matched = [];

  for (const t of tenders) {
    if (!t || !t.uid) continue;

    // Timestamp watermark gate: only send notices first seen strictly after last dispatch!
    if (sinceMs > 0) {
      const seenMs = Date.parse(t.first_seen_at || t.published_at || '');
      if (Number.isFinite(seenMs) && seenMs <= sinceMs) continue;
    }

    if (markets.size > 0) {
      const reg = normalizeMarketCode(t.region);
      const cc = normalizeMarketCode(t.country_code);
      if (!markets.has(reg) && !markets.has(cc)) continue;
    }

    if (cats.size > 0) {
      const tCats = (t.taxonomy?.categories || []).map(normalizeCategorySlug);
      if (!tCats.some((c) => cats.has(c))) continue;
    }

    if (minVal > 0) {
      const amtEur = t.budget?.amount_eur ?? t.budget?.amount ?? null;
      if (amtEur == null || Number(amtEur) < minVal) continue;
    }

    if (minLead > 0 && t.deadline_at) {
      const dlMs = Date.parse(t.deadline_at);
      if (Number.isFinite(dlMs)) {
        const daysLeft = (dlMs - nowMs) / (1000 * 60 * 60 * 24);
        if (daysLeft < minLead) continue;
      }
    }

    const haystack = `${t.title || ''} ${t.summary || ''} ${t.buyer?.name || ''}`.toLowerCase();
    if (exclWords.length > 0 && exclWords.some((w) => haystack.includes(w))) continue;
    if (mustWords.length > 0 && !mustWords.some((w) => haystack.includes(w))) continue;

    matched.push(t);
  }

  return matched.sort((a, b) => (b.fit_score || 0) - (a.fit_score || 0));
}

function cleanEmailExcerpt(rawText, limit = 185) {
  const s = String(rawText || '').replace(/\s+/g, ' ').trim();
  if (!s) return '';
  if (s.length <= limit) return s;
  const cut = s.slice(0, limit).replace(/\s+\S*$/, '').replace(/[.,;:-]+$/, '');
  return `${cut}...`;
}

const TED_TITLE_PREFIX_RE = /^[A-Z][A-Za-z\s,()]{1,140}\s+[\u2013\u2014-]\s+[^\u2013\u2014-]{4,110}\s+[\u2013\u2014-]\s+(.{3,})$/;

const NON_ENGLISH_CHARS_RE =
  /[äöüßÄÖÜåøæÅØÆčďěňřšťůžýČĎĚŇŘŠŤŮŽÝąćęłńśźżĄĆĘŁŃŚŹŻėįųūĖĮŲŪőűŐŰăâîșțĂÂÎȘȚñÑ¿¡œŒçÇàèìòùÀÈÌÒÙêôûÊÔÛëïÿËÏŸãõÃÕ\u0370-\u03ff\u0400-\u04ff]/;

const NON_ENGLISH_WORDS_RE =
  /(?:^|[^\p{L}\p{N}])(aanbesteding|overeenkomst|levering|oplossing|oplossingen|beheer|onderhoud|doorontwikkeling|ondersteuning|aankoop|implementatie|integratie|optimalisatie|gemeente|gemeenten|voor|inzake|uitwisselen|bestanden|veilig|bedrijfs|bedrijfsvoerings|bedienings|communicatie|licenties|applicatie|toegangscontrole|plansoftware|omgevingsplan|domein|sociaal|bezwaarbehandelsysteem|dienstverlening|parkeervergunningen|administratie|contractbeheer|vernieuwen|zelfscan|onderzoeken|gedreven|accountantscontrole|telefonie|mobiele|optionele|diensten|bouwen|grondzakenbeheersysteem|roosteren|collaboratieve|beschaffung|beschaffungen|rahmenvertrag|bereitstellung|ausschreibung|ausschreibungsplattform|wartung|wartungsvertrages|betrieb|betriebsunterstutzung|weiterentwicklung|einfuhrung|implementierung|losung|dienstleistungen|dienstplanungstools|unterstutzung|erbringung|lizenzen|schulung|finanzsoftware|quantensichere|verwaltungs|verschlusssache|arbeitsplatze|integrierte|integrierten|verlangerung|konzeption|entwicklung|ubergabe|kundenportal|kundenportals|beratung|modernisierung|netzwerk|netz|akademie|gebaudeleittechnik|lieferung|assistenzplattform|lizenzbeschaffung|marktzugang|neugestaltung|forderabwicklung|bandbreitenanbindung|vertrieb|fachapplikationen|kryptographiebasierte|stationsplattform|telefonvermittlung|erweiterung|fortfuhrung|sowie|einer|eines|einem|uber|fur|und|zur|zum|inklusive|fourniture|prestations|marches|accord-cadre|logiciel|logiciels|h[eé]bergement|renouvellement|impartition|t[eé]l[eé]phonie|cellulaire|recensement|s[eé]curit[eé]|syst[eè]mes|[eé]quipements|informatiques|informatique|d[eé]veloppement|nouvelle|plateforme|utilisateurs|passerelle|r[eé]alisation|conception\s+de|solutions?\s+d['\u2019]affaires|acquisition\s+de|acquisition\s+d['\u2019]|solution\s+de|solution\s+d['\u2019]|service\s+d['\u2019]|licence\s+de|licences\s+vmware|mise\s+en\s+place|mise\s+en\s+oeuvre|et\s+assistance|l['\u2019]outil|dans\s+le|pour\s+le|pour\s+la|pour\s+les|des\s+licences|appels\s+[aà]\s+projets|upphandling|upphandlingar|systemstod|stodsystem|beslutsstodsystem|verksamhetssystem|verksamhet|avtalsforvaltning|kundrelationshantering|handlaggning|projektledningssystem|fastighetsutveckling|boknings|bokningssystem|kassasystem|finansiell|planering|styrning|underhallssystem|ekonomisystem|handelssystem|kommun|kommunkoncern|serverinfrastruktur|styrsystem|plattform|lonesystem|konsult|tal-till-text|och|inom|nytt|nya|udbud|genudbud|udvikling|vedligeholdelse|datahjemtagning|forsyning|dostawa|zakup|wdrozenie|oprogramowania|rozbudowa|posiadanego|systemu|zarzadzania|aktualizacji|dynamicky|nakupni|nakup|dodavky|zajisteni|odbornych|vyber|porizeni|implementace|integrovany|rizeni|vybaveni|technickeho|hankinta|kayttopalveluiden|perustietotekniikkapalveluiden|asiakkuudenhallinta|yllapidon|contratacion|acuerdo|homologacion|proveedores|servicios|nube|suministro|plataforma|aplicacion|sistema|affidamento|fornitura|forniture|bando|istituzione|dinamico|acquisizione|concessione|gestione|automatizavimo|paslaugos|licencijos|projektavimas|irengimas|aptarnavimas|rendszer|rendszereinek|feldolgozasa|sisteme|electronice|pasageri)(?=$|[^\p{L}\p{N}])/iu;

function stripTedPrefix(raw) {
  const s = String(raw || '').trim();
  const m = s.match(TED_TITLE_PREFIX_RE);
  return m ? m[1].trim() : s;
}

export function isNonEnglishNotice(title, summary = '') {
  const coreTitle = stripTedPrefix(title);
  const coreSummary = stripTedPrefix(summary);
  const probe = `${coreTitle} ${coreSummary.slice(0, 180)}`;
  if (NON_ENGLISH_CHARS_RE.test(probe)) return true;
  if (NON_ENGLISH_WORDS_RE.test(probe)) return true;
  if (/(?:^|[^\p{L}\p{N}])\p{L}{3,}\s+en\s+\p{L}{3,}(?=$|[^\p{L}\p{N}])/u.test(coreTitle)) return true;
  return false;
}

const PORTAL_SLUG_PREFIX_RE =
  /^(?:eu-ted-utilities|eu-ted|ie-ted-pin|ie-ted|ie-etenders-it|ie-etenders|ie-data-gov-ckan|ie-data-gov|uk-fts|uk-cf|uk-contracts-finder|uk-scotland-pcs|uk-sell2wales|uk-etenders-ni|ca-canadabuys-csv|ca-canadabuys|ca-open-canada-ckan|ca-open-canada|ca-toronto-ckan|ca-toronto|ca-sasktenders|ca-quebec-seao|au-austender|au-vic|au-sa|au-tas|au-act|au-nt|eu-ec-sedia|eu-oecd|eu-ungm-intl)-([a-z]{2}-[a-z0-9-]{6,})-[0-9a-f]{8}$/i;

export function extractCrossPortalSlugCore(slug) {
  const s = String(slug || '').trim().toLowerCase();
  const m = s.match(PORTAL_SLUG_PREFIX_RE);
  return m ? m[1] : '';
}

async function findLiveTenderBySlugWithFallback(db, slug, titleHint = '') {
  const cleanSlug = String(slug || '').trim();
  if (!cleanSlug) return null;
  const exact = await db
    .prepare(
      "SELECT slug, payload_json, analysis_json, analyzed_at FROM live_tenders WHERE slug = ? AND analysis_json IS NOT NULL AND analysis_json != ''"
    )
    .bind(cleanSlug)
    .first();
  if (exact) return exact;

  const hint = String(titleHint || '').trim();
  if (hint.length >= 6) {
    const byTitle = await db
      .prepare(
        "SELECT slug, payload_json, analysis_json, analyzed_at FROM live_tenders WHERE lower(trim(title)) = lower(trim(?)) AND analysis_json IS NOT NULL AND analysis_json != '' ORDER BY updated_at DESC LIMIT 1"
      )
      .bind(hint)
      .first();
    if (byTitle) return byTitle;
  }

  const core = extractCrossPortalSlugCore(cleanSlug);
  if (core.length >= 8) {
    const escapedCore = core.replace(/[%_]/g, '\\$&');
    const byCore = await db
      .prepare(
        "SELECT slug, payload_json, analysis_json, analyzed_at FROM live_tenders WHERE slug LIKE ? ESCAPE '\\' AND analysis_json IS NOT NULL AND analysis_json != '' ORDER BY updated_at DESC LIMIT 1"
      )
      .bind(`%-${escapedCore}-%`)
      .first();
    if (byCore) return byCore;
  }
  return null;
}

export function matchesReadinessFilter(verdict, rawFilter = 'ALL') {
  const f = String(rawFilter || 'ALL').trim().toUpperCase();
  if (!f || f === 'ALL') return true;
  if (f === 'GO') return verdict === 'GO';
  if (f === 'REVIEW') return verdict === 'REVIEW';
  if (f === 'NO_GO_BLOCKER' || f === 'BLOCKER') return verdict === 'NO_GO_BLOCKER';
  return true;
}

function normalizeDedupCountry(t) {
  const c = String(t?.country_code || t?.region || 'XX').trim().toUpperCase();
  if (c === 'UK' || c === 'GBR') return 'GB';
  if (c === 'IRL') return 'IE';
  if (c === 'CAN') return 'CA';
  if (c === 'AUS') return 'AU';
  return c.slice(0, 2) || 'XX';
}

function normalizeDedupBuyer(raw) {
  let s = String(raw || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
  if (!s || /^(?:eu |uk |irish )?public (?:buyer|authority)$/.test(s)) return '';
  for (const suf of [' limited', ' ltd', ' council', ' authority', ' department', ' agency', ' government']) {
    if (s.endsWith(suf) && s.length > suf.length + 4) {
      s = s.slice(0, -suf.length).trim();
    }
  }
  return s.slice(0, 48);
}

function normalizeDedupTitle(raw) {
  let t = stripTedPrefix(raw);
  t = t.replace(/^[A-Z]{2}-[A-Za-z\s]+:\s*/i, '');
  t = t.replace(/^(?:[A-Z]{2,6}[\-_]?\d[\w\-/]{1,20})\s*[\u2013\u2014:-]\s*/i, '');
  return t
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

function areDeadlinesCompatible(d1, d2, maxGapDays = 14) {
  const m1 = String(d1 || '').match(/^(\d{4}-\d{2}-\d{2})/);
  const m2 = String(d2 || '').match(/^(\d{4}-\d{2}-\d{2})/);
  if (!m1 || !m2) return true;
  const ms1 = Date.parse(`${m1[1]}T00:00:00Z`);
  const ms2 = Date.parse(`${m2[1]}T00:00:00Z`);
  if (!Number.isFinite(ms1) || !Number.isFinite(ms2)) return true;
  return Math.abs(ms1 - ms2) <= maxGapDays * 86400_000;
}

function slugPortalAuthority(slug) {
  const s = String(slug || '').toLowerCase();
  if (s.startsWith('uk-fts-')) return 100;
  if (s.startsWith('eu-ted-') && !s.startsWith('eu-ted-utilities-')) return 96;
  if (s.startsWith('ca-canadabuys-')) return 96;
  if (s.startsWith('au-austender-')) return 96;
  if (s.startsWith('ie-ted-') && !s.startsWith('ie-ted-pin-')) return 94;
  if (s.startsWith('uk-cf-') || s.startsWith('ie-etenders-') || s.startsWith('ca-open-canada-')) return 90;
  if (s.startsWith('eu-ted-utilities-')) return 86;
  return 80;
}

function isBetterCanonicalTender(candidate, incumbent) {
  const candEnr = Boolean(candidate?._hasAnalysis || candidate?.analysis || candidate?.analyzed_at || candidate?.executive_summary) ? 1 : 0;
  const incEnr = Boolean(incumbent?._hasAnalysis || incumbent?.analysis || incumbent?.analyzed_at || incumbent?.executive_summary) ? 1 : 0;
  if (candEnr !== incEnr) return candEnr > incEnr;

  const candBud = Number(candidate?.budget?.amount_eur || candidate?.budget?.amount || candidate?._budgetEur || 0) > 0 ? 1 : 0;
  const incBud = Number(incumbent?.budget?.amount_eur || incumbent?.budget?.amount || incumbent?._budgetEur || 0) > 0 ? 1 : 0;
  if (candBud !== incBud) return candBud > incBud;

  const candAuth = slugPortalAuthority(candidate?.slug);
  const incAuth = slugPortalAuthority(incumbent?.slug);
  if (candAuth !== incAuth) return candAuth > incAuth;

  const candPub = String(candidate?.published_at || candidate?.first_seen_at || '');
  const incPub = String(incumbent?.published_at || incumbent?.first_seen_at || '');
  if (candPub !== incPub) return candPub > incPub;

  const candLen = String(candidate?.summary || '').length;
  const incLen = String(incumbent?.summary || '').length;
  return candLen > incLen;
}

export function deduplicateTenderRecords(tenders) {
  const clusters = [];
  const byBuyerTitle = new Map();
  const byLongTitle = new Map();

  for (const t of tenders || []) {
    if (!t) continue;
    const cc = normalizeDedupCountry(t);
    const buyer = normalizeDedupBuyer(t.buyer?.name || t.buyer_name || '');
    const normTitle = normalizeDedupTitle(t.title || '');
    if (!normTitle) {
      clusters.push({ winner: t, losers: [] });
      continue;
    }

    const btKey = buyer && normTitle.length >= 6 ? `${cc}|${buyer}|${normTitle.slice(0, 72)}` : '';
    const ltKey = normTitle.length >= 20 ? `${cc}||${normTitle.slice(0, 80)}` : '';

    let matchIdx = -1;
    if (btKey && byBuyerTitle.has(btKey)) {
      const idx = byBuyerTitle.get(btKey);
      if (areDeadlinesCompatible(clusters[idx].winner.deadline_at, t.deadline_at)) {
        matchIdx = idx;
      }
    }
    if (matchIdx === -1 && ltKey && byLongTitle.has(ltKey)) {
      const idx = byLongTitle.get(ltKey);
      if (areDeadlinesCompatible(clusters[idx].winner.deadline_at, t.deadline_at)) {
        matchIdx = idx;
      }
    }

    if (matchIdx !== -1) {
      const cluster = clusters[matchIdx];
      if (isBetterCanonicalTender(t, cluster.winner)) {
        cluster.losers.push(cluster.winner);
        cluster.winner = t;
      } else {
        cluster.losers.push(t);
      }
      if (btKey) byBuyerTitle.set(btKey, matchIdx);
      if (ltKey) byLongTitle.set(ltKey, matchIdx);
      continue;
    }

    const newIdx = clusters.length;
    clusters.push({ winner: t, losers: [] });
    if (btKey) byBuyerTitle.set(btKey, newIdx);
    if (ltKey) byLongTitle.set(ltKey, newIdx);
  }

  return clusters.map((c) => c.winner);
}

async function pruneD1DuplicateLiveTenders(db) {
  const { results: rows } = await db
    .prepare(
      'SELECT slug, uid, region, country_code, title, buyer_name, deadline_at, budget_eur, payload_json, analysis_json, analyzed_at FROM live_tenders'
    )
    .all();

  const parsed = [];
  for (const r of rows || []) {
    let p = {};
    try {
      p = JSON.parse(r.payload_json || '{}');
    } catch {}
    parsed.push({
      slug: r.slug,
      uid: r.uid,
      region: p.region || r.region || '',
      country_code: p.country_code || r.country_code || '',
      title: p.title || r.title || '',
      buyer: { name: p.buyer?.name || r.buyer_name || '' },
      deadline_at: p.deadline_at || r.deadline_at || null,
      published_at: p.published_at || null,
      first_seen_at: p.first_seen_at || null,
      summary: p.summary || '',
      budget: p.budget || null,
      _budgetEur: r.budget_eur,
      _hasAnalysis: Boolean(r.analysis_json && r.analysis_json !== ''),
      _analysisJson: r.analysis_json || null,
      _analyzedAt: r.analyzed_at || null,
    });
  }

  // Cluster with loser tracking so we can migrate saved_tenders & analysis_json onto canonical winner before deleting losers
  const clusters = [];
  const byBuyerTitle = new Map();
  const byLongTitle = new Map();
  for (const t of parsed) {
    const cc = normalizeDedupCountry(t);
    const buyer = normalizeDedupBuyer(t.buyer?.name || '');
    const normTitle = normalizeDedupTitle(t.title || '');
    if (!normTitle) continue;
    const btKey = buyer && normTitle.length >= 6 ? `${cc}|${buyer}|${normTitle.slice(0, 72)}` : '';
    const ltKey = normTitle.length >= 20 ? `${cc}||${normTitle.slice(0, 80)}` : '';
    let matchIdx = -1;
    if (btKey && byBuyerTitle.has(btKey)) {
      const idx = byBuyerTitle.get(btKey);
      if (areDeadlinesCompatible(clusters[idx].winner.deadline_at, t.deadline_at)) matchIdx = idx;
    }
    if (matchIdx === -1 && ltKey && byLongTitle.has(ltKey)) {
      const idx = byLongTitle.get(ltKey);
      if (areDeadlinesCompatible(clusters[idx].winner.deadline_at, t.deadline_at)) matchIdx = idx;
    }
    if (matchIdx !== -1) {
      const cl = clusters[matchIdx];
      if (isBetterCanonicalTender(t, cl.winner)) {
        cl.losers.push(cl.winner);
        cl.winner = t;
      } else {
        cl.losers.push(t);
      }
      if (btKey) byBuyerTitle.set(btKey, matchIdx);
      if (ltKey) byLongTitle.set(ltKey, matchIdx);
      continue;
    }
    const idx = clusters.length;
    clusters.push({ winner: t, losers: [] });
    if (btKey) byBuyerTitle.set(btKey, idx);
    if (ltKey) byLongTitle.set(ltKey, idx);
  }

  const ops = [];
  let removed = 0;
  for (const cl of clusters) {
    if (!cl.losers.length) continue;
    const winSlug = cl.winner.slug;
    if (!cl.winner._hasAnalysis) {
      const donor = cl.losers.find((l) => l._hasAnalysis && l._analysisJson);
      if (donor) {
        ops.push(
          db
            .prepare('UPDATE live_tenders SET analysis_json = ?, analyzed_at = ? WHERE slug = ?')
            .bind(donor._analysisJson, donor._analyzedAt, winSlug)
        );
      }
    }
    for (const loser of cl.losers) {
      if (!loser.slug || loser.slug === winSlug) continue;
      ops.push(
        db.prepare('UPDATE OR IGNORE saved_tenders SET slug = ? WHERE slug = ?').bind(winSlug, loser.slug)
      );
      ops.push(db.prepare('DELETE FROM saved_tenders WHERE slug = ?').bind(loser.slug));
      ops.push(db.prepare('DELETE FROM live_tenders WHERE slug = ?').bind(loser.slug));
      removed += 1;
    }
  }

  for (let i = 0; i < ops.length; i += 40) {
    await db.batch(ops.slice(i, i + 40));
  }
  return removed;
}

export function renderDigestHtml(user, matchedTenders, appOrigin, readinessMap = {}, frequency = 'daily') {
  const unsubUrl = `${appOrigin}/api/unsubscribe?token=${encodeURIComponent(user.unsubscribe_token)}`;
  const isWeekly = frequency === 'weekly';
  const digestCamp = isWeekly ? 'weekly_digest' : 'daily_digest';
  const briefUtm = `?utm_source=briefing_email&utm_medium=email&utm_campaign=${digestCamp}&utm_content=tender_brief`;
  const wsUrl = `${appOrigin}/workspace/?utm_source=briefing_email&utm_medium=email&utm_campaign=${digestCamp}&utm_content=workspace_cta`;
  const prefsUrl = `${appOrigin}/workspace/?utm_source=briefing_email&utm_medium=email&utm_campaign=${digestCamp}&utm_content=edit_preferences`;
  const homeUrl = `${appOrigin}/?utm_source=briefing_email&utm_medium=email&utm_campaign=${digestCamp}&utm_content=header_logo`;
  const cadenceLabel = isWeekly ? 'Weekly Matched Briefing' : 'Daily Matched Briefing';

  const rows = matchedTenders
    .slice(0, 12)
    .map((t) => {
      const b = t.budget || {};
      const cur = escapeHtml(b.currency || 'EUR');
      const budgetMain =
        b.amount != null
          ? `${cur} ${Number(b.amount).toLocaleString('en-US', { maximumFractionDigits: 0 })}`
          : 'Budget not disclosed';
      const budgetSub =
        b.amount != null && b.currency && b.currency !== 'EUR' && b.amount_eur != null
          ? `~EUR ${Math.round(Number(b.amount_eur)).toLocaleString('en-US')}`
          : '';
      const dlRaw = String(t.deadline_at || '').trim();
      const daysLeft = computeUtcDaysRemaining(dlRaw);
      const dlText = /^\d{4}-\d{2}-\d{2}/.test(dlRaw)
        ? `Due ${escapeHtml(dlRaw.slice(0, 10))}${daysLeft != null && daysLeft >= 0 ? ` (${daysLeft}d left)` : ''}`
        : 'See notice';

      const href = `${appOrigin}/tender/${encodeURIComponent(t.slug)}/${briefUtm}`;
      const buyer = escapeHtml(t.buyer?.name || 'Public Authority');
      const title = escapeHtml(t.title || 'Untitled IT Tender');
      const country = escapeHtml(t.country_name || t.region || 'Public Sector');
      const rawCats = Array.isArray(t.taxonomy?.categories) ? t.taxonomy.categories.slice(0, 2) : [];
      const catStr = escapeHtml(rawCats.map(formatHumanCategory).filter(Boolean).join(', ') || 'IT & Software');
      const rd = readinessMap[t.uid] || readinessMap[t.slug];
      const verdict = rd?.verdict === 'GO' ? 'GO' : rd?.verdict === 'NO_GO_BLOCKER' ? 'BLOCKER' : (t.fit_score || 0) >= 75 ? 'GO' : 'REVIEW';
      const verdictColor = verdict === 'GO' ? '#15803D' : verdict === 'BLOCKER' ? '#B91C1C' : '#B45309';
      const excerptSource = t.executive_summary || t.analysis?.executive_summary || t.summary || '';
      const excerpt = escapeHtml(cleanEmailExcerpt(excerptSource));

      return `
      <tr>
        <td class="ledger-cell-left" valign="top" style="padding:20px 20px 20px 0;border-bottom:1px solid #D6D3C9;">
          <div style="font-size:12px;line-height:1.4;font-weight:600;color:#4B5563;margin:0 0 6px;">
            <span style="color:${verdictColor};font-weight:700;">${verdict}</span>
            <span style="color:#9CA3AF;">&nbsp;&middot;&nbsp;</span>
            <span style="color:#0B4F6C;">${country}</span>
            <span style="color:#9CA3AF;">&nbsp;&middot;&nbsp;</span>
            <span>${catStr}</span>
          </div>
          <a href="${href}" style="font-family:Georgia,'Times New Roman',serif;font-size:19px;line-height:1.32;font-weight:600;color:#111827;text-decoration:none;display:block;margin:0 0 5px;">
            ${title}
          </a>
          <div style="font-size:13px;line-height:1.45;font-weight:600;color:#111827;margin:0 0 6px;">
            ${buyer}
          </div>
          ${excerpt ? `<p style="margin:0;font-size:13.5px;line-height:1.55;color:#4B5563;">${excerpt}</p>` : ''}
        </td>
        <td class="ledger-cell-right" valign="top" align="right" width="210" style="width:210px;padding:20px 0;border-bottom:1px solid #D6D3C9;text-align:right;font-variant-numeric:tabular-nums;">
          <div style="font-size:14px;line-height:1.35;font-weight:700;color:#111827;margin:0 0 2px;">
            ${budgetMain}
          </div>
          ${budgetSub ? `<div style="font-size:12px;line-height:1.35;color:#6B7280;margin:0 0 6px;">${budgetSub}</div>` : ''}
          <div style="font-size:12.5px;line-height:1.4;color:#4B5563;margin:0 0 10px;">
            ${dlText}
          </div>
          <a href="${href}" style="font-size:13px;line-height:1.4;font-weight:600;color:#0B4F6C;text-decoration:none;white-space:nowrap;">
            View tender brief &rarr;
          </a>
        </td>
      </tr>`;
    })
    .join('');

  const cleanCompany = String(user.company_name || '').trim();
  const greeting = cleanCompany ? `Hi ${escapeHtml(cleanCompany)},` : 'Hi there,';
  const totalCnt = matchedTenders.length;
  const noun = totalCnt === 1 ? 'contract' : 'contracts';
  const overflowNote =
    totalCnt > 12
      ? `<p style="margin:14px 0 0;font-size:13px;color:#4B5563;">+ <strong style="color:#111827;">${totalCnt - 12}</strong> additional matched ${totalCnt - 12 === 1 ? 'contract' : 'contracts'} waiting in your <a href="${wsUrl}" style="color:#0B4F6C;font-weight:600;text-decoration:none;">Workspace</a>.</p>`
      : '';

  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <style>
    @media only screen and (max-width: 640px) {
      .email-shell { padding: 20px 16px !important; }
      .header-left, .header-right { display: block !important; width: 100% !important; text-align: left !important; }
      .header-right { padding-top: 8px !important; }
      .ledger-cell-left, .ledger-cell-right { display: block !important; width: 100% !important; text-align: left !important; }
      .ledger-cell-left { border-bottom: 0 !important; padding: 18px 0 8px 0 !important; }
      .ledger-cell-right { padding: 0 0 18px 0 !important; }
    }
  </style>
</head>
<body style="margin:0;padding:0;background-color:#FFFFFF;color:#111827;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;-webkit-font-smoothing:antialiased;">
  <div class="email-shell" style="max-width:820px;margin:0 auto;padding:28px 24px 40px;">
    <table width="100%" cellpadding="0" cellspacing="0" role="presentation" style="border-bottom:1px solid #D6D3C9;padding-bottom:18px;margin-bottom:22px;">
      <tr>
        <td class="header-left" valign="middle">
          <a href="${homeUrl}" style="text-decoration:none;display:inline-block;">
            <img src="${appOrigin}/logo-email.png" alt="Open IT Tenders" width="208" style="display:block;width:208px;max-width:100%;height:auto;border:0;" />
          </a>
        </td>
        <td class="header-right" valign="middle" align="right" style="text-align:right;font-size:12.5px;color:#4B5563;">
          <span>${cadenceLabel}</span>
          <span style="color:#9CA3AF;">&nbsp;&middot;&nbsp;</span>
          <a href="${wsUrl}" style="color:#0B4F6C;font-weight:600;text-decoration:none;">Workspace &rarr;</a>
        </td>
      </tr>
    </table>
    <p style="margin:0 0 8px;font-size:15px;line-height:1.55;color:#111827;">${greeting}</p>
    <p style="margin:0 0 22px;font-size:14.5px;line-height:1.6;color:#4B5563;">
      <strong style="color:#111827;">${totalCnt}</strong> newly published public IT ${noun} matched your saved markets and criteria since your last briefing. Select any contract below to inspect mandatory certifications, award weightings, deliverables, and official submission portal details.
    </p>
    <table width="100%" cellpadding="0" cellspacing="0" role="presentation" style="border-top:2px solid #111827;border-collapse:collapse;">${rows}</table>
    ${overflowNote}
    <div style="margin-top:26px;padding-bottom:24px;border-bottom:1px solid #D6D3C9;">
      <a href="${wsUrl}" style="display:inline-block;background-color:#B45309;color:#FFFFFF;font-size:14px;font-weight:600;padding:11px 20px;border-radius:6px;text-decoration:none;margin-right:16px;">
        Open Workspace
      </a>
      <a href="${prefsUrl}" style="display:inline-block;font-size:13.5px;font-weight:600;color:#0B4F6C;text-decoration:none;padding:11px 0;">
        Adjust match preferences &rarr;
      </a>
    </div>
    <table width="100%" cellpadding="0" cellspacing="0" role="presentation" style="margin-top:20px;">
      <tr>
        <td valign="top" style="font-size:13.5px;line-height:1.55;color:#4B5563;">
          Best,<br />
          <strong style="color:#111827;">Maria</strong><br />
          Open IT Tenders &middot; <a href="mailto:maria@openittenders.com" style="color:#0B4F6C;text-decoration:none;">maria@openittenders.com</a>
        </td>
        <td valign="bottom" align="right" style="text-align:right;font-size:12px;line-height:1.5;color:#6B7280;">
          Matched alert for your Open IT Tenders subscription.<br />
          <a href="${unsubUrl}" style="color:#0B4F6C;text-decoration:underline;">Unsubscribe in one click</a>
        </td>
      </tr>
    </table>
  </div>
</body>
</html>`;
}

async function sendResendEmail(env, { to, subject, html, replyTo }) {
  if (!env.RESEND_API_KEY) return { ok: false, error: 'Email delivery is not configured.' };
  const resp = await fetch('https://api.resend.com/emails', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.RESEND_API_KEY}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      from: env.FROM_EMAIL || 'Maria at Open IT Tenders <maria@mail.openittenders.com>',
      to: Array.isArray(to) ? to : [to],
      reply_to: replyTo || env.REPLY_TO_EMAIL || 'maria@openittenders.com',
      subject,
      html,
    }),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) return { ok: false, error: data.message || `Resend HTTP ${resp.status}` };
  return { ok: true, id: data.id || null };
}

function corsHeaders(request) {
  const origin = request.headers.get('Origin') || '';
  const headers = {
    'Access-Control-Allow-Methods': 'GET, POST, PATCH, PUT, DELETE, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, Authorization',
    'Access-Control-Allow-Credentials': 'true',
    Vary: 'Origin',
  };
  if (ALLOWED_ORIGINS.has(origin)) {
    headers['Access-Control-Allow-Origin'] = origin;
  }
  return headers;
}

function jsonResponse(request, status, payload, cookies = []) {
  const headers = new Headers({
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    ...corsHeaders(request),
  });
  for (const c of cookies) headers.append('Set-Cookie', c);
  return new Response(JSON.stringify(payload), { status, headers });
}

function buildAuthCookies(rawToken, maxAge = SESSION_TTL_SECONDS) {
  if (!rawToken || maxAge === 0) {
    return [
      `${SESSION_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0`,
      `${HINT_COOKIE}=; Path=/; Secure; SameSite=Lax; Max-Age=0`,
    ];
  }
  return [
    `${SESSION_COOKIE}=${rawToken}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${maxAge}`,
    `${HINT_COOKIE}=1; Path=/; Secure; SameSite=Lax; Max-Age=${maxAge}`,
  ];
}

function getCookie(request, name) {
  const raw = request.headers.get('Cookie') || '';
  for (const part of raw.split(';')) {
    const [k, ...rest] = part.trim().split('=');
    if (k === name) return rest.join('=');
  }
  return '';
}

async function createSession(env, userId) {
  const rawToken = randomToken(32);
  const tokenHash = await sha256Hex(rawToken);
  const now = new Date();
  const expires = new Date(now.getTime() + SESSION_TTL_SECONDS * 1000);
  await env.DB.prepare(
    'INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)'
  )
    .bind(tokenHash, userId, expires.toISOString(), now.toISOString())
    .run();
  return rawToken;
}

async function getAuthenticatedUser(request, env) {
  const rawToken = getCookie(request, SESSION_COOKIE);
  if (!rawToken) return null;
  const tokenHash = await sha256Hex(rawToken);
  const row = await env.DB.prepare(
    `SELECT u.id, u.email, u.company_name, u.plan_status, u.trial_ends_at, u.unsubscribe_token,
            u.stripe_customer_id, u.stripe_subscription_id, s.expires_at
     FROM sessions s
     JOIN users u ON u.id = s.user_id
     WHERE s.token_hash = ?`
  )
    .bind(tokenHash)
    .first();
  if (!row) return null;
  if (Date.parse(row.expires_at) < Date.now()) {
    await env.DB.prepare('DELETE FROM sessions WHERE token_hash = ?').bind(tokenHash).run();
    return null;
  }
  return row;
}

async function getAdminSession(request, env) {
  const rawToken = getCookie(request, SESSION_COOKIE);
  if (!rawToken) return null;
  const tokenHash = await sha256Hex(rawToken);
  const row = await env.DB.prepare(
    `SELECT u.id, u.email, u.company_name, u.totp_secret, u.totp_enabled,
            s.token_hash, s.expires_at, s.admin_2fa_verified_at
     FROM sessions s
     JOIN users u ON u.id = s.user_id
     WHERE s.token_hash = ?`
  )
    .bind(tokenHash)
    .first();
  if (!row) return null;
  if (Date.parse(row.expires_at) < Date.now()) {
    await env.DB.prepare('DELETE FROM sessions WHERE token_hash = ?').bind(tokenHash).run();
    return null;
  }
  if (!isAdminEmail(row.email, env)) return null;
  const totpEnabled = Number(row.totp_enabled || 0) === 1 && Boolean(row.totp_secret);
  const verified = Boolean(row.admin_2fa_verified_at);
  return {
    user: row,
    tokenHash,
    totpEnabled,
    needs2fa: totpEnabled && !verified,
  };
}

async function loadActiveUserApiKeys(env, userId) {
  const res = await env.DB.prepare(
    'SELECT id, key_prefix, label, last_used_at, created_at FROM api_keys WHERE user_id = ? AND revoked_at IS NULL ORDER BY created_at DESC LIMIT 10'
  )
    .bind(userId)
    .all()
    .catch(() => ({ results: [] }));
  return (res?.results || []).map((r) => ({
    id: r.id,
    key_prefix: r.key_prefix,
    label: r.label || 'Workspace Token',
    last_used_at: r.last_used_at || null,
    created_at: r.created_at,
  }));
}

async function loadUserFullState(env, userId) {
  const [prefRow, bpRow, credsRes, whRow, activeKeys] = await Promise.all([
    env.DB.prepare('SELECT * FROM preferences WHERE user_id = ?').bind(userId).first(),
    env.DB.prepare('SELECT * FROM business_profiles WHERE user_id = ?').bind(userId).first(),
    env.DB.prepare(
      `SELECT c.id, c.slug, c.label, c.category, c.market_scope, c.status
       FROM user_credentials uc
       JOIN capability_catalog c ON c.id = uc.catalog_id
       WHERE uc.user_id = ?
       ORDER BY c.label ASC`
    )
      .bind(userId)
      .all(),
    env.DB.prepare('SELECT url, active, last_webhook_sent_at, failure_count FROM subscriber_webhooks WHERE user_id = ?')
      .bind(userId)
      .first(),
    loadActiveUserApiKeys(env, userId),
  ]);

  const preferences = prefRow
    ? {
        target_markets: JSON.parse(prefRow.target_markets_json || '[]'),
        categories: JSON.parse(prefRow.categories_json || '[]'),
        min_value_eur: prefRow.min_value_eur || 0,
        min_lead_days: prefRow.min_lead_days || 0,
        must_have_keywords: prefRow.must_have_keywords || '',
        exclude_keywords: prefRow.exclude_keywords || '',
        digest_frequency: prefRow.digest_frequency || 'daily',
        last_email_sent_at: prefRow.last_email_sent_at || null,
      }
    : {
        target_markets: ['UK', 'IE', 'AU', 'CA', 'EU'],
        categories: [],
        min_value_eur: 0,
        min_lead_days: 0,
        must_have_keywords: '',
        exclude_keywords: '',
        digest_frequency: 'daily',
        last_email_sent_at: null,
      };

  const business_profile = bpRow
    ? {
        team_size: bpRow.team_size || '',
        annual_revenue_band: bpRow.annual_revenue_band || '',
        entity_countries: JSON.parse(bpRow.entity_countries_json || '[]'),
        open_to_consortium: Boolean(bpRow.open_to_consortium),
      }
    : {
        team_size: '',
        annual_revenue_band: '',
        entity_countries: [],
        open_to_consortium: true,
      };

  const savedRes = await env.DB.prepare(
    'SELECT slug FROM saved_tenders WHERE user_id = ? ORDER BY created_at DESC LIMIT 200'
  )
    .bind(userId)
    .all()
    .catch(() => ({ results: [] }));

  return {
    preferences,
    business_profile,
    credentials: credsRes?.results || [],
    saved_slugs: (savedRes?.results || []).map((r) => r.slug),
    webhook: whRow
      ? {
          url: whRow.url,
          active: Boolean(whRow.active),
          last_webhook_sent_at: whRow.last_webhook_sent_at || null,
          failure_count: whRow.failure_count || 0,
        }
      : null,
    api_keys: activeKeys,
    max_active_keys: MAX_ACTIVE_API_KEYS,
    api_key: activeKeys[0] || null,
  };
}

async function saveUserCredentials(env, userId, catalogIds = [], suggestedLabels = []) {
  const nowIso = new Date().toISOString();
  const finalIds = new Set(
    (Array.isArray(catalogIds) ? catalogIds : [])
      .map((x) => String(x || '').trim())
      .filter((x) => x.length > 0 && x.length <= 64)
  );

  for (const rawLabel of Array.isArray(suggestedLabels) ? suggestedLabels.slice(0, 15) : []) {
    const label = String(rawLabel || '').trim().slice(0, 100);
    if (label.length < 2) continue;
    const slug = slugify(label);
    if (!slug) continue;
    let existing = await env.DB.prepare('SELECT id FROM capability_catalog WHERE slug = ?').bind(slug).first();
    if (existing) {
      finalIds.add(existing.id);
    } else {
      const cid = `usr_${randomToken(8)}`;
      await env.DB.prepare(
        `INSERT INTO capability_catalog (id, slug, label, category, market_scope, match_patterns_json, status, usage_count, created_by_user_id, created_at)
         VALUES (?, ?, ?, 'certification', 'GLOBAL', ?, 'user_suggested', 1, ?, ?)`
      )
        .bind(cid, slug, label, JSON.stringify([label.toLowerCase()]), userId, nowIso)
        .run();
      finalIds.add(cid);
    }
  }

  await env.DB.prepare('DELETE FROM user_credentials WHERE user_id = ?').bind(userId).run();
  for (const cid of finalIds) {
    await env.DB.prepare('INSERT OR IGNORE INTO user_credentials (user_id, catalog_id, created_at) VALUES (?, ?, ?)')
      .bind(userId, cid, nowIso)
      .run();
    await env.DB.prepare('UPDATE capability_catalog SET usage_count = usage_count + 1 WHERE id = ?')
      .bind(cid)
      .run();
  }
}

async function issueMagicLink(env, userId, appOrigin, utmCampaign = '') {
  const rawToken = randomToken(32);
  const tokenHash = await sha256Hex(rawToken);
  const now = new Date();
  const expires = new Date(now.getTime() + MAGIC_LINK_TTL_MS);
  await env.DB.prepare(
    'INSERT INTO magic_links (token_hash, user_id, purpose, expires_at, created_at) VALUES (?, ?, ?, ?, ?)'
  )
    .bind(tokenHash, userId, 'login', expires.toISOString(), now.toISOString())
    .run();
  // Always on root domain openittenders.com — never api.* subdomain!
  const camp = sanitizeUtmToken(utmCampaign, 48);
  const utmTail = camp
    ? `&utm_source=transactional_email&utm_medium=email&utm_campaign=${encodeURIComponent(camp)}`
    : '';
  return `${appOrigin}/signin/?token=${encodeURIComponent(rawToken)}${utmTail}`;
}

async function verifyStripeSignature(rawBody, sigHeader, secret) {
  if (!sigHeader || !secret) return false;
  const parts = {};
  for (const kv of sigHeader.split(',')) {
    const [k, v] = kv.trim().split('=');
    if (k && v) parts[k] = v;
  }
  const ts = parseInt(parts.t || '0', 10);
  if (!ts || Math.abs(Math.floor(Date.now() / 1000) - ts) > 300) return false;
  const expected = await hmacSha256Hex(secret, `${ts}.${rawBody}`);
  return constantTimeEqual(expected, parts.v1 || '');
}

async function createStripeCheckout(env, user, appOrigin) {
  if (!env.STRIPE_SECRET_KEY || !env.STRIPE_PRICE_ID_PRO) {
    return { configured: false, url: null };
  }
  const form = new URLSearchParams();
  form.set('mode', 'subscription');
  form.set('line_items[0][price]', env.STRIPE_PRICE_ID_PRO);
  form.set('line_items[0][quantity]', '1');
  form.set('subscription_data[trial_period_days]', '3');
  form.set('subscription_data[metadata][user_id]', user.id);
  if (user.referred_by) {
    form.set('metadata[referred_by]', user.referred_by);
    form.set('subscription_data[metadata][referred_by]', user.referred_by);
  }
  form.set('client_reference_id', user.id);
  form.set('success_url', `${appOrigin}/workspace/?welcome=1`);
  form.set('cancel_url', `${appOrigin}/#access`);
  form.set('allow_promotion_codes', 'true');
  if (user.stripe_customer_id) {
    form.set('customer', user.stripe_customer_id);
  } else {
    form.set('customer_email', user.email);
  }

  const resp = await fetch('https://api.stripe.com/v1/checkout/sessions', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${env.STRIPE_SECRET_KEY}`,
      'Content-Type': 'application/x-www-form-urlencoded',
    },
    body: form.toString(),
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || !data.url) {
    throw new Error(data.error?.message || `Stripe Checkout HTTP ${resp.status}`);
  }
  return { configured: true, url: data.url, sessionId: data.id };
}

async function verifyTurnstile(request, env, token) {
  if (!env.TURNSTILE_SECRET_KEY) return true;
  const origin = request.headers.get('Origin') || '';
  if (origin.startsWith('http://127.0.0.1') || origin.startsWith('http://localhost')) {
    return true;
  }
  const clean = String(token || '').trim();
  if (!clean) return false;
  const form = new URLSearchParams();
  form.set('secret', env.TURNSTILE_SECRET_KEY);
  form.set('response', clean);
  const ip = request.headers.get('CF-Connecting-IP');
  if (ip) form.set('remoteip', ip);
  const resp = await fetch('https://challenges.cloudflare.com/turnstile/v0/siteverify', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: form.toString(),
  });
  const data = await resp.json().catch(() => ({}));
  return Boolean(data?.success);
}

async function readJsonBody(request) {
  const text = await request.text();
  if (!text || text.length > 1000000) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

async function readInternalBatchJsonBody(request, maxChars = 10_000_000) {
  const text = await request.text();
  if (!text) {
    return { ok: false, status: 400, error: 'Request body is empty.' };
  }
  if (text.length > maxChars) {
    return { ok: false, status: 413, error: `Payload exceeds ${maxChars} character limit (${text.length}).` };
  }
  try {
    const data = JSON.parse(text);
    if (!data || typeof data !== 'object') {
      return { ok: false, status: 400, error: 'JSON body must be an object.' };
    }
    return { ok: true, data };
  } catch {
    return { ok: false, status: 400, error: 'Malformed JSON body.' };
  }
}

function checkInternalAuth(request, env) {
  const authHeader = request.headers.get('Authorization') || '';
  const provided = authHeader.startsWith('Bearer ') ? authHeader.slice(7).trim() : '';
  return Boolean(env.INTERNAL_DIGEST_SECRET && constantTimeEqual(provided, env.INTERNAL_DIGEST_SECRET));
}

export default {
  async fetch(request, env) {
    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: corsHeaders(request) });
    }

    const url = new URL(request.url);
    const path = url.pathname;
    const appOrigin = (env.APP_ORIGIN || 'https://openittenders.com').replace(/\/$/, '');

    try {
      // 1. Health
      if (request.method === 'GET' && path === '/api/health') {
        return jsonResponse(request, 200, { ok: true, service: 'open-it-tenders-api' });
      }

      // 1b. Public-Safe Active Tender Snapshot for Build-Time Static Sync (Zero subscriber/analysis data, Enriched & English only)
      if (request.method === 'GET' && path === '/api/public/active-snapshot') {
        const { results } = await env.DB.prepare(
          "SELECT slug, uid, region, country_code, title, buyer_name, deadline_at, budget_eur, score, payload_json, updated_at FROM live_tenders WHERE analysis_json IS NOT NULL AND analysis_json != '' ORDER BY score DESC, updated_at DESC"
        ).all();

        const now = new Date();
        const todayUtcMs = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());

        const candidates = [];
        let latestUpdated = '';

        for (const r of results || []) {
          let p = {};
          try {
            p = JSON.parse(r.payload_json || '{}');
          } catch {
            p = {};
          }
          const region = String(p.region || r.region || 'OTHER').toUpperCase();
          const title = String(p.title || r.title || '').trim();
          const summary = String(p.summary || '').trim();
          if (isNonEnglishNotice(title, summary)) {
            continue;
          }

          const deadlineRaw = p.deadline_at || r.deadline_at || null;
          let daysRemaining = null;
          if (deadlineRaw) {
            const m = String(deadlineRaw).match(/^(\d{4})-(\d{2})-(\d{2})/);
            if (m) {
              const dlUtcMs = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
              daysRemaining = Math.round((dlUtcMs - todayUtcMs) / 86400000);
            }
          }
          if (daysRemaining !== null && daysRemaining < 0) {
            continue;
          }

          const cats = Array.isArray(p.taxonomy?.categories) ? p.taxonomy.categories : [];
          const upd = String(r.updated_at || '');
          if (upd > latestUpdated) latestUpdated = upd;

          const budgetObj =
            p.budget ||
            (r.budget_eur != null ? { amount: r.budget_eur, currency: 'EUR', amount_eur: r.budget_eur } : null);
          const rawScore = Number(p.fit_score ?? p.score ?? r.score ?? 0);
          const hasDisclosed = Number(budgetObj?.amount_eur || budgetObj?.amount || 0) > 0;
          const computedFit =
            rawScore > 0
              ? rawScore
              : 55 + (hasDisclosed ? 22 : 0) + (daysRemaining !== null && daysRemaining >= 7 ? 10 : 0) + (['UK', 'IE', 'CA', 'AU'].includes(region) ? 5 : 0);

          candidates.push({
            uid: p.uid || r.uid,
            slug: p.slug || r.slug,
            title,
            summary,
            region,
            country_code: p.country_code || r.country_code || '',
            country_name: p.country_name || '',
            language: p.language || 'en',
            buyer: p.buyer || { name: r.buyer_name || 'Public Buyer' },
            budget: budgetObj,
            published_at: p.published_at || null,
            deadline_at: deadlineRaw,
            days_remaining: daysRemaining,
            portal_url: p.portal_url || '',
            taxonomy: { categories: cats },
            fit_score: computedFit,
            verdict: p.verdict || (computedFit >= 78 ? 'STRONG_GO' : 'REVIEW'),
            first_seen_at: p.first_seen_at || null,
          });
        }

        const tenders = deduplicateTenderRecords(candidates);
        const countsByRegion = {};
        const countsByCategory = {};
        for (const t of tenders) {
          const regKey = String(t.region || 'other').toLowerCase();
          countsByRegion[regKey] = (countsByRegion[regKey] || 0) + 1;
          for (const c of t.taxonomy?.categories || []) {
            countsByCategory[c] = (countsByCategory[c] || 0) + 1;
          }
        }

        tenders.sort((a, b) => (b.fit_score - a.fit_score) || String(b.published_at || '').localeCompare(String(a.published_at || '')));

        const generatedAt = latestUpdated || now.toISOString();
        return jsonResponse(request, 200, {
          ok: true,
          manifest: {
            schema_version: '1.0',
            generated_at: generatedAt,
            total_active: tenders.length,
            counts_by_region: countsByRegion,
            counts_by_category: countsByCategory,
          },
          tenders,
        });
      }

      // 1e. First-Party Zero-Cookie Aggregate UTM Click Counter (no PII, no cookies, no IP stored)
      if (request.method === 'POST' && path === '/api/track/utm') {
        const ua = request.headers.get('User-Agent') || '';
        if (isBotPreviewUserAgent(ua)) {
          return jsonResponse(request, 200, { ok: true, skipped: 'bot' });
        }
        const body = await readJsonBody(request);
        const utmSource = sanitizeUtmToken(body?.utm_source, 48);
        if (!utmSource) {
          return jsonResponse(request, 200, { ok: true, skipped: 'empty' });
        }
        const utmMedium = sanitizeUtmToken(body?.utm_medium, 48);
        const utmCampaign = sanitizeUtmToken(body?.utm_campaign, 64);
        const utmContent = sanitizeUtmToken(body?.utm_content, 64);
        const targetGroup = classifyUtmTargetGroup(body?.path || '/');
        const nowIso = new Date().toISOString();
        const dayUtc = nowIso.slice(0, 10);
        await env.DB.prepare(
          `INSERT INTO utm_daily_stats (day_utc, utm_source, utm_medium, utm_campaign, utm_content, target_group, clicks, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, 1, ?)
           ON CONFLICT(day_utc, utm_source, utm_medium, utm_campaign, utm_content, target_group)
           DO UPDATE SET clicks = utm_daily_stats.clicks + 1, updated_at = excluded.updated_at`
        )
          .bind(dayUtc, utmSource, utmMedium, utmCampaign, utmContent, targetGroup, nowIso)
          .run()
          .catch(() => null);
        return jsonResponse(request, 200, { ok: true });
      }

      // 2. Trial / Subscription Onboarding (saves preferences + business profile + credentials -> returns Stripe 3-day trial URL if configured)
      if (request.method === 'POST' && path === '/api/trial-signup') {
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });
        if (String(body.website || '').trim()) return jsonResponse(request, 200, { ok: true });
        if (!(await verifyTurnstile(request, env, body.turnstile_token))) {
          return jsonResponse(request, 403, { error: 'Please complete the security check and try again.' });
        }

        const email = String(body.work_email || body.email || '').trim().toLowerCase();
        const company = String(body.company || '').trim().slice(0, 140);
        if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
          return jsonResponse(request, 400, { error: 'Please enter a valid work email address.' });
        }
        if (!company) {
          return jsonResponse(request, 400, { error: 'Please enter your company or agency name.' });
        }

        const targetMarkets = Array.isArray(body.target_markets)
          ? body.target_markets.map(normalizeMarketCode).filter(Boolean).slice(0, 10)
          : ['UK', 'IE', 'AU', 'CA', 'EU'];
        const categories = Array.isArray(body.categories)
          ? body.categories.map(normalizeCategorySlug).filter(Boolean).slice(0, 15)
          : [];
        const minValueEur = parseMinValueEur(body.min_value ?? body.min_value_eur);
        const minLeadDays = parseMinLeadDays(body.min_lead_time ?? body.min_lead_days);
        const mustHaveKeywords = String(body.keywords || body.must_have_keywords || '').trim().slice(0, 300);
        const excludeKeywords = String(body.exclude_keywords || '').trim().slice(0, 300);
        const rawRef = String(body.referred_by || '').trim().toLowerCase();
        const candidateRef = /^[a-z0-9_-]{2,48}$/.test(rawRef) ? rawRef : '';
        let verifiedRef = '';
        if (candidateRef) {
          try {
            const partner = await env.DB.prepare(
              "SELECT code, email, domain, status FROM partners WHERE code = ? AND status = 'active'"
            )
              .bind(candidateRef)
              .first();
            if (partner && !isSelfReferral(email, partner)) {
              verifiedRef = partner.code;
            }
          } catch (partnerErr) {
            console.error('Partner lookup skipped:', partnerErr);
          }
        }

        const now = new Date();
        const nowIso = now.toISOString();
        const trialEndsIso = new Date(now.getTime() + 1000 * 60 * 60 * 24 * 3).toISOString();

        const rawAcqSource = sanitizeUtmToken(body.utm_source, 48);
        const acqSource = rawAcqSource && !isLifecycleUtmSource(rawAcqSource) ? rawAcqSource : null;
        const acqMedium = acqSource ? sanitizeUtmToken(body.utm_medium, 48) || null : null;
        const acqCampaign = acqSource ? sanitizeUtmToken(body.utm_campaign, 64) || null : null;

        let existing = await env.DB.prepare(
          'SELECT id, plan_status, stripe_customer_id, referred_by, utm_source FROM users WHERE email = ?'
        )
          .bind(email)
          .first();

        let userId;
        const stripeEnabled = Boolean(env.STRIPE_SECRET_KEY && env.STRIPE_PRICE_ID_PRO);
        const initialPlan = stripeEnabled ? 'pending_checkout' : 'trial';
        const effectiveReferredBy = (existing?.referred_by || verifiedRef || '').trim();

        if (existing) {
          userId = existing.id;
          if (!existing.referred_by && verifiedRef) {
            await env.DB.prepare('UPDATE users SET company_name = ?, referred_by = ?, updated_at = ? WHERE id = ?')
              .bind(company, verifiedRef, nowIso, userId)
              .run();
          } else {
            await env.DB.prepare('UPDATE users SET company_name = ?, updated_at = ? WHERE id = ?')
              .bind(company, nowIso, userId)
              .run();
          }
          if (!existing.utm_source && acqSource) {
            await env.DB.prepare('UPDATE users SET utm_source = ?, utm_medium = ?, utm_campaign = ? WHERE id = ?')
              .bind(acqSource, acqMedium, acqCampaign, userId)
              .run()
              .catch(() => null);
          }
        } else {
          userId = crypto.randomUUID();
          await env.DB.prepare(
            `INSERT INTO users (id, email, company_name, auth_provider, plan_status, trial_ends_at, unsubscribe_token, referred_by, utm_source, utm_medium, utm_campaign, created_at, updated_at)
             VALUES (?, ?, ?, 'email', ?, ?, ?, ?, ?, ?, ?, ?, ?)`
          )
            .bind(
              userId,
              email,
              company,
              initialPlan,
              trialEndsIso,
              randomToken(24),
              verifiedRef || null,
              acqSource,
              acqMedium,
              acqCampaign,
              nowIso,
              nowIso
            )
            .run();
        }

        await env.DB.prepare(
          `INSERT INTO preferences (user_id, target_markets_json, categories_json, min_value_eur, min_lead_days, must_have_keywords, exclude_keywords, digest_frequency, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'daily', ?)
           ON CONFLICT(user_id) DO UPDATE SET
             target_markets_json = excluded.target_markets_json,
             categories_json = excluded.categories_json,
             min_value_eur = excluded.min_value_eur,
             min_lead_days = excluded.min_lead_days,
             must_have_keywords = excluded.must_have_keywords,
             exclude_keywords = excluded.exclude_keywords,
             updated_at = excluded.updated_at`
        )
          .bind(userId, JSON.stringify(targetMarkets), JSON.stringify(categories), minValueEur, minLeadDays, mustHaveKeywords, excludeKeywords, nowIso)
          .run();

        if (body.business_profile && typeof body.business_profile === 'object') {
          const bp = body.business_profile;
          const entities = Array.isArray(bp.entity_countries)
            ? bp.entity_countries.map(normalizeMarketCode).filter(Boolean).slice(0, 10)
            : targetMarkets;
          await env.DB.prepare(
            `INSERT INTO business_profiles (user_id, team_size, annual_revenue_band, entity_countries_json, open_to_consortium, updated_at)
             VALUES (?, ?, ?, ?, ?, ?)
             ON CONFLICT(user_id) DO UPDATE SET
               team_size = excluded.team_size,
               annual_revenue_band = excluded.annual_revenue_band,
               entity_countries_json = excluded.entity_countries_json,
               open_to_consortium = excluded.open_to_consortium,
               updated_at = excluded.updated_at`
          )
            .bind(
              userId,
              String(bp.team_size || '').slice(0, 40),
              String(bp.annual_revenue_band || '').slice(0, 40),
              JSON.stringify(entities),
              bp.open_to_consortium === false ? 0 : 1,
              nowIso
            )
            .run();
        }

        if (Array.isArray(body.credential_ids) || Array.isArray(body.suggested_credentials)) {
          await saveUserCredentials(env, userId, body.credential_ids, body.suggested_credentials);
        }

        const sessionToken = await createSession(env, userId);

        // If Stripe is configured, redirect user directly to Stripe 3-day free trial Checkout!
        if (stripeEnabled && (!existing || existing.plan_status !== 'pro')) {
          const checkout = await createStripeCheckout(
            env,
            { id: userId, email, stripe_customer_id: existing?.stripe_customer_id || null, referred_by: effectiveReferredBy },
            appOrigin
          );
          return jsonResponse(
            request,
            200,
            { ok: true, checkout_url: checkout.url, plan_status: initialPlan },
            buildAuthCookies(sessionToken)
          );
        }

        // Otherwise send welcome + same-origin sign-in link from Maria immediately
        const signInUrl = await issueMagicLink(env, userId, appOrigin, 'welcome_trial');
        await sendResendEmail(env, {
          to: email,
          subject: 'Your Open IT Tenders matched workspace is ready',
          html: `<div style="background:#FFFFFF;color:#111827;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
            <div style="max-width:680px;margin:0 auto;padding:28px 24px 36px;">
              <div style="border-bottom:1px solid #D6D3C9;padding-bottom:18px;margin-bottom:22px;">
                <img src="${appOrigin}/logo-email.png" alt="Open IT Tenders" width="208" style="display:block;width:208px;height:auto;border:0;" />
              </div>
              <p style="margin:0 0 14px;font-size:15px;">Hi ${escapeHtml(company)},</p>
              <p style="margin:0 0 20px;font-size:15px;line-height:1.6;color:#4B5563;">Your matched IT tender feed is active for <strong style="color:#111827;">${escapeHtml(targetMarkets.join(', '))}</strong>. Open your Workspace below to refine criteria, add certifications, or configure automated deliveries.</p>
              <a href="${signInUrl}" style="display:inline-block;background:#B45309;color:#FFFFFF;font-size:14px;font-weight:600;padding:11px 20px;border-radius:6px;text-decoration:none;">Open Workspace</a>
              <p style="margin:26px 0 0;padding-top:18px;border-top:1px solid #D6D3C9;font-size:13.5px;line-height:1.55;color:#4B5563;">Best,<br/><strong style="color:#111827;">Maria</strong><br/>Open IT Tenders &middot; maria@openittenders.com</p>
            </div>
          </div>`,
        });

        return jsonResponse(
          request,
          200,
          { ok: true, plan_status: existing ? existing.plan_status : 'trial', workspace_url: `${appOrigin}/workspace/?welcome=1` },
          buildAuthCookies(sessionToken)
        );
      }

      // 3. Contact form
      if (request.method === 'POST' && path === '/api/contact') {
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });
        if (String(body.website || '').trim()) return jsonResponse(request, 200, { ok: true });
        if (!(await verifyTurnstile(request, env, body.turnstile_token))) {
          return jsonResponse(request, 403, { error: 'Please complete the security check and try again.' });
        }

        const name = String(body.name || '').trim().slice(0, 120);
        const email = String(body.work_email || body.email || '').trim().toLowerCase();
        const company = String(body.company || '').trim().slice(0, 140);
        const topic = String(body.topic || 'General question').trim().slice(0, 100);
        const message = String(body.message || '').trim().slice(0, 2000);
        if (!name || !email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || !message) {
          return jsonResponse(request, 400, { error: 'Please complete your name, valid work email, and message.' });
        }

        await env.DB.prepare(
          'INSERT INTO contact_messages (id, name, email, company, topic, message, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)'
        )
          .bind(crypto.randomUUID(), name, email, company, topic, message, new Date().toISOString())
          .run();

        await sendResendEmail(env, {
          to: env.SUPPORT_EMAIL || 'support@openittenders.com',
          replyTo: email,
          subject: `[Open IT Tenders Contact] ${topic} - ${name}`,
          html: `<p><strong>Name:</strong> ${escapeHtml(name)}</p>
                 <p><strong>Email:</strong> ${escapeHtml(email)}</p>
                 <p><strong>Company:</strong> ${escapeHtml(company || 'N/A')}</p>
                 <p><strong>Topic:</strong> ${escapeHtml(topic)}</p>
                 <p><strong>Message:</strong><br/>${escapeHtml(message).replace(/\n/g, '<br/>')}</p>`,
        });
        return jsonResponse(request, 200, { ok: true });
      }

      // 4. Email + Password Registration
      if (request.method === 'POST' && path === '/api/auth/register') {
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });
        if (String(body.website || '').trim()) return jsonResponse(request, 200, { ok: true });
        if (!(await verifyTurnstile(request, env, body.turnstile_token))) {
          return jsonResponse(request, 403, { error: 'Please complete the security check and try again.' });
        }
        const email = String(body.email || '').trim().toLowerCase();
        const password = String(body.password || '');
        const company = String(body.company || '').trim().slice(0, 140);
        if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
          return jsonResponse(request, 400, { error: 'Please enter a valid work email.' });
        }
        if (password.length < 8 || password.length > 128) {
          return jsonResponse(request, 400, { error: 'Password must be at least 8 characters.' });
        }
        const existing = await env.DB.prepare('SELECT id, password_hash FROM users WHERE email = ?').bind(email).first();
        if (existing && existing.password_hash) {
          return jsonResponse(request, 409, { error: 'An account with this email already exists. Please sign in.' });
        }
        const pwHash = await hashPassword(password);
        const nowIso = new Date().toISOString();
        const trialEndsIso = new Date(Date.now() + 1000 * 60 * 60 * 24 * 3).toISOString();
        let userId;
        if (existing) {
          userId = existing.id;
          await env.DB.prepare('UPDATE users SET password_hash = ?, company_name = COALESCE(NULLIF(?, ""), company_name), updated_at = ? WHERE id = ?')
            .bind(pwHash, company, nowIso, userId)
            .run();
        } else {
          userId = crypto.randomUUID();
          await env.DB.prepare(
            `INSERT INTO users (id, email, password_hash, company_name, auth_provider, plan_status, trial_ends_at, unsubscribe_token, created_at, updated_at)
             VALUES (?, ?, ?, ?, 'email', 'trial', ?, ?, ?, ?)`
          )
            .bind(userId, email, pwHash, company, trialEndsIso, randomToken(24), nowIso, nowIso)
            .run();
          await env.DB.prepare('INSERT OR IGNORE INTO preferences (user_id, updated_at) VALUES (?, ?)').bind(userId, nowIso).run();
        }
        const sessionToken = await createSession(env, userId);
        return jsonResponse(request, 200, { ok: true, email }, buildAuthCookies(sessionToken));
      }

      // 5. Email + Password Login
      if (request.method === 'POST' && path === '/api/auth/login') {
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });
        if (String(body.website || '').trim()) return jsonResponse(request, 200, { ok: true });
        if (!(await verifyTurnstile(request, env, body.turnstile_token))) {
          return jsonResponse(request, 403, { error: 'Please complete the security check and try again.' });
        }
        const email = String(body.email || '').trim().toLowerCase();
        const password = String(body.password || '');
        const user = await env.DB.prepare('SELECT id, email, password_hash FROM users WHERE email = ?').bind(email).first();
        if (!user || !(await verifyPassword(password, user.password_hash))) {
          return jsonResponse(request, 401, { error: 'Invalid email or password.' });
        }
        const sessionToken = await createSession(env, user.id);
        return jsonResponse(request, 200, { ok: true, email: user.email }, buildAuthCookies(sessionToken));
      }

      // 6. Password Recovery / Sign-In Link (Turnstile + 2-min / 3-per-hour D1 cooldown to protect Resend credits)
      if (request.method === 'POST' && path === '/api/auth/magic-link') {
        const body = await readJsonBody(request);
        if (String(body?.website || '').trim()) return jsonResponse(request, 200, { ok: true });
        if (!(await verifyTurnstile(request, env, body?.turnstile_token))) {
          return jsonResponse(request, 403, { error: 'Please complete the security check and try again.' });
        }
        const email = String(body?.email || '').trim().toLowerCase();
        if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
          return jsonResponse(request, 400, { error: 'Please enter a valid work email.' });
        }
        const user = await env.DB.prepare('SELECT id FROM users WHERE email = ?').bind(email).first();
        if (user) {
          const twoMinAgo = new Date(Date.now() - 1000 * 60 * 2).toISOString();
          const oneHourAgo = new Date(Date.now() - 1000 * 60 * 60).toISOString();
          const recent = await env.DB.prepare(
            'SELECT COUNT(*) AS cnt, MAX(created_at) AS latest FROM magic_links WHERE user_id = ? AND created_at > ?'
          )
            .bind(user.id, oneHourAgo)
            .first();
          if ((recent?.cnt || 0) < 3 && (!recent?.latest || recent.latest < twoMinAgo)) {
            const link = await issueMagicLink(env, user.id, appOrigin, 'magic_signin');
            await sendResendEmail(env, {
              to: email,
              subject: 'Reset your access to Open IT Tenders',
              html: `<div style="background:#FFFFFF;color:#111827;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
                <div style="max-width:680px;margin:0 auto;padding:28px 24px 36px;">
                  <div style="border-bottom:1px solid #D6D3C9;padding-bottom:18px;margin-bottom:22px;">
                    <img src="${appOrigin}/logo-email.png" alt="Open IT Tenders" width="208" style="display:block;width:208px;height:auto;border:0;" />
                  </div>
                  <p style="margin:0 0 18px;font-size:15px;line-height:1.6;color:#374151;">Select the button below to sign in to your Open IT Tenders Workspace (link valid for 30 minutes):</p>
                  <a href="${link}" style="display:inline-block;background:#B45309;color:#FFFFFF;padding:11px 20px;border-radius:6px;text-decoration:none;font-weight:600;font-size:14px;">Sign in to Open IT Tenders</a>
                </div>
              </div>`,
            });
          }
        }
        return jsonResponse(request, 200, { ok: true });
      }

      // 7. Verify Magic Sign-In Token (called via POST from /signin/?token=... — no email 302 redirect!)
      if (request.method === 'POST' && path === '/api/auth/verify') {
        const body = await readJsonBody(request);
        const rawToken = String(body?.token || '').trim();
        if (!rawToken) return jsonResponse(request, 400, { error: 'Missing sign-in token.' });
        const tokenHash = await sha256Hex(rawToken);
        const link = await env.DB.prepare('SELECT token_hash, user_id, expires_at, used_at FROM magic_links WHERE token_hash = ?')
          .bind(tokenHash)
          .first();
        if (!link || link.used_at || Date.parse(link.expires_at) < Date.now()) {
          return jsonResponse(request, 400, { error: 'This sign-in link has expired. Please request a fresh link.' });
        }
        await env.DB.prepare('UPDATE magic_links SET used_at = ? WHERE token_hash = ?')
          .bind(new Date().toISOString(), tokenHash)
          .run();
        const sessionToken = await createSession(env, link.user_id);
        return jsonResponse(request, 200, { ok: true }, buildAuthCookies(sessionToken));
      }

      // 8. Logout
      if (request.method === 'POST' && path === '/api/auth/logout') {
        const rawToken = getCookie(request, SESSION_COOKIE);
        if (rawToken) {
          const tokenHash = await sha256Hex(rawToken);
          await env.DB.prepare('DELETE FROM sessions WHERE token_hash = ?').bind(tokenHash).run();
        }
        return jsonResponse(request, 200, { ok: true }, buildAuthCookies('', 0));
      }

      // 9. Get Current User + Preferences + Business Profile + Credentials + Webhook + API Key
      // 7b. Set or Update Password (authenticated subscriber inside Workspace -> Account & Billing)
      if (request.method === 'POST' && path === '/api/auth/set-password') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const password = String(body?.password || '');
        if (password.length < 8 || password.length > 128) {
          return jsonResponse(request, 400, { error: 'Password must be at least 8 characters.' });
        }
        const pwHash = await hashPassword(password);
        await env.DB.prepare('UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?')
          .bind(pwHash, new Date().toISOString(), user.id)
          .run();
        return jsonResponse(request, 200, { ok: true });
      }

      if (request.method === 'GET' && path === '/api/me') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 200, { authenticated: false }, buildAuthCookies('', 0));
        const state = await loadUserFullState(env, user.id);
        let connectorInfo = null;
        if (user.plan_status === 'pro') {
          const quota = await getMcpQuotaUsage(env, user.id);
          connectorInfo = buildProConnectorInfo(appOrigin, quota);
        }
        return jsonResponse(request, 200, {
          authenticated: true,
          user: {
            id: user.id,
            email: user.email,
            company_name: user.company_name,
            plan_status: user.plan_status,
            trial_ends_at: user.trial_ends_at,
            has_billing: Boolean(user.stripe_customer_id),
          },
          ...state,
          ...(connectorInfo ? { connector_info: connectorInfo } : {}),
        });
      }

      // 10. Update Preferences (with 5/day anti-category-walking cap when an active API token exists)
      if (request.method === 'PATCH' && path === '/api/preferences') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in to save preferences.' });
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });
        const nowIso = new Date().toISOString();
        const todayUtc = nowIso.slice(0, 10);

        const rawPrefRow = await env.DB.prepare('SELECT pref_updates_today, pref_updates_day FROM preferences WHERE user_id = ?')
          .bind(user.id)
          .first()
          .catch(() => null);
        const state = await loadUserFullState(env, user.id);
        const cur = state.preferences;

        const editsToday = rawPrefRow?.pref_updates_day === todayUtc ? Number(rawPrefRow?.pref_updates_today || 0) : 0;
        if (state.api_key && editsToday >= MAX_PREF_EDITS_PER_DAY) {
          await env.DB.prepare(
            'INSERT INTO security_alerts (id, user_id, email, event_type, detail, created_at) VALUES (?, ?, ?, ?, ?, ?)'
          )
            .bind(
              crypto.randomUUID(),
              user.id,
              user.email || '',
              'preference_walk_throttled',
              `Blocked >${MAX_PREF_EDITS_PER_DAY} preference updates in 1 UTC day while workspace token is active.`,
              nowIso
            )
            .run()
            .catch(() => null);
          return jsonResponse(request, 429, {
            error: `Match criteria can be updated up to ${MAX_PREF_EDITS_PER_DAY} times per day while a private workspace token is active.`,
          });
        }

        const targetMarkets = Array.isArray(body.target_markets)
          ? body.target_markets.map(normalizeMarketCode).filter(Boolean).slice(0, 10)
          : cur.target_markets;
        const categories = Array.isArray(body.categories)
          ? body.categories.map(normalizeCategorySlug).filter(Boolean).slice(0, 15)
          : cur.categories;
        const minValueEur =
          body.min_value_eur !== undefined || body.min_value !== undefined
            ? parseMinValueEur(body.min_value_eur ?? body.min_value)
            : cur.min_value_eur;
        const minLeadDays =
          body.min_lead_days !== undefined || body.min_lead_time !== undefined
            ? parseMinLeadDays(body.min_lead_days ?? body.min_lead_time)
            : cur.min_lead_days;
        const mustHave = body.must_have_keywords !== undefined ? String(body.must_have_keywords).trim().slice(0, 300) : cur.must_have_keywords;
        const exclude = body.exclude_keywords !== undefined ? String(body.exclude_keywords).trim().slice(0, 300) : cur.exclude_keywords;
        const freq = ['daily', 'weekly', 'paused'].includes(body.digest_frequency) ? body.digest_frequency : cur.digest_frequency;

        const nextEditCount = editsToday + 1;
        await env.DB.prepare(
          `INSERT INTO preferences (user_id, target_markets_json, categories_json, min_value_eur, min_lead_days, must_have_keywords, exclude_keywords, digest_frequency, pref_updates_today, pref_updates_day, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             target_markets_json = excluded.target_markets_json,
             categories_json = excluded.categories_json,
             min_value_eur = excluded.min_value_eur,
             min_lead_days = excluded.min_lead_days,
             must_have_keywords = excluded.must_have_keywords,
             exclude_keywords = excluded.exclude_keywords,
             digest_frequency = excluded.digest_frequency,
             pref_updates_today = excluded.pref_updates_today,
             pref_updates_day = excluded.pref_updates_day,
             updated_at = excluded.updated_at`
        )
          .bind(
            user.id,
            JSON.stringify(targetMarkets),
            JSON.stringify(categories),
            minValueEur,
            minLeadDays,
            mustHave,
            exclude,
            freq,
            nextEditCount,
            todayUtc,
            nowIso
          )
          .run();

        return jsonResponse(request, 200, { ok: true });
      }

      // 11. Update Business Profile & Credentials (supports crowdsourced suggestions!)
      if (request.method === 'PATCH' && path === '/api/business-profile') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in to update your business profile.' });
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });

        const nowIso = new Date().toISOString();
        const entities = Array.isArray(body.entity_countries)
          ? body.entity_countries.map(normalizeMarketCode).filter(Boolean).slice(0, 10)
          : [];

        await env.DB.prepare(
          `INSERT INTO business_profiles (user_id, team_size, annual_revenue_band, entity_countries_json, open_to_consortium, updated_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             team_size = excluded.team_size,
             annual_revenue_band = excluded.annual_revenue_band,
             entity_countries_json = excluded.entity_countries_json,
             open_to_consortium = excluded.open_to_consortium,
             updated_at = excluded.updated_at`
        )
          .bind(
            user.id,
            String(body.team_size || '').slice(0, 40),
            String(body.annual_revenue_band || '').slice(0, 40),
            JSON.stringify(entities),
            body.open_to_consortium === false ? 0 : 1,
            nowIso
          )
          .run();

        if (Array.isArray(body.credential_ids) || Array.isArray(body.suggested_credentials)) {
          await saveUserCredentials(env, user.id, body.credential_ids, body.suggested_credentials);
        }

        const updated = await loadUserFullState(env, user.id);
        return jsonResponse(request, 200, { ok: true, business_profile: updated.business_profile, credentials: updated.credentials });
      }

      // 12. Outbound Subscriber Webhook Configuration & Test Push
      if (request.method === 'PUT' && path === '/api/webhook') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in first.' });
        if (!['trial', 'trialing', 'pro'].includes(user.plan_status)) {
          return jsonResponse(request, 403, { error: 'An active trial or Pro subscription is required for webhooks.' });
        }
        const body = await readJsonBody(request);
        const webhookUrl = String(body?.url || '').trim();
        const nowIso = new Date().toISOString();
        if (!webhookUrl) {
          await env.DB.prepare('UPDATE subscriber_webhooks SET url = ?, active = 0, updated_at = ? WHERE user_id = ?')
            .bind('', nowIso, user.id)
            .run();
          return jsonResponse(request, 200, { ok: true, webhook: { url: '', active: false, last_webhook_sent_at: null } });
        }
        const active = body?.active === false ? 0 : 1;
        if (!isSafeWebhookUrl(webhookUrl)) {
          return jsonResponse(request, 400, { error: 'Please enter a valid public HTTPS webhook URL.' });
        }
        const secret = `whsec_oit_${randomToken(20)}`;
        await env.DB.prepare(
          `INSERT INTO subscriber_webhooks (id, user_id, url, hmac_secret, active, failure_count, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 0, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             url = excluded.url,
             active = excluded.active,
             failure_count = 0,
             updated_at = excluded.updated_at`
        )
          .bind(crypto.randomUUID(), user.id, webhookUrl, secret, active, nowIso, nowIso)
          .run();
        const saved = await env.DB.prepare('SELECT url, hmac_secret, active, last_webhook_sent_at FROM subscriber_webhooks WHERE user_id = ?')
          .bind(user.id)
          .first();
        return jsonResponse(request, 200, { ok: true, webhook: saved });
      }

      if (request.method === 'POST' && path === '/api/webhook/test') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in first.' });
        const wh = await env.DB.prepare('SELECT url, hmac_secret FROM subscriber_webhooks WHERE user_id = ? AND active = 1')
          .bind(user.id)
          .first();
        if (!wh || !wh.url) return jsonResponse(request, 400, { error: 'Save an active HTTPS webhook URL first.' });

        let sampleTender = {
          slug: 'sample-cloud-ai-platform-modernization',
          title: 'Cloud & AI Platform Modernization Services',
          buyer: { name: 'NHS Digital Delivery' },
          region: 'UK',
          country_name: 'United Kingdom',
          budget: { currency: 'GBP', amount: 250000, amount_eur: 295000 },
          deadline_at: '2027-01-20',
          taxonomy: { categories: ['cloud-infra', 'ai-ml'] },
        };
        try {
          const liveRow = await env.DB.prepare(
            "SELECT payload_json FROM live_tenders WHERE analysis_json IS NOT NULL AND analysis_json != '' AND budget_eur > 0 AND deadline_at IS NOT NULL AND deadline_at != '' ORDER BY updated_at DESC LIMIT 1"
          ).first();
          if (liveRow?.payload_json) {
            const candidate = JSON.parse(liveRow.payload_json);
            if (!isNonEnglishNotice(candidate.title, candidate.summary)) {
              sampleTender = candidate;
            }
          }
        } catch {}

        const payloadObj = buildOutboundWebhookPayload({
          event: 'tender.test',
          sentAt: new Date().toISOString(),
          company: user.company_name,
          tenders: [sampleTender],
          appOrigin,
        });
        const payload = JSON.stringify(payloadObj);
        const sig = await hmacSha256Hex(wh.hmac_secret, payload);
        try {
          const resp = await fetch(wh.url, {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'User-Agent': 'OpenITTenders-Webhook/1.0',
              'X-OIT-Event': 'tender.test',
              'X-OIT-Signature': `sha256=${sig}`,
            },
            body: payload,
          });
          return jsonResponse(request, 200, { ok: resp.ok, status_code: resp.status });
        } catch {
          return jsonResponse(request, 200, {
            ok: false,
            status_code: 0,
            error: 'Could not reach destination HTTPS endpoint.',
          });
        }
      }

      // 13. Pro-Only Workspace Tokens (Create up to 5 named tokens, Revoke individual token, Rotate) & Locked MCP (/api/mcp)
      if (request.method === 'POST' && path === '/api/api-keys') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in first.' });
        if (user.plan_status !== 'pro') {
          return jsonResponse(request, 403, { error: 'Workspace tokens activate automatically on the Pro Plan ($79/mo).' });
        }
        const existingKeys = await loadActiveUserApiKeys(env, user.id);
        if (existingKeys.length >= MAX_ACTIVE_API_KEYS) {
          return jsonResponse(request, 400, {
            error: `Maximum of ${MAX_ACTIVE_API_KEYS} active tokens reached. Revoke an unused token before creating another.`,
          });
        }
        const body = await readJsonBody(request);
        const label = sanitizeApiKeyLabel(body?.label);
        const nowIso = new Date().toISOString();
        const rawKey = `oit_live_${randomToken(24)}`;
        const keyHash = await sha256Hex(rawKey);
        const keyPrefix = rawKey.slice(0, 16);
        const keyId = crypto.randomUUID();
        await env.DB.prepare(
          'INSERT INTO api_keys (id, user_id, key_prefix, key_hash, label, created_at) VALUES (?, ?, ?, ?, ?, ?)'
        )
          .bind(keyId, user.id, keyPrefix, keyHash, label, nowIso)
          .run();
        const [updatedKeys, quota] = await Promise.all([
          loadActiveUserApiKeys(env, user.id),
          getMcpQuotaUsage(env, user.id),
        ]);
        return jsonResponse(request, 200, {
          ok: true,
          api_key: rawKey,
          key_prefix: keyPrefix,
          api_keys: updatedKeys,
          max_active_keys: MAX_ACTIVE_API_KEYS,
          connector_info: buildProConnectorInfo(appOrigin, quota, rawKey),
        });
      }

      if (request.method === 'DELETE' && path.startsWith('/api/api-keys/')) {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in first.' });
        const keyId = decodeURIComponent(path.slice('/api/api-keys/'.length)).trim();
        if (!keyId || keyId === 'rotate') {
          return jsonResponse(request, 400, { error: 'Valid token ID required.' });
        }
        const nowIso = new Date().toISOString();
        await env.DB.prepare('UPDATE api_keys SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL')
          .bind(nowIso, keyId, user.id)
          .run();
        const updatedKeys = await loadActiveUserApiKeys(env, user.id);
        return jsonResponse(request, 200, {
          ok: true,
          revoked_id: keyId,
          api_keys: updatedKeys,
          max_active_keys: MAX_ACTIVE_API_KEYS,
        });
      }

      if (request.method === 'POST' && path === '/api/api-keys/rotate') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in first.' });
        if (user.plan_status !== 'pro') {
          return jsonResponse(request, 403, { error: 'Private workspace tokens activate automatically on the Pro Plan ($79/mo).' });
        }
        const nowIso = new Date().toISOString();
        await env.DB.prepare('UPDATE api_keys SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL')
          .bind(nowIso, user.id)
          .run();
        const rawKey = `oit_live_${randomToken(24)}`;
        const keyHash = await sha256Hex(rawKey);
        const keyPrefix = rawKey.slice(0, 16);
        await env.DB.prepare(
          'INSERT INTO api_keys (id, user_id, key_prefix, key_hash, label, created_at) VALUES (?, ?, ?, ?, ?, ?)'
        )
          .bind(crypto.randomUUID(), user.id, keyPrefix, keyHash, 'Workspace Token', nowIso)
          .run();
        const [updatedKeys, quota] = await Promise.all([
          loadActiveUserApiKeys(env, user.id),
          getMcpQuotaUsage(env, user.id),
        ]);
        return jsonResponse(request, 200, {
          ok: true,
          api_key: rawKey,
          key_prefix: keyPrefix,
          api_keys: updatedKeys,
          max_active_keys: MAX_ACTIVE_API_KEYS,
          connector_info: buildProConnectorInfo(appOrigin, quota, rawKey),
        });
      }

      if (request.method === 'POST' && path === '/api/mcp') {
        const authHeader = String(request.headers.get('Authorization') || '').trim();
        const rawBearer = authHeader.toLowerCase().startsWith('bearer ') ? authHeader.slice(7).trim() : '';
        if (!rawBearer || !rawBearer.startsWith('oit_live_')) {
          return jsonResponse(request, 401, {
            jsonrpc: '2.0',
            id: null,
            error: { code: -32001, message: 'Valid Pro workspace Bearer token required.' },
          });
        }

        const keyHash = await sha256Hex(rawBearer);
        const authRow = await env.DB.prepare(
          `SELECT ak.id AS key_id, ak.user_id, ak.revoked_at, u.email, u.company_name, u.plan_status
           FROM api_keys ak
           JOIN users u ON u.id = ak.user_id
           WHERE ak.key_hash = ?`
        )
          .bind(keyHash)
          .first();

        if (!authRow || authRow.revoked_at) {
          return jsonResponse(request, 401, {
            jsonrpc: '2.0',
            id: null,
            error: { code: -32001, message: 'Workspace token is invalid or revoked.' },
          });
        }
        if (authRow.plan_status !== 'pro') {
          return jsonResponse(request, 403, {
            jsonrpc: '2.0',
            id: null,
            error: { code: -32002, message: 'Active paid Pro Plan subscription required.' },
          });
        }

        const now = new Date();
        const nowIso = now.toISOString();
        const minuteBucket = nowIso.slice(0, 16); // YYYY-MM-DDTHH:MM
        await env.DB.prepare(
          `INSERT INTO mcp_rate_buckets (user_id, minute_bucket, req_count)
           VALUES (?, ?, 1)
           ON CONFLICT(user_id, minute_bucket) DO UPDATE SET req_count = mcp_rate_buckets.req_count + 1`
        )
          .bind(authRow.user_id, minuteBucket)
          .run();
        const bucketRow = await env.DB.prepare(
          'SELECT req_count FROM mcp_rate_buckets WHERE user_id = ? AND minute_bucket = ?'
        )
          .bind(authRow.user_id, minuteBucket)
          .first();

        if (Number(bucketRow?.req_count || 0) > MCP_MAX_RPM) {
          return jsonResponse(request, 429, {
            jsonrpc: '2.0',
            id: null,
            error: { code: -32029, message: `Rate limit exceeded (${MCP_MAX_RPM} requests/minute). Slow down and retry.` },
          });
        }

        await env.DB.prepare('UPDATE api_keys SET last_used_at = ? WHERE id = ?')
          .bind(nowIso, authRow.key_id)
          .run();

        const rpc = await readJsonBody(request);
        if (!rpc || rpc.jsonrpc !== '2.0' || typeof rpc.method !== 'string') {
          return jsonResponse(request, 400, {
            jsonrpc: '2.0',
            id: rpc?.id ?? null,
            error: { code: -32600, message: 'Invalid JSON-RPC 2.0 request.' },
          });
        }

        const rpcId = rpc.id !== undefined ? rpc.id : null;
        const rpcMethod = rpc.method;
        const rpcParams = rpc.params && typeof rpc.params === 'object' ? rpc.params : {};

        if (rpcMethod === 'notifications/initialized') {
          return new Response(null, { status: 202, headers: corsHeaders(request) });
        }

        if (rpcMethod === 'ping') {
          return jsonResponse(request, 200, { jsonrpc: '2.0', id: rpcId, result: {} });
        }

        if (rpcMethod === 'initialize') {
          return jsonResponse(request, 200, {
            jsonrpc: '2.0',
            id: rpcId,
            result: {
              protocolVersion: '2025-03-26',
              capabilities: { tools: {} },
              serverInfo: {
                name: 'open-it-tenders-workspace',
                version: '1.0.0',
              },
            },
          });
        }

        if (rpcMethod === 'tools/list') {
          return jsonResponse(request, 200, {
            jsonrpc: '2.0',
            id: rpcId,
            result: {
              tools: [
                {
                  name: 'list_matched_tenders',
                  description:
                    'Return up to 15 open public-sector IT tender summaries matched strictly to your saved Workspace preferences and Business Profile readiness.',
                  inputSchema: {
                    type: 'object',
                    properties: {
                      limit: {
                        type: 'integer',
                        minimum: 1,
                        maximum: 15,
                        description: 'Maximum matched summaries to return (1-15, default 15). No offset pagination.',
                      },
                      readiness_filter: {
                        type: 'string',
                        enum: ['ALL', 'GO', 'REVIEW', 'NO_GO_BLOCKER'],
                        description: 'Optional readiness filter isolating a specific verdict tier against your Business Profile (ALL, GO, REVIEW, or NO_GO_BLOCKER).',
                      },
                    },
                    additionalProperties: false,
                  },
                },
                {
                  name: 'get_tender_brief',
                  description:
                    'Retrieve the structured bid intelligence brief, deliverables, award split, key dates, documents, and tailored readiness checklist for one tender slug (subject to 15 unique briefs/day and 60/month).',
                  inputSchema: {
                    type: 'object',
                    properties: {
                      slug: {
                        type: 'string',
                        description: 'Exact tender slug from list_matched_tenders or get_saved_shortlist.',
                      },
                    },
                    required: ['slug'],
                    additionalProperties: false,
                  },
                },
                {
                  name: 'get_saved_shortlist',
                  description: 'Return up to 25 tenders bookmarked to your Saved shortlist in Workspace.',
                  inputSchema: {
                    type: 'object',
                    properties: {},
                    additionalProperties: false,
                  },
                },
              ],
            },
          });
        }

        if (rpcMethod === 'tools/call') {
          const toolName = String(rpcParams.name || '').trim();
          const toolArgs = rpcParams.arguments && typeof rpcParams.arguments === 'object' ? rpcParams.arguments : {};
          const state = await loadUserFullState(env, authRow.user_id);

          if (toolName === 'list_matched_tenders') {
            const limit = Math.max(1, Math.min(15, Number(toolArgs.limit || 15)));
            const rFilter = String(toolArgs.readiness_filter || 'ALL').toUpperCase();
            const { results: rows } = await env.DB.prepare(
              "SELECT payload_json FROM live_tenders WHERE analysis_json IS NOT NULL AND analysis_json != '' ORDER BY score DESC, updated_at DESC LIMIT 400"
            ).all();

            const rawTenders = [];
            for (const r of rows || []) {
              try {
                const t = JSON.parse(r.payload_json || '{}');
                if (isNonEnglishNotice(t.title, t.summary)) continue;
                const dl = computeUtcDaysRemaining(t.deadline_at);
                if (dl !== null && dl < 0) continue;
                rawTenders.push(t);
              } catch {}
            }

            const dedupedTenders = deduplicateTenderRecords(rawTenders);
            const matched = matchTendersForPrefs(dedupedTenders, state.preferences, null);
            const items = [];
            for (const t of matched) {
              const readiness = evaluateTenderReadiness(t, state.preferences, state.business_profile, state.credentials);
              if (!matchesReadinessFilter(readiness.verdict, rFilter)) continue;
              items.push(sanitizeMcpTenderSummary(t, readiness, appOrigin));
              if (items.length >= limit) break;
            }

            const quota = await getMcpQuotaUsage(env, authRow.user_id, now);
            return jsonResponse(request, 200, {
              jsonrpc: '2.0',
              id: rpcId,
              result: {
                content: [
                  {
                    type: 'text',
                    text: JSON.stringify({ count: items.length, brief_quota: quota, tenders: items }, null, 2),
                  },
                ],
              },
            });
          }

          if (toolName === 'get_saved_shortlist') {
            const { results: savedRows } = await env.DB.prepare(
              `SELECT s.slug, s.note, s.created_at AS saved_at, lt.payload_json
               FROM saved_tenders s
               JOIN live_tenders lt ON lt.slug = s.slug
               WHERE s.user_id = ? AND lt.analysis_json IS NOT NULL AND lt.analysis_json != ''
               ORDER BY s.created_at DESC
               LIMIT 25`
            )
              .bind(authRow.user_id)
              .all();

            const items = [];
            for (const r of savedRows || []) {
              try {
                const t = JSON.parse(r.payload_json || '{}');
                if (isNonEnglishNotice(t.title, t.summary)) continue;
                const readiness = evaluateTenderReadiness(t, state.preferences, state.business_profile, state.credentials);
                items.push({
                  ...sanitizeMcpTenderSummary(t, readiness, appOrigin),
                  saved_at: r.saved_at,
                  saved_note: r.note || '',
                });
              } catch {}
            }

            return jsonResponse(request, 200, {
              jsonrpc: '2.0',
              id: rpcId,
              result: {
                content: [{ type: 'text', text: JSON.stringify({ count: items.length, shortlist: items }, null, 2) }],
              },
            });
          }

          if (toolName === 'get_tender_brief') {
            const slug = String(toolArgs.slug || '').trim();
            if (!slug || slug.length > 180) {
              return jsonResponse(request, 200, {
                jsonrpc: '2.0',
                id: rpcId,
                result: { isError: true, content: [{ type: 'text', text: 'A valid tender slug is required.' }] },
              });
            }

            const row = await findLiveTenderBySlugWithFallback(env.DB, slug);
            if (!row) {
              return jsonResponse(request, 200, {
                jsonrpc: '2.0',
                id: rpcId,
                result: { isError: true, content: [{ type: 'text', text: `Tender not found: ${slug}` }] },
              });
            }
            const canonicalSlug = row.slug || slug;

            const dayUtc = nowIso.slice(0, 10);
            const monthUtc = nowIso.slice(0, 7);
            const alreadyToday = await env.DB.prepare(
              'SELECT 1 AS ok FROM mcp_brief_access WHERE user_id = ? AND slug = ? AND day_utc = ?'
            )
              .bind(authRow.user_id, canonicalSlug, dayUtc)
              .first();

            if (!alreadyToday) {
              const quotaBefore = await getMcpQuotaUsage(env, authRow.user_id, now);
              if (quotaBefore.daily_used >= MCP_MAX_DAILY_UNIQUE_BRIEFS) {
                return jsonResponse(request, 200, {
                  jsonrpc: '2.0',
                  id: rpcId,
                  result: {
                    isError: true,
                    content: [
                      {
                        type: 'text',
                        text: `Daily brief limit reached (${MCP_MAX_DAILY_UNIQUE_BRIEFS} unique briefs per UTC day). Re-reading any brief already opened today remains available.`,
                      },
                    ],
                  },
                });
              }
              if (quotaBefore.monthly_used >= MCP_MAX_MONTHLY_UNIQUE_BRIEFS) {
                return jsonResponse(request, 200, {
                  jsonrpc: '2.0',
                  id: rpcId,
                  result: {
                    isError: true,
                    content: [
                      {
                        type: 'text',
                        text: `Monthly brief limit reached (${MCP_MAX_MONTHLY_UNIQUE_BRIEFS} unique briefs per UTC month).`,
                      },
                    ],
                  },
                });
              }

              await env.DB.prepare(
                'INSERT OR IGNORE INTO mcp_brief_access (user_id, slug, day_utc, month_utc, first_accessed_at) VALUES (?, ?, ?, ?, ?)'
              )
                .bind(authRow.user_id, canonicalSlug, dayUtc, monthUtc, nowIso)
                .run();

              const { results: todayAccessRows } = await env.DB.prepare(
                'SELECT first_accessed_at FROM mcp_brief_access WHERE user_id = ? AND day_utc = ? ORDER BY first_accessed_at ASC'
              )
                .bind(authRow.user_id, dayUtc)
                .all();
              const todayTimestamps = (todayAccessRows || []).map((r) => r.first_accessed_at);

              if (shouldTriggerVelocityRevoke(todayTimestamps, MCP_MAX_DAILY_UNIQUE_BRIEFS, MCP_VELOCITY_WINDOW_MS)) {
                await env.DB.prepare('UPDATE api_keys SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL')
                  .bind(nowIso, authRow.user_id)
                  .run();
                await env.DB.prepare(
                  'INSERT INTO security_alerts (id, user_id, email, event_type, detail, created_at) VALUES (?, ?, ?, ?, ?, ?)'
                )
                  .bind(
                    crypto.randomUUID(),
                    authRow.user_id,
                    authRow.email || '',
                    'mcp_velocity_auto_revoke',
                    `Auto-revoked workspace token after pulling ${MCP_MAX_DAILY_UNIQUE_BRIEFS} unique deep briefs in under 5 minutes.`,
                    nowIso
                  )
                  .run();
                return jsonResponse(request, 403, {
                  jsonrpc: '2.0',
                  id: rpcId,
                  error: {
                    code: -32003,
                    message: 'Automated bulk extraction detected. Workspace token has been revoked.',
                  },
                });
              }
            }

            let tender = {};
            let analysis = null;
            try {
              tender = JSON.parse(row.payload_json || '{}');
            } catch {}
            try {
              analysis = row.analysis_json ? JSON.parse(row.analysis_json) : null;
            } catch {}

            const brief = buildQualificationBrief(tender, state.preferences, state.business_profile, state.credentials);
            const canaryRef = await computeBriefCanaryRef(authRow.user_id, canonicalSlug, env.INTERNAL_DIGEST_SECRET);
            const cleanBrief = sanitizeMcpFullBrief(tender, brief, analysis, canaryRef, appOrigin);
            const quotaAfter = await getMcpQuotaUsage(env, authRow.user_id, now);

            return jsonResponse(request, 200, {
              jsonrpc: '2.0',
              id: rpcId,
              result: {
                content: [
                  {
                    type: 'text',
                    text: JSON.stringify({ brief_quota: quotaAfter, brief: cleanBrief }, null, 2),
                  },
                ],
              },
            });
          }

          return jsonResponse(request, 200, {
            jsonrpc: '2.0',
            id: rpcId,
            error: { code: -32601, message: `Unknown tool: ${toolName}` },
          });
        }

        return jsonResponse(request, 200, {
          jsonrpc: '2.0',
          id: rpcId,
          error: { code: -32601, message: `Unsupported method: ${rpcMethod}` },
        });
      }

      // 14. Stripe Checkout & Customer Portal
      if (request.method === 'POST' && path === '/api/billing/checkout') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in first.' });
        if (user.plan_status === 'pro') {
          return jsonResponse(request, 400, { error: 'Your Pro Plan is already active.' });
        }
        const checkout = await createStripeCheckout(env, user, appOrigin);
        if (!checkout.configured) {
          return jsonResponse(request, 503, { error: 'Billing checkout is being configured. Contact billing@openittenders.com.' });
        }
        return jsonResponse(request, 200, { ok: true, checkout_url: checkout.url });
      }

      if (request.method === 'POST' && path === '/api/billing/portal') {
        const user = await getAuthenticatedUser(request, env);
        if (!user || !user.stripe_customer_id) {
          return jsonResponse(request, 400, { error: 'No active billing profile found.' });
        }
        if (!env.STRIPE_SECRET_KEY) return jsonResponse(request, 503, { error: 'Billing portal unavailable.' });
        const form = new URLSearchParams();
        form.set('customer', user.stripe_customer_id);
        form.set('return_url', `${appOrigin}/workspace/`);
        const resp = await fetch('https://api.stripe.com/v1/billing_portal/sessions', {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${env.STRIPE_SECRET_KEY}`,
            'Content-Type': 'application/x-www-form-urlencoded',
          },
          body: form.toString(),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok || !data.url) return jsonResponse(request, 502, { error: 'Could not open billing portal.' });
        return jsonResponse(request, 200, { ok: true, portal_url: data.url });
      }

      // 15. Stripe Webhook Receiver
      if (request.method === 'POST' && path === '/api/webhooks/stripe') {
        const rawBody = await request.text();
        const sig = request.headers.get('Stripe-Signature') || '';
        if (!(await verifyStripeSignature(rawBody, sig, env.STRIPE_WEBHOOK_SECRET))) {
          return jsonResponse(request, 400, { error: 'Invalid signature' });
        }
        const event = JSON.parse(rawBody);
        const obj = event.data?.object || {};
        const nowIso = new Date().toISOString();

        if (event.type === 'checkout.session.completed') {
          const userId = obj.client_reference_id;
          const customerId = obj.customer || null;
          const subId = obj.subscription || null;
          if (userId) {
            await env.DB.prepare(
              `UPDATE users SET plan_status = 'trialing', stripe_customer_id = ?, stripe_subscription_id = ?, updated_at = ? WHERE id = ?`
            )
              .bind(customerId, subId, nowIso, userId)
              .run();
            await env.DB.prepare(
              'INSERT INTO payment_events (id, user_id, stripe_customer_id, stripe_subscription_id, event_type, amount_cents, currency, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)'
            )
              .bind(crypto.randomUUID(), userId, customerId, subId, event.type, obj.amount_total || 0, (obj.currency || 'usd').toUpperCase(), nowIso)
              .run();

            // Send Welcome & Trial Confirmation email from Maria (once, behind verified Stripe HMAC webhook)
            try {
              const userRow = await env.DB.prepare(
                'SELECT email, company_name, trial_ends_at FROM users WHERE id = ?'
              )
                .bind(userId)
                .first();
              const prefRow = await env.DB.prepare(
                'SELECT target_markets_json, digest_frequency FROM preferences WHERE user_id = ?'
              )
                .bind(userId)
                .first();
              if (userRow?.email) {
                const signInLink = await issueMagicLink(env, userId, appOrigin, 'welcome_trial');
                const welcomeUtm = '?utm_source=transactional_email&utm_medium=email&utm_campaign=welcome_trial';
                const markets = (() => {
                  try { return JSON.parse(prefRow?.target_markets_json || '[]'); } catch { return []; }
                })();
                const trialEndStr = userRow.trial_ends_at ? userRow.trial_ends_at.slice(0, 10) : 'in 3 days';
                const companyGreeting = userRow.company_name ? ` (${escapeHtml(userRow.company_name)})` : '';
                const marketsText = markets.length ? escapeHtml(markets.join(', ')) : 'All covered English markets';
                await sendResendEmail(env, {
                  to: userRow.email,
                  subject: 'Welcome to Open IT Tenders: Your 3-day free trial is active',
                  html: `<div style="background:#FFFFFF;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#111827;">
                    <div style="max-width:680px;margin:0 auto;padding:28px 24px 36px;">
                      <div style="border-bottom:1px solid #D6D3C9;padding-bottom:18px;margin-bottom:22px;">
                        <img src="${appOrigin}/logo-email.png" alt="Open IT Tenders" width="208" style="display:block;width:208px;height:auto;border:0;" />
                      </div>
                      <h1 style="margin:0 0 14px;font-family:Georgia,serif;font-size:24px;font-weight:500;color:#111827;">Your 3-day free trial is active</h1>
                      <p style="margin:0 0 16px;font-size:15px;line-height:1.6;color:#374151;">
                        Welcome to Open IT Tenders${companyGreeting}. Your matched IT tender feed is now active and scheduled by default for <strong>06:00 UTC</strong> each morning. You can change your preferred delivery schedule (daily, weekly, or paused) anytime inside your workspace under <strong>Match Preferences</strong>.
                      </p>
                      <table style="width:100%;border-collapse:collapse;margin:0 0 20px;font-size:14px;border-top:1px solid #e5e7eb;border-bottom:1px solid #e5e7eb;">
                        <tr><td style="padding:10px 0;color:#6B7280;">Account email</td><td style="padding:10px 0;text-align:right;font-weight:600;">${escapeHtml(userRow.email)}</td></tr>
                        <tr><td style="padding:10px 0;color:#6B7280;">Target markets</td><td style="padding:10px 0;text-align:right;font-weight:600;">${marketsText}</td></tr>
                        <tr><td style="padding:10px 0;color:#6B7280;">Delivery schedule</td><td style="padding:10px 0;text-align:right;font-weight:600;">Daily at 06:00 UTC (adjustable in workspace)</td></tr>
                        <tr><td style="padding:10px 0;color:#6B7280;">Trial ends</td><td style="padding:10px 0;text-align:right;font-weight:600;">${escapeHtml(trialEndStr)} ($79/month after; cancel anytime)</td></tr>
                      </table>
                      <p style="margin:0 0 18px;font-size:14px;line-height:1.6;color:#374151;">
                        Use the button below to open your workspace from any device. Once inside, visit <strong>Account &amp; Billing</strong> to set a password for instant future sign-ins, and complete your <strong>Business Profile</strong> so every tender brief checks turnover ratios, entity jurisdiction, and certifications against your agency.
                      </p>
                      <p style="margin:0 0 20px;">
                        <a href="${signInLink}" style="display:inline-block;background:#B45309;color:#FFFFFF;padding:12px 22px;border-radius:6px;text-decoration:none;font-weight:600;font-size:14px;">Open your Workspace</a>
                      </p>
                      <p style="margin:0;font-size:12px;color:#6B7280;line-height:1.6;">
                        This one-time sign-in link stays valid for 30 minutes. You can sign in anytime at <a href="${appOrigin}/signin/${welcomeUtm}" style="color:#0B4F6C;">${appOrigin}/signin/</a>. If you need assistance, visit <a href="${appOrigin}/contact/${welcomeUtm}" style="color:#0B4F6C;">${appOrigin}/contact/</a>.<br/><br/>
                        Open IT Tenders
                      </p>
                    </div>
                  </div>`,
                });
              }
            } catch (mailErr) {
              console.error('Welcome email send failed:', mailErr);
            }
          }
        } else if (event.type === 'invoice.paid') {
          const customerId = obj.customer || null;
          const amountPaid = Number(obj.amount_paid || 0);
          if (customerId) {
            const u = await env.DB.prepare('SELECT id, email, referred_by FROM users WHERE stripe_customer_id = ?')
              .bind(customerId)
              .first();
            if (u) {
              const nextStatus = amountPaid > 0 ? 'pro' : 'trialing';
              await env.DB.prepare('UPDATE users SET plan_status = ?, updated_at = ? WHERE id = ?')
                .bind(nextStatus, nowIso, u.id)
                .run();
              await env.DB.prepare(
                'INSERT INTO payment_events (id, user_id, stripe_customer_id, stripe_subscription_id, event_type, amount_cents, currency, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)'
              )
                .bind(crypto.randomUUID(), u.id, customerId, obj.subscription || null, event.type, amountPaid, (obj.currency || 'usd').toUpperCase(), nowIso)
                .run();

              // Record partner commission ONLY on actual collected cash (> 0 cents), with 30-day refund hold
              const invoiceId = String(obj.id || '').trim();
              const subRef = String(obj.subscription_details?.metadata?.referred_by || obj.metadata?.referred_by || '').trim().toLowerCase();
              const partnerCode = String(u.referred_by || subRef || '').trim().toLowerCase();
              if (amountPaid > 0 && invoiceId && partnerCode) {
                try {
                  const partner = await env.DB.prepare(
                    "SELECT code, email, domain, commission_pct, status FROM partners WHERE code = ? AND status = 'active'"
                  )
                    .bind(partnerCode)
                    .first();
                  if (partner && !isSelfReferral(u.email, partner)) {
                    const pct = Number(partner.commission_pct || 10);
                    const commCents = computeCommissionCents(amountPaid, pct);
                    const eligibleIso = new Date(Date.now() + 1000 * 60 * 60 * 24 * 30).toISOString();
                    await env.DB.prepare(
                      `INSERT OR IGNORE INTO partner_commissions
                       (id, partner_code, user_id, stripe_invoice_id, stripe_charge_id, stripe_subscription_id,
                        gross_cents, commission_pct, commission_cents, currency, status, paid_at, eligible_at, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_hold', ?, ?, ?, ?)`
                    )
                      .bind(
                        crypto.randomUUID(),
                        partner.code,
                        u.id,
                        invoiceId,
                        obj.charge || null,
                        obj.subscription || null,
                        amountPaid,
                        pct,
                        commCents,
                        (obj.currency || 'usd').toUpperCase(),
                        nowIso,
                        eligibleIso,
                        nowIso,
                        nowIso
                      )
                      .run();
                  }
                } catch (commErr) {
                  console.error('Partner commission ledger warning:', commErr);
                }
              }
            }
          }
        } else if (event.type === 'charge.refunded' || event.type === 'charge.dispute.created') {
          const chargeId = String(event.type === 'charge.dispute.created' ? obj.charge || '' : obj.id || '').trim();
          const invoiceId = String(obj.invoice || '').trim();
          const refundedCustomerId = String(obj.customer || '').trim();
          if (refundedCustomerId) {
            const refundedUser = await env.DB.prepare('SELECT id FROM users WHERE stripe_customer_id = ?')
              .bind(refundedCustomerId)
              .first()
              .catch(() => null);
            if (refundedUser?.id) {
              await env.DB.prepare('UPDATE api_keys SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL')
                .bind(nowIso, refundedUser.id)
                .run()
                .catch(() => null);
            }
          }
          if (chargeId || invoiceId) {
            try {
              await env.DB.prepare(
                `UPDATE partner_commissions
                 SET status = 'voided', void_reason = ?, updated_at = ?
                 WHERE status = 'pending_hold' AND ((stripe_charge_id IS NOT NULL AND stripe_charge_id = ?) OR (stripe_invoice_id = ?))`
              )
                .bind(event.type, nowIso, chargeId || '__none__', invoiceId || '__none__')
                .run();
            } catch (voidErr) {
              console.error('Partner commission void warning:', voidErr);
            }
          }
        } else if (event.type === 'customer.subscription.deleted') {
          const customerId = obj.customer || null;
          if (customerId) {
            const cancelledUser = await env.DB.prepare('SELECT id FROM users WHERE stripe_customer_id = ?')
              .bind(customerId)
              .first()
              .catch(() => null);
            await env.DB.prepare("UPDATE users SET plan_status = 'cancelled', updated_at = ? WHERE stripe_customer_id = ?")
              .bind(nowIso, customerId)
              .run();
            if (cancelledUser?.id) {
              await env.DB.prepare('UPDATE api_keys SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL')
                .bind(nowIso, cancelledUser.id)
                .run()
                .catch(() => null);
            }
          }
        }
        return jsonResponse(request, 200, { received: true });
      }

      // 16. 1-Click Unsubscribe
      if (request.method === 'GET' && path === '/api/unsubscribe') {
        const token = url.searchParams.get('token') || '';
        if (token) {
          const user = await env.DB.prepare('SELECT id FROM users WHERE unsubscribe_token = ?').bind(token).first();
          if (user) {
            await env.DB.prepare("UPDATE preferences SET digest_frequency = 'paused', updated_at = ? WHERE user_id = ?")
              .bind(new Date().toISOString(), user.id)
              .run();
          }
        }
        return new Response(
          `<!doctype html><html><head><meta charset="utf-8"><title>Unsubscribed | Open IT Tenders</title></head>
           <body style="font-family:-apple-system,sans-serif;background:#F6F5F1;color:#111827;padding:48px 20px;">
             <div style="max-width:520px;margin:0 auto;background:#fff;border:1px solid #d6d3c9;border-radius:8px;padding:28px;">
               <h1 style="font-family:Georgia,serif;margin:0 0 12px;">Digest emails paused</h1>
               <p style="color:#4B5563;line-height:1.6;">You will no longer receive daily tender briefings from Open IT Tenders. Re-enable alerts anytime in your <a href="${appOrigin}/workspace/" style="color:#0B4F6C;">workspace</a>.</p>
             </div>
           </body></html>`,
          { status: 200, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
        );
      }

      // 16a-2. Zero-Resend-Quota Partner Outreach 1-Click Unsubscribe (RFC 8058 GET & POST)
      if ((request.method === 'GET' || request.method === 'POST') && path === '/api/outreach/unsubscribe') {
        const email = extractEmailAddress(url.searchParams.get('e') || '');
        const sig = String(url.searchParams.get('sig') || '').trim();
        const valid = await verifyOutreachUnsubToken(email, sig, env.INTERNAL_DIGEST_SECRET);
        if (!valid) {
          return jsonResponse(request, 400, { error: 'Invalid unsubscribe link.' });
        }
        await suppressAndDeleteLead(env, email, 'unsubscribed');
        if (request.method === 'POST') {
          return jsonResponse(request, 200, { ok: true, status: 'unsubscribed' });
        }
        return new Response(
          `<!doctype html><html><head><meta charset="utf-8"><meta name="robots" content="noindex, nofollow"><title>Removed | Open IT Tenders</title></head>
           <body style="font-family:-apple-system,sans-serif;background:#F6F5F1;color:#111827;padding:48px 20px;">
             <div style="max-width:520px;margin:0 auto;background:#fff;border:1px solid #d6d3c9;border-radius:8px;padding:28px;">
               <h1 style="font-family:Georgia,serif;margin:0 0 12px;">You have been removed</h1>
               <p style="color:#4B5563;line-height:1.6;margin:0;">Your address has been permanently removed from our partner outreach list and will not receive further messages.</p>
             </div>
           </body></html>`,
          { status: 200, headers: { 'Content-Type': 'text/html; charset=utf-8', 'X-Robots-Tag': 'noindex, nofollow' } }
        );
      }

      // 16a-3. Resend Lifecycle Webhook (Svix HMAC-SHA256: Bounce, Complaint & Inbound Reply Hygiene)
      if (request.method === 'POST' && path === '/api/webhooks/resend') {
        if (!env.RESEND_WEBHOOK_SECRET) {
          return jsonResponse(request, 503, { error: 'Resend webhook secret not configured.' });
        }
        const rawBody = await request.text();
        const validSig = await verifySvixSignature(rawBody, request.headers, env.RESEND_WEBHOOK_SECRET);
        if (!validSig) {
          return jsonResponse(request, 401, { error: 'Invalid webhook signature.' });
        }
        let payload = {};
        try {
          payload = JSON.parse(rawBody);
        } catch {
          return jsonResponse(request, 400, { error: 'Malformed JSON.' });
        }

        const evtType = String(payload?.type || '').trim();
        const evtData = payload?.data || {};
        const nowIso = new Date().toISOString();

        if (evtType === 'email.bounced' || evtType === 'email.complained') {
          const reason = evtType === 'email.complained' ? 'complained' : 'bounced';
          const rawTargets = Array.isArray(evtData.to) ? evtData.to : evtData.to ? [evtData.to] : [];
          let deletedTotal = 0;
          for (const t of rawTargets) {
            const res = await suppressAndDeleteLead(env, t, reason);
            deletedTotal += res.deleted || 0;
          }
          return jsonResponse(request, 200, { ok: true, action: 'suppressed', reason, deleted_leads: deletedTotal });
        }

        if (evtType === 'email.received') {
          const sender = extractEmailAddress(evtData.from || '');
          if (sender) {
            const subject = String(evtData.subject || '');
            const textBody = String(evtData.text || evtData.html || '');
            if (isOptOutReplyText(subject, textBody)) {
              const res = await suppressAndDeleteLead(env, sender, 'unsubscribed');
              return jsonResponse(request, 200, { ok: true, action: 'unsubscribed_and_deleted', deleted_leads: res.deleted || 0 });
            }
            await env.DB.prepare(
              `UPDATE partner_leads
               SET status = CASE WHEN status = 'converted' THEN 'converted' ELSE 'replied' END,
                   replied_at = COALESCE(replied_at, ?),
                   updated_at = ?
               WHERE lower(email) = ?`
            )
              .bind(nowIso, nowIso, sender)
              .run();
            return jsonResponse(request, 200, { ok: true, action: 'marked_replied', sender });
          }
        }

        return jsonResponse(request, 200, { ok: true, ignored: evtType });
      }

      // 16b. Authenticated Subscriber Matched Tenders Feed (Trial & Pro)
      if (request.method === 'GET' && path === '/api/matched-tenders') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Unauthorized' });
        if (!['trial', 'trialing', 'pro'].includes(user.plan_status)) {
          return jsonResponse(request, 403, { error: 'Active trial or Pro subscription required.' });
        }

        const prefsRow = await env.DB.prepare('SELECT * FROM preferences WHERE user_id = ?').bind(user.id).first();
        const bpRow = await env.DB.prepare('SELECT * FROM business_profiles WHERE user_id = ?').bind(user.id).first();
        const { results: userCreds } = await env.DB.prepare(
          `SELECT c.id, c.slug, c.label, c.category
           FROM user_credentials uc
           JOIN capability_catalog c ON c.id = uc.catalog_id
           WHERE uc.user_id = ?`
        ).bind(user.id).all();

        const prefs = prefsRow
          ? {
              target_markets: JSON.parse(prefsRow.target_markets_json || '[]'),
              categories: JSON.parse(prefsRow.categories_json || '[]'),
              min_value_eur: prefsRow.min_value_eur || 0,
              min_lead_days: prefsRow.min_lead_days || 0,
              must_have_keywords: prefsRow.must_have_keywords || '',
              exclude_keywords: prefsRow.exclude_keywords || '',
            }
          : {};
        const bp = bpRow
          ? {
              team_size: bpRow.team_size || '',
              annual_revenue_band: bpRow.annual_revenue_band || '',
              entity_countries: JSON.parse(bpRow.entity_countries_json || '[]'),
              open_to_consortium: Boolean(bpRow.open_to_consortium),
            }
          : null;

        const { results: rows } = await env.DB.prepare(
          "SELECT payload_json, analysis_json, analyzed_at FROM live_tenders WHERE analysis_json IS NOT NULL AND analysis_json != '' ORDER BY score DESC LIMIT 500"
        ).all();
        const analysisBySlug = new Map();
        const allTenders = (rows || [])
          .map((r) => {
            try {
              const t = JSON.parse(r.payload_json);
              if (isNonEnglishNotice(t.title, t.summary)) return null;
              const dl = computeUtcDaysRemaining(t.deadline_at);
              if (dl !== null && dl < 0) return null;
              if (r.analysis_json) {
                try {
                  analysisBySlug.set(t.slug, { analysis: JSON.parse(r.analysis_json), analyzed_at: r.analyzed_at });
                } catch {}
              }
              return t;
            } catch {
              return null;
            }
          })
          .filter(Boolean);

        const dedupedTenders = deduplicateTenderRecords(allTenders);
        const matched = matchTendersForPrefs(dedupedTenders, prefs, null);
        const limit = Math.min(50, Math.max(1, Number(url.searchParams.get('limit') || 20)));
        const totalMatched = matched.length;
        const totalPages = Math.max(1, Math.ceil(totalMatched / limit));
        const page = Math.min(totalPages, Math.max(1, Number(url.searchParams.get('page') || 1)));
        const start = (page - 1) * limit;
        const items = matched.slice(start, start + limit).map((t) => {
          const brief = buildQualificationBrief(t, prefs, bp, userCreds || []);
          const enriched = analysisBySlug.get(t.slug);
          if (enriched) {
            brief.has_deep_brief = true;
            brief.analyzed_at = enriched.analyzed_at;
            brief.buyer_reference = enriched.analysis?.how_to_bid?.buyer_reference || '';
            brief.documents_count = (enriched.analysis?.documents || []).length;
          }
          return brief;
        });

        return jsonResponse(request, 200, {
          ok: true,
          plan_status: user.plan_status,
          page,
          limit,
          total_pages: totalPages,
          total_matched: totalMatched,
          items,
        });
      }

      // 16c. Authenticated Subscriber Tender Qualification Brief (Trial & Pro)
      if (request.method === 'GET' && path.startsWith('/api/tenders/') && path.endsWith('/brief')) {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Unauthorized' });
        if (!['trial', 'trialing', 'pro'].includes(user.plan_status)) {
          return jsonResponse(request, 403, { error: 'Active trial or Pro subscription required.' });
        }

        const slug = decodeURIComponent(path.slice('/api/tenders/'.length, -'/brief'.length)).trim();
        if (!slug) return jsonResponse(request, 400, { error: 'Missing tender slug.' });

        const titleHint = url.searchParams.get('title') || '';
        const row = await findLiveTenderBySlugWithFallback(env.DB, slug, titleHint);
        if (!row) return jsonResponse(request, 404, { error: 'Tender brief not found.' });
        const canonicalSlug = row.slug || slug;

        let tender;
        try {
          tender = JSON.parse(row.payload_json);
        } catch {
          return jsonResponse(request, 500, { error: 'Malformed tender record.' });
        }
        let analysis = null;
        if (row.analysis_json) {
          try { analysis = JSON.parse(row.analysis_json); } catch {}
        }

        const prefsRow = await env.DB.prepare('SELECT * FROM preferences WHERE user_id = ?').bind(user.id).first();
        const bpRow = await env.DB.prepare('SELECT * FROM business_profiles WHERE user_id = ?').bind(user.id).first();
        const { results: userCreds } = await env.DB.prepare(
          `SELECT c.id, c.slug, c.label, c.category
           FROM user_credentials uc
           JOIN capability_catalog c ON c.id = uc.catalog_id
           WHERE uc.user_id = ?`
        ).bind(user.id).all();

        const prefs = prefsRow
          ? {
              target_markets: JSON.parse(prefsRow.target_markets_json || '[]'),
              categories: JSON.parse(prefsRow.categories_json || '[]'),
              min_value_eur: prefsRow.min_value_eur || 0,
              min_lead_days: prefsRow.min_lead_days || 0,
              must_have_keywords: prefsRow.must_have_keywords || '',
              exclude_keywords: prefsRow.exclude_keywords || '',
            }
          : {};
        const bp = bpRow
          ? {
              team_size: bpRow.team_size || '',
              annual_revenue_band: bpRow.annual_revenue_band || '',
              entity_countries: JSON.parse(bpRow.entity_countries_json || '[]'),
              open_to_consortium: Boolean(bpRow.open_to_consortium),
            }
          : null;

        const savedRow = await env.DB.prepare(
          'SELECT 1 AS ok FROM saved_tenders WHERE user_id = ? AND slug IN (?, ?)'
        )
          .bind(user.id, canonicalSlug, slug)
          .first()
          .catch(() => null);

        const brief = buildQualificationBrief(tender, prefs, bp, userCreds || []);
        brief.slug = canonicalSlug;
        brief.analysis = analysis;
        brief.analyzed_at = row.analyzed_at || null;
        brief.is_saved = Boolean(savedRow);

        return jsonResponse(request, 200, {
          ok: true,
          plan_status: user.plan_status,
          brief,
        });
      }

      // 16d. Saved / Shortlisted Tenders (Trial & Pro Subscribers)
      if (request.method === 'GET' && path === '/api/saved-tenders') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Unauthorized' });
        if (!['trial', 'trialing', 'pro'].includes(user.plan_status)) {
          return jsonResponse(request, 403, { error: 'Active trial or Pro subscription required.' });
        }

        const { results: rows } = await env.DB.prepare(
          `SELECT s.slug, s.note, s.created_at AS saved_at, lt.payload_json, lt.analysis_json, lt.analyzed_at
           FROM saved_tenders s
           JOIN live_tenders lt ON lt.slug = s.slug
           WHERE s.user_id = ? AND lt.analysis_json IS NOT NULL AND lt.analysis_json != ''
           ORDER BY s.created_at DESC
           LIMIT 100`
        )
          .bind(user.id)
          .all();

        const prefsRow = await env.DB.prepare('SELECT * FROM preferences WHERE user_id = ?').bind(user.id).first();
        const bpRow = await env.DB.prepare('SELECT * FROM business_profiles WHERE user_id = ?').bind(user.id).first();
        const { results: userCreds } = await env.DB.prepare(
          `SELECT c.id, c.slug, c.label, c.category
           FROM user_credentials uc
           JOIN capability_catalog c ON c.id = uc.catalog_id
           WHERE uc.user_id = ?`
        ).bind(user.id).all();

        const prefs = prefsRow
          ? {
              target_markets: JSON.parse(prefsRow.target_markets_json || '[]'),
              categories: JSON.parse(prefsRow.categories_json || '[]'),
              min_value_eur: prefsRow.min_value_eur || 0,
              min_lead_days: prefsRow.min_lead_days || 0,
              must_have_keywords: prefsRow.must_have_keywords || '',
              exclude_keywords: prefsRow.exclude_keywords || '',
            }
          : {};
        const bp = bpRow
          ? {
              team_size: bpRow.team_size || '',
              annual_revenue_band: bpRow.annual_revenue_band || '',
              entity_countries: JSON.parse(bpRow.entity_countries_json || '[]'),
              open_to_consortium: Boolean(bpRow.open_to_consortium),
            }
          : null;

        const items = [];
        for (const r of rows || []) {
          try {
            const t = JSON.parse(r.payload_json);
            if (isNonEnglishNotice(t.title, t.summary)) continue;
            const brief = buildQualificationBrief(t, prefs, bp, userCreds || []);
            brief.is_saved = true;
            brief.saved_at = r.saved_at;
            brief.note = r.note || '';
            brief.has_deep_brief = Boolean(r.analysis_json);
            items.push(brief);
          } catch {}
        }

        return jsonResponse(request, 200, { ok: true, total_saved: items.length, items });
      }

      if (request.method === 'POST' && path === '/api/saved-tenders') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Unauthorized' });
        if (!['trial', 'trialing', 'pro'].includes(user.plan_status)) {
          return jsonResponse(request, 403, { error: 'Active trial or Pro subscription required.' });
        }
        const body = await readJsonBody(request);
        const slug = String(body?.slug || '').trim().slice(0, 220);
        const note = String(body?.note || '').trim().slice(0, 500);
        if (!slug) return jsonResponse(request, 400, { error: 'Missing tender slug.' });
        const exists = await env.DB.prepare('SELECT 1 AS ok FROM live_tenders WHERE slug = ?').bind(slug).first();
        if (!exists) return jsonResponse(request, 404, { error: 'Tender not found.' });
        await env.DB.prepare(
          'INSERT OR REPLACE INTO saved_tenders (user_id, slug, note, created_at) VALUES (?, ?, ?, ?)'
        )
          .bind(user.id, slug, note, new Date().toISOString())
          .run();
        return jsonResponse(request, 200, { ok: true, saved: true, slug });
      }

      if (request.method === 'DELETE' && path.startsWith('/api/saved-tenders/')) {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const slug = decodeURIComponent(path.slice('/api/saved-tenders/'.length)).trim();
        if (!slug) return jsonResponse(request, 400, { error: 'Missing tender slug.' });
        await env.DB.prepare('DELETE FROM saved_tenders WHERE user_id = ? AND slug = ?')
          .bind(user.id, slug)
          .run();
        return jsonResponse(request, 200, { ok: true, saved: false, slug });
      }

      // 17. Internal Batch Endpoints (2-3 Worker requests/day total from GitHub Actions!)
      if (request.method === 'GET' && path === '/api/internal/unenriched-tenders') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const limit = Math.min(50, Math.max(1, Number(url.searchParams.get('limit') || 25)));
        const { results: rows } = await env.DB.prepare(
          `SELECT payload_json FROM (
             SELECT payload_json FROM live_tenders
             WHERE analysis_json IS NULL OR analysis_json = ''
             ORDER BY score DESC
             LIMIT 100
           ) ORDER BY RANDOM() LIMIT ?`
        )
          .bind(limit)
          .all();
        const countRow = await env.DB.prepare(
          "SELECT COUNT(*) AS remaining FROM live_tenders WHERE analysis_json IS NULL OR analysis_json = ''"
        ).first();
        const tenders = (rows || [])
          .map((r) => {
            try {
              const t = JSON.parse(r.payload_json);
              if (isNonEnglishNotice(t.title, t.summary)) return null;
              return t;
            } catch {
              return null;
            }
          })
          .filter(Boolean);
        return jsonResponse(request, 200, {
          ok: true,
          remaining_before: Number(countRow?.remaining || 0),
          tenders,
        });
      }

      if (request.method === 'GET' && path === '/api/internal/enriched-tenders') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const { results: rows } = await env.DB.prepare(
          `SELECT slug, uid, payload_json, analysis_json, analyzed_at
           FROM live_tenders
           WHERE analysis_json IS NOT NULL AND analysis_json != ''
           ORDER BY score DESC, updated_at DESC`
        ).all();

        const tenders = [];
        for (const r of rows || []) {
          try {
            const t = JSON.parse(r.payload_json || '{}');
            if (!t.slug && r.slug) t.slug = r.slug;
            if (!t.uid && r.uid) t.uid = r.uid;
            if (isNonEnglishNotice(t.title, t.summary)) continue;
            const dl = computeUtcDaysRemaining(t.deadline_at);
            if (dl !== null && dl < 0) continue;
            let execSum = '';
            try {
              const a = JSON.parse(r.analysis_json || '{}');
              if (a && a.is_true_it_deliverable === false) continue;
              execSum = String(a?.executive_summary || '').trim();
            } catch {}
            t.analyzed_at = r.analyzed_at || t.analyzed_at || t.first_seen_at || null;
            if (execSum) t.executive_summary = execSum;
            tenders.push(t);
          } catch {}
        }

        const dedupedEnriched = deduplicateTenderRecords(tenders);
        return jsonResponse(request, 200, {
          ok: true,
          count: dedupedEnriched.length,
          tenders: dedupedEnriched,
        });
      }

      if (request.method === 'POST' && path === '/api/internal/sync-tenders') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const parsedBody = await readInternalBatchJsonBody(request, 10_000_000);
        if (!parsedBody.ok) {
          return jsonResponse(request, parsedBody.status, { ok: false, error: parsedBody.error });
        }
        const body = parsedBody.data;
        if (!Array.isArray(body?.tenders)) {
          return jsonResponse(request, 400, { ok: false, error: 'Field "tenders" must be an array.' });
        }
        const tenders = body.tenders;
        const prune = Boolean(body?.prune);
        const overwriteAnalysis = Boolean(body?.overwrite_analysis);
        const nowIso = new Date().toISOString();
        const pruneCutoffIso =
          typeof body?.prune_before === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(body.prune_before)
            ? body.prune_before
            : nowIso;

        const stmt = env.DB.prepare(
          overwriteAnalysis
            ? `INSERT INTO live_tenders (slug, uid, region, country_code, title, buyer_name, deadline_at, budget_eur, score, payload_json, analysis_json, analyzed_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(slug) DO UPDATE SET
                 uid = excluded.uid,
                 region = excluded.region,
                 country_code = excluded.country_code,
                 title = excluded.title,
                 buyer_name = excluded.buyer_name,
                 deadline_at = excluded.deadline_at,
                 budget_eur = excluded.budget_eur,
                 score = excluded.score,
                 payload_json = excluded.payload_json,
                 analysis_json = COALESCE(excluded.analysis_json, live_tenders.analysis_json),
                 analyzed_at = COALESCE(excluded.analyzed_at, live_tenders.analyzed_at),
                 updated_at = excluded.updated_at`
            : `INSERT INTO live_tenders (slug, uid, region, country_code, title, buyer_name, deadline_at, budget_eur, score, payload_json, analysis_json, analyzed_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(slug) DO UPDATE SET
                 uid = excluded.uid,
                 region = excluded.region,
                 country_code = excluded.country_code,
                 title = excluded.title,
                 buyer_name = excluded.buyer_name,
                 deadline_at = excluded.deadline_at,
                 budget_eur = excluded.budget_eur,
                 score = excluded.score,
                 payload_json = excluded.payload_json,
                 analysis_json = COALESCE(NULLIF(live_tenders.analysis_json, ''), excluded.analysis_json),
                 analyzed_at = COALESCE(NULLIF(live_tenders.analyzed_at, ''), excluded.analyzed_at),
                 updated_at = excluded.updated_at`
        );
        const deleteStmt = env.DB.prepare('DELETE FROM live_tenders WHERE slug = ?');

        let upserted = 0;
        let vetoedRemoved = 0;
        const CHUNK = 50;
        for (let i = 0; i < tenders.length; i += CHUNK) {
          const slice = tenders.slice(i, i + CHUNK);
          const batch = [];
          for (const t of slice) {
            if (!t?.slug || !t?.uid) continue;
            if ((t.analysis && t.analysis.is_true_it_deliverable === false) || isNonEnglishNotice(t.title, t.summary)) {
              batch.push(deleteStmt.bind(t.slug));
              vetoedRemoved += 1;
              continue;
            }
            const compact = {
              slug: t.slug,
              uid: t.uid,
              region: t.region || 'UK',
              country_code: t.country_code || 'GB',
              country_name: t.country_name || '',
              title: t.title || '',
              buyer: { name: t.buyer?.name || 'Public Buyer' },
              budget: t.budget || null,
              deadline_at: t.deadline_at || null,
              published_at: t.published_at || null,
              first_seen_at: t.first_seen_at || t.published_at || nowIso,
              taxonomy: { categories: t.taxonomy?.categories || [] },
              summary: t.summary || '',
              portal_url: t.portal_url || '',
              fit_score: Number(t.fit_score ?? t.score ?? 0),
              score: Number(t.fit_score ?? t.score ?? 0),
              verdict: t.verdict || 'REVIEW',
            };
            const analysisJson = t.analysis ? JSON.stringify(t.analysis) : null;
            const analyzedAt = t.analyzed_at || (t.analysis?._meta?.analyzed_at ?? null);
            batch.push(
              stmt.bind(
                compact.slug,
                compact.uid,
                compact.region,
                compact.country_code,
                compact.title,
                compact.buyer.name,
                compact.deadline_at,
                compact.budget?.amount_eur ?? null,
                compact.score,
                JSON.stringify(compact),
                analysisJson,
                analyzedAt,
                nowIso
              )
            );
            upserted += 1;
          }
          if (batch.length) await env.DB.batch(batch);
        }

        let prunedStale = 0;
        let duplicatesRemoved = 0;
        if (prune && (upserted > 0 || Boolean(body?.allow_prune))) {
          const pruneRes = await env.DB.prepare('DELETE FROM live_tenders WHERE updated_at < ?')
            .bind(pruneCutoffIso)
            .run();
          prunedStale = Number(pruneRes?.meta?.changes || 0);
          duplicatesRemoved = await pruneD1DuplicateLiveTenders(env.DB);
        }

        return jsonResponse(request, 200, {
          ok: true,
          synced_at: nowIso,
          upserted,
          vetoed_removed: vetoedRemoved,
          pruned_stale: prunedStale,
          duplicates_removed: duplicatesRemoved,
        });
      }

      if (request.method === 'GET' && path === '/api/internal/subscribers') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const { results: subs } = await env.DB.prepare(
          `SELECT u.id, u.email, u.company_name, u.plan_status, u.trial_ends_at, u.unsubscribe_token,
                  p.target_markets_json, p.categories_json, p.min_value_eur, p.min_lead_days,
                  p.must_have_keywords, p.exclude_keywords, p.digest_frequency, p.last_email_sent_at,
                  bp.team_size, bp.annual_revenue_band, bp.entity_countries_json, bp.open_to_consortium,
                  w.url AS webhook_url, w.hmac_secret AS webhook_secret, w.active AS webhook_active, w.last_webhook_sent_at
           FROM users u
           JOIN preferences p ON p.user_id = u.id
           LEFT JOIN business_profiles bp ON bp.user_id = u.id
           LEFT JOIN subscriber_webhooks w ON w.user_id = u.id
           WHERE u.plan_status IN ('trial', 'trialing', 'pro')`
        ).all();

        const { results: allCreds } = await env.DB.prepare(
          `SELECT uc.user_id, c.slug, c.label FROM user_credentials uc JOIN capability_catalog c ON c.id = uc.catalog_id`
        ).all();
        const credsByUser = {};
        for (const row of allCreds || []) {
          if (!credsByUser[row.user_id]) credsByUser[row.user_id] = [];
          credsByUser[row.user_id].push({ slug: row.slug, label: row.label });
        }

        return jsonResponse(request, 200, {
          ok: true,
          subscribers: (subs || []).map((s) => ({
            ...s,
            credentials: credsByUser[s.id] || [],
          })),
        });
      }

      if (request.method === 'POST' && path === '/api/internal/mark-dispatched') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const nowIso = new Date().toISOString();
        const updates = Array.isArray(body?.updates) ? body.updates : [];

        for (const u of updates) {
          if (!u.user_id) continue;
          if (u.email_sent_at) {
            await env.DB.prepare('UPDATE preferences SET last_email_sent_at = ? WHERE user_id = ?')
              .bind(u.email_sent_at, u.user_id)
              .run();
            await env.DB.prepare(
              'INSERT INTO delivery_log (id, user_id, sent_at, tender_uids_json, resend_message_id, status) VALUES (?, ?, ?, ?, ?, ?)'
            )
              .bind(crypto.randomUUID(), u.user_id, u.email_sent_at, JSON.stringify(u.tender_uids || []), u.resend_message_id || null, 'sent')
              .run();
          }
          if (u.webhook_sent_at) {
            await env.DB.prepare('UPDATE subscriber_webhooks SET last_webhook_sent_at = ?, failure_count = 0 WHERE user_id = ?')
              .bind(u.webhook_sent_at, u.user_id)
              .run();
          }
        }

        // Daily TTL hygiene: prune expired sessions & magic links so D1 stays tiny
        await env.DB.prepare('DELETE FROM sessions WHERE expires_at < ?').bind(nowIso).run();
        await env.DB.prepare('DELETE FROM magic_links WHERE expires_at < ?').bind(nowIso).run();

        return jsonResponse(request, 200, { ok: true, updated: updates.length });
      }

      // 18. Internal Social Media Agent Endpoints (uses columns on live_tenders)
      if (request.method === 'GET' && path === '/api/internal/social/pool') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const limit = Math.min(250, Math.max(10, Number(url.searchParams.get('limit') || 200)));
        const { results } = await env.DB.prepare(
          `SELECT slug, uid, region, country_code, title, buyer_name, deadline_at, budget_eur, score, payload_json, analysis_json, updated_at, roundup_featured_at
           FROM live_tenders
           WHERE title IS NOT NULL AND title != ''
             AND buyer_name IS NOT NULL AND buyer_name != ''
             AND analysis_json IS NOT NULL AND analysis_json != ''
           ORDER BY (roundup_featured_at IS NULL) DESC, (budget_eur > 0) DESC, roundup_featured_at ASC, score DESC
           LIMIT ?`
        )
          .bind(limit)
          .all();
        const tenders = (results || [])
          .map((r) => {
            let payload = {};
            let analysis = null;
            try { payload = JSON.parse(r.payload_json || '{}'); } catch {}
            try { analysis = r.analysis_json ? JSON.parse(r.analysis_json) : null; } catch {}
            if (isNonEnglishNotice(r.title, payload?.summary || '')) return null;
            return {
              slug: r.slug,
              uid: r.uid,
              region: r.region,
              country_code: r.country_code,
              title: r.title,
              buyer_name: r.buyer_name,
              deadline_at: r.deadline_at,
              budget_eur: r.budget_eur,
              score: r.score,
              roundup_featured_at: r.roundup_featured_at || null,
              payload,
              analysis,
            };
          })
          .filter(Boolean);
        return jsonResponse(request, 200, { ok: true, count: tenders.length, tenders });
      }

      if (request.method === 'POST' && path === '/api/internal/social/roundup-mark') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        let body = {};
        try { body = await request.json(); } catch {}
        const slugs = Array.isArray(body.slugs) ? body.slugs.map((s) => String(s || '').trim()).filter(Boolean).slice(0, 20) : [];
        const nowIso = new Date().toISOString();
        let marked = 0;
        for (const slug of slugs) {
          const res = await env.DB.prepare('UPDATE live_tenders SET roundup_featured_at = ? WHERE slug = ?')
            .bind(nowIso, slug)
            .run();
          marked += Number(res?.meta?.changes || 0);
        }
        return jsonResponse(request, 200, { ok: true, marked, updated_at: nowIso });
      }

      if (request.method === 'GET' && path === '/api/internal/social/next') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const nowMs = Date.now();
        const minDl = new Date(nowMs + 7 * 86400_000).toISOString().slice(0, 10);
        const maxDl = new Date(nowMs + 60 * 86400_000).toISOString().slice(0, 10);
        const { results: enrichedRows } = await env.DB.prepare(
          `SELECT slug, uid, region, country_code, title, buyer_name, deadline_at, budget_eur, score, payload_json, analysis_json, updated_at
           FROM live_tenders
           WHERE social_status IS NULL
             AND title IS NOT NULL AND title != ''
             AND buyer_name IS NOT NULL AND buyer_name != ''
             AND analysis_json IS NOT NULL AND analysis_json != ''
             AND (deadline_at IS NULL OR deadline_at = '' OR (substr(deadline_at, 1, 10) >= ? AND substr(deadline_at, 1, 10) <= ?))
           ORDER BY score DESC, updated_at DESC
           LIMIT 40`
        )
          .bind(minDl, maxDl)
          .all();

        const pool = (enrichedRows || []).filter((r) => {
          try {
            const p = JSON.parse(r.payload_json || '{}');
            return !isNonEnglishNotice(r.title, p?.summary || '');
          } catch {
            return !isNonEnglishNotice(r.title, '');
          }
        });
        const priced = pool.filter((r) => Number(r.budget_eur || 0) > 0);
        const unpriced = pool.filter((r) => !r.budget_eur || Number(r.budget_eur) <= 0);
        let chosenPool = pool;
        if (priced.length > 0 && unpriced.length > 0) {
          chosenPool = Math.random() < 0.70 ? priced : unpriced;
        } else if (priced.length > 0) {
          chosenPool = priced;
        }

        const candidate = pickRandomSocialCandidate(chosenPool);
        if (!candidate) {
          return jsonResponse(request, 200, { ok: true, tender: null });
        }
        let payload = {};
        let analysis = null;
        try { payload = JSON.parse(candidate.payload_json || '{}'); } catch {}
        try { analysis = candidate.analysis_json ? JSON.parse(candidate.analysis_json) : null; } catch {}
        return jsonResponse(request, 200, {
          ok: true,
          tender: {
            slug: candidate.slug,
            uid: candidate.uid,
            region: candidate.region,
            country_code: candidate.country_code,
            title: candidate.title,
            buyer_name: candidate.buyer_name,
            deadline_at: candidate.deadline_at,
            budget_eur: candidate.budget_eur,
            score: candidate.score,
            updated_at: candidate.updated_at,
            payload,
            analysis,
          },
        });
      }

      if (request.method === 'POST' && path === '/api/internal/social/status') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const slug = String(body?.slug || '').trim();
        const uid = String(body?.uid || '').trim();
        const status = body?.status === null ? null : String(body?.status || '').trim();

        if (!slug && !uid) {
          return jsonResponse(request, 400, { error: 'slug or uid is required' });
        }
        if (!isValidSocialStatus(status)) {
          return jsonResponse(request, 400, { error: 'Invalid social_status' });
        }

        const nowIso = new Date().toISOString();
        const result = slug
          ? await env.DB.prepare('UPDATE live_tenders SET social_status = ?, social_updated_at = ? WHERE slug = ?')
              .bind(status, nowIso, slug)
              .run()
          : await env.DB.prepare('UPDATE live_tenders SET social_status = ?, social_updated_at = ? WHERE uid = ?')
              .bind(status, nowIso, uid)
              .run();

        return jsonResponse(request, 200, {
          ok: true,
          slug: slug || null,
          uid: uid || null,
          status,
          updated_at: nowIso,
          changes: result?.meta?.changes ?? 0,
        });
      }

      // 19. Internal Partner Registry & Monthly Payout Ledger (Protected by INTERNAL_DIGEST_SECRET)
      if (request.method === 'POST' && path === '/api/internal/partners') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const code = String(body?.code || '').trim().toLowerCase();
        const name = String(body?.name || '').trim().slice(0, 120);
        const email = String(body?.email || '').trim().toLowerCase().slice(0, 160);
        const payoutMethod = String(body?.payout_method || 'wise').trim().toLowerCase();
        const payoutDetails = String(body?.payout_details || '').trim().slice(0, 240);
        const commissionPct = Math.max(1, Math.min(80, Math.round(Number(body?.commission_pct ?? 10))));
        const status = String(body?.status || 'active').trim().toLowerCase();
        const notes = String(body?.notes || '').trim().slice(0, 500);

        if (!/^[a-z0-9_-]{2,48}$/.test(code)) {
          return jsonResponse(request, 400, { error: 'code must match [a-z0-9_-]{2,48}' });
        }
        if (!name || !email.includes('@')) {
          return jsonResponse(request, 400, { error: 'Valid name and email are required' });
        }
        if (!['wise', 'paypal'].includes(payoutMethod)) {
          return jsonResponse(request, 400, { error: 'payout_method must be wise or paypal' });
        }
        if (!['active', 'paused'].includes(status)) {
          return jsonResponse(request, 400, { error: 'status must be active or paused' });
        }

        const domain = String(body?.domain || '').trim().toLowerCase() || extractBusinessDomain(email);
        const nowIso = new Date().toISOString();
        await env.DB.prepare(
          `INSERT INTO partners (code, name, email, domain, payout_method, payout_details, commission_pct, status, notes, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(code) DO UPDATE SET
             name = excluded.name,
             email = excluded.email,
             domain = excluded.domain,
             payout_method = excluded.payout_method,
             payout_details = excluded.payout_details,
             commission_pct = excluded.commission_pct,
             status = excluded.status,
             notes = excluded.notes,
             updated_at = excluded.updated_at`
        )
          .bind(code, name, email, domain, payoutMethod, payoutDetails, commissionPct, status, notes, nowIso, nowIso)
          .run();

        return jsonResponse(request, 200, {
          ok: true,
          partner: {
            code,
            name,
            email,
            domain,
            payout_method: payoutMethod,
            payout_details: payoutDetails,
            commission_pct: commissionPct,
            status,
            referral_url: `${appOrigin}/?ref=${code}`,
            readiness_url: `${appOrigin}/tools/readiness-check/?ref=${code}`,
          },
        });
      }

      if (request.method === 'GET' && path === '/api/internal/partners') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const nowIso = new Date().toISOString();
        const { results: partnerRows } = await env.DB.prepare(
          'SELECT * FROM partners ORDER BY created_at DESC'
        ).all();
        const { results: signupRows } = await env.DB.prepare(
          'SELECT referred_by, COUNT(*) AS signups FROM users WHERE referred_by IS NOT NULL GROUP BY referred_by'
        ).all();
        const { results: commRows } = await env.DB.prepare(
          'SELECT partner_code, status, commission_cents, eligible_at FROM partner_commissions'
        ).all();

        const signupMap = new Map((signupRows || []).map((r) => [r.referred_by, Number(r.signups || 0)]));
        const statsMap = new Map();
        for (const c of commRows || []) {
          const cur = statsMap.get(c.partner_code) || {
            pending_hold_cents: 0,
            eligible_cents: 0,
            paid_cents: 0,
            voided_cents: 0,
          };
          const amt = Number(c.commission_cents || 0);
          if (c.status === 'paid') cur.paid_cents += amt;
          else if (c.status === 'voided') cur.voided_cents += amt;
          else if (c.status === 'pending_hold') {
            if (String(c.eligible_at || '') <= nowIso) cur.eligible_cents += amt;
            else cur.pending_hold_cents += amt;
          }
          statsMap.set(c.partner_code, cur);
        }

        return jsonResponse(request, 200, {
          ok: true,
          as_of: nowIso,
          partners: (partnerRows || []).map((p) => ({
            ...p,
            referred_signups: signupMap.get(p.code) || 0,
            ...(statsMap.get(p.code) || {
              pending_hold_cents: 0,
              eligible_cents: 0,
              paid_cents: 0,
              voided_cents: 0,
            }),
            referral_url: `${appOrigin}/?ref=${p.code}`,
          })),
        });
      }

      if (request.method === 'GET' && path === '/api/internal/partners/payout-preview') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const nowIso = url.searchParams.get('as_of') || new Date().toISOString();
        const minPayoutCents = Math.max(0, Number(url.searchParams.get('min_cents') || 5000));
        const { results: partners } = await env.DB.prepare('SELECT * FROM partners').all();
        const { results: pending } = await env.DB.prepare(
          "SELECT * FROM partner_commissions WHERE status = 'pending_hold' AND eligible_at <= ? ORDER BY paid_at ASC"
        )
          .bind(nowIso)
          .all();
        const partnerMap = new Map((partners || []).map((p) => [p.code, p]));
        return jsonResponse(request, 200, {
          ok: true,
          ...summarizeMonthlyPayouts(pending || [], partnerMap, nowIso, minPayoutCents),
        });
      }

      if (request.method === 'POST' && path === '/api/internal/partners/mark-paid') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const partnerCode = String(body?.partner_code || '').trim().toLowerCase();
        const payoutBatchId = String(body?.payout_batch_id || `batch-${new Date().toISOString().slice(0, 7)}`).trim().slice(0, 80);
        const payoutReference = String(body?.payout_reference || '').trim().slice(0, 160);
        const commissionIds = Array.isArray(body?.commission_ids)
          ? body.commission_ids.map((x) => String(x || '').trim()).filter(Boolean)
          : [];

        if (!payoutReference) {
          return jsonResponse(request, 400, { error: 'payout_reference (Wise/PayPal transaction reference) is required' });
        }
        if (!partnerCode && commissionIds.length === 0) {
          return jsonResponse(request, 400, { error: 'Provide partner_code or commission_ids' });
        }

        const nowIso = new Date().toISOString();
        let updated = 0;
        if (commissionIds.length > 0) {
          for (const cid of commissionIds) {
            const res = await env.DB.prepare(
              `UPDATE partner_commissions
               SET status = 'paid', payout_batch_id = ?, payout_reference = ?, payout_sent_at = ?, updated_at = ?
               WHERE id = ? AND status = 'pending_hold'`
            )
              .bind(payoutBatchId, payoutReference, nowIso, nowIso, cid)
              .run();
            updated += res?.meta?.changes ?? 0;
          }
        } else {
          const res = await env.DB.prepare(
            `UPDATE partner_commissions
             SET status = 'paid', payout_batch_id = ?, payout_reference = ?, payout_sent_at = ?, updated_at = ?
             WHERE partner_code = ? AND status = 'pending_hold' AND eligible_at <= ?`
          )
            .bind(payoutBatchId, payoutReference, nowIso, nowIso, partnerCode, nowIso)
            .run();
          updated = res?.meta?.changes ?? 0;
        }

        return jsonResponse(request, 200, {
          ok: true,
          payout_batch_id: payoutBatchId,
          payout_reference: payoutReference,
          marked_paid_count: updated,
          marked_at: nowIso,
        });
      }

      // 19b. Internal Partner Leads Bulk Sync, Known Domains, Suppression & Outreach Queue (Protected by INTERNAL_DIGEST_SECRET)
      if (request.method === 'GET' && path === '/api/internal/leads/domains') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const [leadRows, partnerRows, suppRows] = await Promise.all([
          env.DB.prepare('SELECT email, website FROM partner_leads').all(),
          env.DB.prepare('SELECT email, domain FROM partners').all(),
          env.DB.prepare('SELECT email, domain FROM outreach_suppressions').all().catch(() => ({ results: [] })),
        ]);
        const domains = new Set();
        const emails = new Set();
        const addDomainFromUrl = (u) => {
          try {
            const host = new URL(String(u || '').trim()).hostname.toLowerCase().replace(/^www\./, '');
            if (host) domains.add(host);
          } catch {}
        };
        for (const r of leadRows.results || []) {
          const em = String(r.email || '').trim().toLowerCase();
          if (em) {
            emails.add(em);
            const d = extractBusinessDomain(em);
            if (d) domains.add(d);
          }
          addDomainFromUrl(r.website);
        }
        for (const p of partnerRows.results || []) {
          const em = String(p.email || '').trim().toLowerCase();
          if (em) emails.add(em);
          const d = String(p.domain || '').trim().toLowerCase() || extractBusinessDomain(em);
          if (d) domains.add(d);
        }
        for (const s of suppRows.results || []) {
          const em = String(s.email || '').trim().toLowerCase();
          if (em) emails.add(em);
          const d = String(s.domain || '').trim().toLowerCase() || extractBusinessDomain(em);
          if (d) domains.add(d);
        }
        return jsonResponse(request, 200, {
          ok: true,
          domains: Array.from(domains),
          emails: Array.from(emails),
        });
      }

      if (request.method === 'POST' && path === '/api/internal/leads/sync') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const rows = Array.isArray(body?.leads) ? body.leads : [];
        if (!rows.length) return jsonResponse(request, 400, { error: 'leads array required' });

        const suppRes = await env.DB.prepare('SELECT email, domain FROM outreach_suppressions').all().catch(() => ({ results: [] }));
        const suppressedEmails = new Set((suppRes.results || []).map((s) => String(s.email || '').toLowerCase()).filter(Boolean));
        const suppressedDomains = new Set((suppRes.results || []).map((s) => String(s.domain || '').toLowerCase()).filter(Boolean));

        const nowIso = new Date().toISOString();
        let inserted = 0;
        let skippedSuppressed = 0;
        const stmts = [];
        for (const r of rows.slice(0, 200)) {
          const email = String(r.email || '').trim().toLowerCase().slice(0, 160);
          if (!email || !email.includes('@')) continue;
          const bDom = extractBusinessDomain(email);
          if (suppressedEmails.has(email) || (bDom && suppressedDomains.has(bDom))) {
            skippedSuppressed += 1;
            continue;
          }
          stmts.push(
            env.DB.prepare(
              `INSERT OR IGNORE INTO partner_leads
               (id, contact_name, role, email, business_name, website, country, category, services_focus, personalization_note, source_url, status, emails_sent, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', 0, ?, ?)`
            ).bind(
              crypto.randomUUID(),
              String(r.contact_name || '').trim().slice(0, 120),
              String(r.role || '').trim().slice(0, 120),
              email,
              String(r.business_name || '').trim().slice(0, 160),
              String(r.website || '').trim().slice(0, 240),
              String(r.country || '').trim().slice(0, 40),
              String(r.category || '').trim().slice(0, 100),
              String(r.services_focus || '').trim().slice(0, 240),
              String(r.personalization_note || '').trim().slice(0, 400),
              String(r.source_url || '').trim().slice(0, 240),
              nowIso,
              nowIso
            )
          );
        }
        if (stmts.length) {
          const results = await env.DB.batch(stmts);
          for (const res of results) {
            inserted += res?.meta?.changes ?? 0;
          }
        }
        return jsonResponse(request, 200, { ok: true, received: rows.length, inserted, skipped_suppressed: skippedSuppressed });
      }

      if (request.method === 'GET' && path === '/api/internal/leads/outreach-queue') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const maxEmail1 = Math.max(0, Math.min(25, Number(url.searchParams.get('max_email1') ?? 4)));
        const maxEmail2 = Math.max(0, Math.min(15, Number(url.searchParams.get('max_email2') ?? 2)));
        const followupDays = Math.max(3, Math.min(30, Number(url.searchParams.get('followup_days') ?? 6)));
        const market = String(url.searchParams.get('market') || 'all').trim();
        const followupCutoffIso = new Date(Date.now() - followupDays * 24 * 60 * 60 * 1000).toISOString();

        const [suppRes, partnerRes, dueFollowupsRes, newLeadsRes] = await Promise.all([
          env.DB.prepare('SELECT email, domain FROM outreach_suppressions').all().catch(() => ({ results: [] })),
          env.DB.prepare('SELECT email, domain FROM partners').all(),
          env.DB.prepare(
            `SELECT * FROM partner_leads
             WHERE status = 'email_1_sent'
               AND emails_sent = 1
               AND replied_at IS NULL
               AND last_emailed_at IS NOT NULL
               AND last_emailed_at <= ?
             ORDER BY last_emailed_at ASC
             LIMIT 60`
          ).bind(followupCutoffIso).all(),
          env.DB.prepare(
            `SELECT * FROM partner_leads
             WHERE status = 'new'
               AND emails_sent = 0
               AND replied_at IS NULL
             ORDER BY (contact_name != '') DESC, created_at ASC
             LIMIT 120`
          ).all(),
        ]);

        const blockedEmails = new Set();
        const blockedDomains = new Set();
        for (const s of [...(suppRes.results || []), ...(partnerRes.results || [])]) {
          const em = String(s.email || '').trim().toLowerCase();
          if (em) blockedEmails.add(em);
          const d = String(s.domain || '').trim().toLowerCase() || extractBusinessDomain(em);
          if (d) blockedDomains.add(d);
        }

        const isAllowedLead = (l) => {
          const em = String(l.email || '').trim().toLowerCase();
          if (!em || blockedEmails.has(em)) return false;
          const d = extractBusinessDomain(em);
          if (d && blockedDomains.has(d)) return false;
          if (market !== 'all' && String(l.country || '').toLowerCase() !== market.toLowerCase()) return false;
          return true;
        };

        const email2Candidates = (dueFollowupsRes.results || []).filter(isAllowedLead).slice(0, maxEmail2);
        const email1Candidates = (newLeadsRes.results || []).filter(isAllowedLead).slice(0, maxEmail1);

        return jsonResponse(request, 200, {
          ok: true,
          followup_cutoff_iso: followupCutoffIso,
          email_2_due: email2Candidates,
          email_1_new: email1Candidates,
        });
      }

      if (request.method === 'POST' && path === '/api/internal/leads/mark-sent') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const id = String(body?.id || '').trim();
        const step = Number(body?.step || 0);
        const subject = String(body?.subject || '').trim().slice(0, 200);
        const resendId = String(body?.resend_id || '').trim().slice(0, 120);
        if (!id || (step !== 1 && step !== 2)) {
          return jsonResponse(request, 400, { error: 'Valid lead id and step (1 or 2) required.' });
        }
        const nowIso = new Date().toISOString();
        const nextStatus = step === 1 ? 'email_1_sent' : 'email_2_sent';
        const expectedPrevStatus = step === 1 ? 'new' : 'email_1_sent';
        const res = await env.DB.prepare(
          `UPDATE partner_leads
           SET status = ?,
               emails_sent = ?,
               last_emailed_at = ?,
               first_subject = COALESCE(NULLIF(first_subject, ''), ?),
               last_resend_id = ?,
               updated_at = ?
           WHERE id = ?
             AND status = ?
             AND replied_at IS NULL
             AND emails_sent < 2`
        )
          .bind(nextStatus, step, nowIso, subject || null, resendId || null, nowIso, id, expectedPrevStatus)
          .run();
        return jsonResponse(request, 200, {
          ok: true,
          id,
          status: nextStatus,
          updated: res?.meta?.changes ?? 0,
          sent_at: nowIso,
        });
      }

      if (request.method === 'POST' && path === '/api/internal/leads/suppress') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const email = String(body?.email || '').trim();
        const reason = String(body?.reason || 'bounced').trim().toLowerCase();
        const res = await suppressAndDeleteLead(env, email, reason);
        if (!res.ok) return jsonResponse(request, 400, { error: 'Valid email required.' });
        return jsonResponse(request, 200, res);
      }

      if (request.method === 'POST' && path === '/api/internal/leads/prune') {
        if (!checkInternalAuth(request, env)) return jsonResponse(request, 401, { error: 'Unauthorized' });
        const body = await readJsonBody(request);
        const holdDays = Math.max(1, Math.min(90, Number(body?.hold_days ?? 14)));
        const cutoffIso = new Date(Date.now() - holdDays * 24 * 60 * 60 * 1000).toISOString();
        const res = await env.DB.prepare(
          `DELETE FROM partner_leads
           WHERE status = 'email_2_sent'
             AND emails_sent >= 2
             AND last_emailed_at IS NOT NULL
             AND last_emailed_at <= ?`
        )
          .bind(cutoffIso)
          .run();
        return jsonResponse(request, 200, {
          ok: true,
          hold_days: holdDays,
          cutoff_iso: cutoffIso,
          pruned_count: res?.meta?.changes ?? 0,
        });
      }

      // 20. Founder Operations Desk Admin API (/api/admin/* — gated by ADMIN_EMAILS + optional TOTP 2FA)
      if (path.startsWith('/api/admin/')) {
        const admin = await getAdminSession(request, env);
        if (!admin) {
          return jsonResponse(request, 403, { error: 'Forbidden' });
        }

        if (request.method === 'GET' && path === '/api/admin/status') {
          return jsonResponse(request, 200, {
            ok: true,
            email: admin.user.email,
            totp_enabled: admin.totpEnabled,
            needs_2fa: admin.needs2fa,
          });
        }

        if (request.method === 'POST' && path === '/api/admin/2fa/verify') {
          const body = await readJsonBody(request);
          const code = String(body?.code || '').trim();
          const valid = await verifyTotpCode(admin.user.totp_secret, code);
          if (!valid) {
            return jsonResponse(request, 400, { error: 'Invalid 6-digit authenticator code. Please try again.' });
          }
          const nowIso = new Date().toISOString();
          await env.DB.prepare('UPDATE sessions SET admin_2fa_verified_at = ? WHERE token_hash = ?')
            .bind(nowIso, admin.tokenHash)
            .run();
          return jsonResponse(request, 200, { ok: true, verified_at: nowIso });
        }

        // All remaining /api/admin/* endpoints require 2FA verification when totp_enabled == 1
        if (admin.needs2fa) {
          return jsonResponse(request, 403, { error: '2FA verification required', needs_2fa: true });
        }

        if (request.method === 'POST' && path === '/api/admin/2fa/setup') {
          const secret = generateTotpSecret(20);
          const nowIso = new Date().toISOString();
          await env.DB.prepare('UPDATE users SET totp_secret = ?, updated_at = ? WHERE id = ?')
            .bind(secret, nowIso, admin.user.id)
            .run();
          const label = encodeURIComponent(`OpenITTenders:${admin.user.email}`);
          const otpauthUri = `otpauth://totp/${label}?secret=${secret}&issuer=OpenITTenders&algorithm=SHA1&digits=6&period=30`;
          return jsonResponse(request, 200, {
            ok: true,
            secret,
            otpauth_uri: otpauthUri,
          });
        }

        if (request.method === 'POST' && path === '/api/admin/2fa/enable') {
          const body = await readJsonBody(request);
          const code = String(body?.code || '').trim();
          const fresh = await env.DB.prepare('SELECT totp_secret FROM users WHERE id = ?').bind(admin.user.id).first();
          const valid = await verifyTotpCode(fresh?.totp_secret, code);
          if (!valid) {
            return jsonResponse(request, 400, { error: 'Invalid 6-digit code. Check your authenticator app and try again.' });
          }
          const nowIso = new Date().toISOString();
          await env.DB.prepare('UPDATE users SET totp_enabled = 1, updated_at = ? WHERE id = ?')
            .bind(nowIso, admin.user.id)
            .run();
          await env.DB.prepare('UPDATE sessions SET admin_2fa_verified_at = ? WHERE token_hash = ?')
            .bind(nowIso, admin.tokenHash)
            .run();
          return jsonResponse(request, 200, { ok: true, totp_enabled: true });
        }

        if (request.method === 'POST' && path === '/api/admin/2fa/disable') {
          const body = await readJsonBody(request);
          const code = String(body?.code || '').trim();
          const valid = await verifyTotpCode(admin.user.totp_secret, code);
          if (!valid) {
            return jsonResponse(request, 400, { error: 'Enter your current 6-digit authenticator code to disable 2FA.' });
          }
          const nowIso = new Date().toISOString();
          await env.DB.prepare('UPDATE users SET totp_enabled = 0, totp_secret = NULL, updated_at = ? WHERE id = ?')
            .bind(nowIso, admin.user.id)
            .run();
          await env.DB.prepare('UPDATE sessions SET admin_2fa_verified_at = NULL WHERE token_hash = ?')
            .bind(admin.tokenHash)
            .run();
          return jsonResponse(request, 200, { ok: true, totp_enabled: false });
        }

        if (request.method === 'POST' && path === '/api/admin/send-test-digest') {
          const state = await loadUserFullState(env, admin.user.id);
          const { results: tenderRows } = await env.DB.prepare(
            "SELECT payload_json, analysis_json FROM live_tenders WHERE title IS NOT NULL AND title != '' AND analysis_json IS NOT NULL AND analysis_json != '' ORDER BY score DESC, updated_at DESC LIMIT 250"
          ).all();
          const parsedTenders = [];
          for (const r of tenderRows || []) {
            try {
              const t = JSON.parse(r.payload_json || '{}');
              if (isNonEnglishNotice(t.title, t.summary)) continue;
              const d = computeUtcDaysRemaining(t.deadline_at);
              if (d == null || d >= 0) {
                try {
                  const a = JSON.parse(r.analysis_json || '{}');
                  if (a && a.is_true_it_deliverable === false) continue;
                  if (a?.executive_summary) t.executive_summary = String(a.executive_summary).trim();
                } catch {}
                parsedTenders.push(t);
              }
            } catch {}
          }
          const dedupedDigestPool = deduplicateTenderRecords(parsedTenders);
          const matched = matchTendersForPrefs(dedupedDigestPool, state.preferences, null).slice(0, 8);
          const readinessMap = {};
          for (const t of matched) {
            readinessMap[t.uid || t.slug] = evaluateTenderReadiness(
              t,
              state.preferences,
              state.business_profile,
              state.credentials
            );
          }
          const html = renderDigestHtml(
            admin.user,
            matched,
            appOrigin,
            readinessMap,
            state.preferences?.digest_frequency || 'daily'
          );
          const sent = await sendResendEmail(env, {
            to: admin.user.email,
            subject: `Today's Open IT Tenders briefing (${matched.length} new)`,
            html,
          });
          if (!sent.ok) {
            return jsonResponse(request, 502, { ok: false, error: sent.error || 'Failed to send test digest.' });
          }
          return jsonResponse(request, 200, {
            ok: true,
            to: admin.user.email,
            matched_count: matched.length,
            resend_id: sent.id,
          });
        }

        if (request.method === 'GET' && path === '/api/admin/overview') {
          const nowIso = new Date().toISOString();
          const since24hIso = new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString();
          const since7dDay = new Date(Date.now() - 7 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
          const since30dDay = new Date(Date.now() - 30 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
          const [usersRes, tendersRes, regionsRes, commRes, partnersRes, activityTenders, activityLeads, utmRes, utmSignupsRes] =
            await Promise.all([
              env.DB.prepare('SELECT plan_status, COUNT(*) AS cnt FROM users GROUP BY plan_status').all(),
              env.DB.prepare(
                'SELECT COUNT(*) AS total, SUM(CASE WHEN analysis_json IS NOT NULL THEN 1 ELSE 0 END) AS enriched FROM live_tenders'
              ).first(),
              env.DB.prepare(
                'SELECT region, COUNT(*) AS total, SUM(CASE WHEN analysis_json IS NOT NULL THEN 1 ELSE 0 END) AS enriched FROM live_tenders GROUP BY region ORDER BY total DESC'
              ).all(),
              env.DB.prepare('SELECT * FROM partner_commissions').all(),
              env.DB.prepare('SELECT * FROM partners').all(),
              env.DB.prepare(
                `SELECT
                   SUM(CASE WHEN COALESCE(json_extract(payload_json, '$.first_seen_at'), updated_at) >= ? THEN 1 ELSE 0 END) AS new_tenders_24h,
                   SUM(CASE WHEN analyzed_at >= ? THEN 1 ELSE 0 END) AS enriched_24h,
                   SUM(CASE WHEN social_updated_at >= ? THEN 1 ELSE 0 END) AS social_runs_24h,
                   SUM(CASE WHEN social_updated_at >= ? AND social_status IN ('approved', 'published') THEN 1 ELSE 0 END) AS social_approved_24h
                 FROM live_tenders`
              )
                .bind(since24hIso, since24hIso, since24hIso, since24hIso)
                .first(),
              env.DB.prepare(
                `SELECT
                   COUNT(*) AS total_leads,
                   SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS new_leads_24h,
                   SUM(CASE WHEN status = 'new' THEN 1 ELSE 0 END) AS uncontacted_leads,
                   SUM(CASE WHEN status IN ('email_1_sent', 'email_2_sent') THEN 1 ELSE 0 END) AS in_sequence_leads
                 FROM partner_leads`
              )
                .bind(since24hIso)
                .first()
                .catch(() => ({ total_leads: 0, new_leads_24h: 0, uncontacted_leads: 0, in_sequence_leads: 0 })),
              env.DB.prepare(
                `SELECT
                   utm_source,
                   utm_medium,
                   utm_campaign,
                   SUM(CASE WHEN day_utc >= ? THEN clicks ELSE 0 END) AS clicks_7d,
                   SUM(clicks) AS clicks_30d
                 FROM utm_daily_stats
                 WHERE day_utc >= ?
                 GROUP BY utm_source, utm_medium, utm_campaign
                 ORDER BY clicks_30d DESC, clicks_7d DESC
                 LIMIT 25`
              )
                .bind(since7dDay, since30dDay)
                .all()
                .catch(() => ({ results: [] })),
              env.DB.prepare(
                `SELECT utm_source, COALESCE(utm_campaign, '') AS utm_campaign, COUNT(*) AS signups
                 FROM users
                 WHERE utm_source IS NOT NULL AND utm_source != ''
                 GROUP BY utm_source, COALESCE(utm_campaign, '')`
              )
                .all()
                .catch(() => ({ results: [] })),
            ]);

          const planCounts = {};
          for (const r of usersRes.results || []) {
            planCounts[r.plan_status || 'unknown'] = Number(r.cnt || 0);
          }
          const proCount = planCounts.pro || 0;
          const trialingCount = (planCounts.trialing || 0) + (planCounts.trial || 0);
          const totalUsers = Object.values(planCounts).reduce((a, b) => a + b, 0);

          const commRows = commRes.results || [];
          let pendingHoldCents = 0;
          let eligibleCents = 0;
          let paidCents = 0;
          for (const c of commRows) {
            const amt = Number(c.commission_cents || 0);
            if (c.status === 'paid') paidCents += amt;
            else if (c.status === 'pending_hold') {
              if (String(c.eligible_at || '') <= nowIso) eligibleCents += amt;
              else pendingHoldCents += amt;
            }
          }
          const partnerMap = new Map((partnersRes.results || []).map((p) => [p.code, p]));
          const payoutSummary = summarizeMonthlyPayouts(commRows, partnerMap, nowIso, 5000);

          return jsonResponse(request, 200, {
            ok: true,
            as_of: nowIso,
            subscribers: {
              total: totalUsers,
              pro: proCount,
              trialing: trialingCount,
              cancelled: planCounts.cancelled || 0,
              mrr_cents: proCount * 7900,
            },
            tenders: {
              total: Number(tendersRes?.total || 0),
              enriched: Number(tendersRes?.enriched || 0),
              remaining: Math.max(0, Number(tendersRes?.total || 0) - Number(tendersRes?.enriched || 0)),
              by_region: (regionsRes.results || []).map((r) => ({
                region: r.region,
                total: Number(r.total || 0),
                enriched: Number(r.enriched || 0),
              })),
            },
            commissions: {
              pending_hold_cents: pendingHoldCents,
              eligible_cents: eligibleCents,
              paid_cents: paidCents,
              payable_partners_count: payoutSummary.payable_partners.length,
              total_payable_cents: payoutSummary.total_payable_cents,
              rollover_partners_count: payoutSummary.rollover_partners.length,
            },
            last_24h: {
              new_tenders_24h: Number(activityTenders?.new_tenders_24h || 0),
              enriched_24h: Number(activityTenders?.enriched_24h || 0),
              social_runs_24h: Number(activityTenders?.social_runs_24h || 0),
              social_approved_24h: Number(activityTenders?.social_approved_24h || 0),
              new_leads_24h: Number(activityLeads?.new_leads_24h || 0),
              total_leads: Number(activityLeads?.total_leads || 0),
              uncontacted_leads: Number(activityLeads?.uncontacted_leads || 0),
              in_sequence_leads: Number(activityLeads?.in_sequence_leads || 0),
            },
            utm_usage: (() => {
              const signupByKey = new Map();
              const signupBySource = new Map();
              for (const s of utmSignupsRes?.results || []) {
                const src = String(s.utm_source || '');
                const camp = String(s.utm_campaign || '');
                const cnt = Number(s.signups || 0);
                signupByKey.set(`${src}::${camp}`, cnt);
                signupBySource.set(src, (signupBySource.get(src) || 0) + cnt);
              }
              const rows = (utmRes?.results || []).map((r) => {
                const src = String(r.utm_source || '');
                const med = String(r.utm_medium || '');
                const camp = String(r.utm_campaign || '');
                return {
                  utm_source: src,
                  utm_medium: med,
                  utm_campaign: camp,
                  clicks_7d: Number(r.clicks_7d || 0),
                  clicks_30d: Number(r.clicks_30d || 0),
                  signups: camp ? signupByKey.get(`${src}::${camp}`) || 0 : signupBySource.get(src) || 0,
                };
              });
              return {
                total_clicks_7d: rows.reduce((a, r) => a + r.clicks_7d, 0),
                total_clicks_30d: rows.reduce((a, r) => a + r.clicks_30d, 0),
                rows,
              };
            })(),
          });
        }

        if (request.method === 'GET' && path === '/api/admin/partners') {
          const nowIso = new Date().toISOString();
          const [partnerRes, signupRes, commRes, appRes] = await Promise.all([
            env.DB.prepare('SELECT * FROM partners ORDER BY created_at DESC').all(),
            env.DB.prepare(
              'SELECT referred_by, COUNT(*) AS signups FROM users WHERE referred_by IS NOT NULL GROUP BY referred_by'
            ).all(),
            env.DB.prepare('SELECT partner_code, status, commission_cents, eligible_at FROM partner_commissions').all(),
            env.DB.prepare(
              "SELECT id, name, email, company, topic, message, created_at FROM contact_messages WHERE topic LIKE 'Partner Application%' ORDER BY created_at DESC LIMIT 50"
            ).all(),
          ]);

          const signupMap = new Map((signupRes.results || []).map((r) => [r.referred_by, Number(r.signups || 0)]));
          const statsMap = new Map();
          for (const c of commRes.results || []) {
            const cur = statsMap.get(c.partner_code) || {
              pending_hold_cents: 0,
              eligible_cents: 0,
              paid_cents: 0,
              voided_cents: 0,
            };
            const amt = Number(c.commission_cents || 0);
            if (c.status === 'paid') cur.paid_cents += amt;
            else if (c.status === 'voided') cur.voided_cents += amt;
            else if (c.status === 'pending_hold') {
              if (String(c.eligible_at || '') <= nowIso) cur.eligible_cents += amt;
              else cur.pending_hold_cents += amt;
            }
            statsMap.set(c.partner_code, cur);
          }

          const approvedEmails = new Set((partnerRes.results || []).map((p) => String(p.email || '').toLowerCase()));
          const applications = (appRes.results || []).filter(
            (a) => !approvedEmails.has(String(a.email || '').toLowerCase())
          );

          return jsonResponse(request, 200, {
            ok: true,
            as_of: nowIso,
            partners: (partnerRes.results || []).map((p) => ({
              ...p,
              referred_signups: signupMap.get(p.code) || 0,
              ...(statsMap.get(p.code) || {
                pending_hold_cents: 0,
                eligible_cents: 0,
                paid_cents: 0,
                voided_cents: 0,
              }),
              referral_url: `${appOrigin}/?ref=${p.code}`,
              readiness_url: `${appOrigin}/tools/readiness-check/?ref=${p.code}`,
            })),
            applications,
          });
        }

        if (request.method === 'POST' && path === '/api/admin/partners') {
          const body = await readJsonBody(request);
          const code = String(body?.code || '').trim().toLowerCase();
          const name = String(body?.name || '').trim().slice(0, 120);
          const email = String(body?.email || '').trim().toLowerCase().slice(0, 160);
          const payoutMethod = String(body?.payout_method || 'wise').trim().toLowerCase();
          const payoutDetails = String(body?.payout_details || '').trim().slice(0, 240);
          const commissionPct = Math.max(1, Math.min(80, Math.round(Number(body?.commission_pct ?? 10))));
          const status = String(body?.status || 'active').trim().toLowerCase();
          const notes = String(body?.notes || '').trim().slice(0, 500);

          if (!/^[a-z0-9_-]{2,48}$/.test(code)) {
            return jsonResponse(request, 400, { error: 'Referral code must be 2-48 lowercase letters, numbers, hyphens, or underscores.' });
          }
          if (!name || !email.includes('@')) {
            return jsonResponse(request, 400, { error: 'Valid partner name and email are required.' });
          }
          if (!['wise', 'paypal'].includes(payoutMethod)) {
            return jsonResponse(request, 400, { error: 'Payout method must be wise or paypal.' });
          }
          if (!['active', 'paused'].includes(status)) {
            return jsonResponse(request, 400, { error: 'Status must be active or paused.' });
          }

          const domain = String(body?.domain || '').trim().toLowerCase() || extractBusinessDomain(email);
          const nowIso = new Date().toISOString();
          await env.DB.prepare(
            `INSERT INTO partners (code, name, email, domain, payout_method, payout_details, commission_pct, status, notes, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
             ON CONFLICT(code) DO UPDATE SET
               name = excluded.name,
               email = excluded.email,
               domain = excluded.domain,
               payout_method = excluded.payout_method,
               payout_details = excluded.payout_details,
               commission_pct = excluded.commission_pct,
               status = excluded.status,
               notes = excluded.notes,
               updated_at = excluded.updated_at`
          )
            .bind(code, name, email, domain, payoutMethod, payoutDetails, commissionPct, status, notes, nowIso, nowIso)
            .run();

          return jsonResponse(request, 200, {
            ok: true,
            partner: {
              code,
              name,
              email,
              domain,
              payout_method: payoutMethod,
              payout_details: payoutDetails,
              commission_pct: commissionPct,
              status,
              referral_url: `${appOrigin}/?ref=${code}`,
            },
          });
        }

        if (request.method === 'GET' && path === '/api/admin/payouts') {
          const nowIso = new Date().toISOString();
          const [partnersRes, pendingRes] = await Promise.all([
            env.DB.prepare('SELECT * FROM partners').all(),
            env.DB.prepare(
              "SELECT * FROM partner_commissions WHERE status = 'pending_hold' AND eligible_at <= ? ORDER BY paid_at ASC"
            )
              .bind(nowIso)
              .all(),
          ]);
          const partnerMap = new Map((partnersRes.results || []).map((p) => [p.code, p]));
          return jsonResponse(request, 200, {
            ok: true,
            ...summarizeMonthlyPayouts(pendingRes.results || [], partnerMap, nowIso, 5000),
          });
        }

        if (request.method === 'POST' && path === '/api/admin/payouts/mark-paid') {
          const body = await readJsonBody(request);
          const partnerCode = String(body?.partner_code || '').trim().toLowerCase();
          const payoutBatchId = String(body?.payout_batch_id || `batch-${new Date().toISOString().slice(0, 7)}`).trim().slice(0, 80);
          const payoutReference = String(body?.payout_reference || '').trim().slice(0, 160);
          const commissionIds = Array.isArray(body?.commission_ids)
            ? body.commission_ids.map((x) => String(x || '').trim()).filter(Boolean)
            : [];

          if (!payoutReference) {
            return jsonResponse(request, 400, { error: 'Wise or PayPal transaction reference is required.' });
          }
          if (!partnerCode && commissionIds.length === 0) {
            return jsonResponse(request, 400, { error: 'Partner code or commission IDs required.' });
          }

          const nowIso = new Date().toISOString();
          let updated = 0;
          if (commissionIds.length > 0) {
            for (const cid of commissionIds) {
              const res = await env.DB.prepare(
                `UPDATE partner_commissions
                 SET status = 'paid', payout_batch_id = ?, payout_reference = ?, payout_sent_at = ?, updated_at = ?
                 WHERE id = ? AND status = 'pending_hold'`
              )
                .bind(payoutBatchId, payoutReference, nowIso, nowIso, cid)
                .run();
              updated += res?.meta?.changes ?? 0;
            }
          } else {
            const res = await env.DB.prepare(
              `UPDATE partner_commissions
               SET status = 'paid', payout_batch_id = ?, payout_reference = ?, payout_sent_at = ?, updated_at = ?
               WHERE partner_code = ? AND status = 'pending_hold' AND eligible_at <= ?`
            )
              .bind(payoutBatchId, payoutReference, nowIso, nowIso, partnerCode, nowIso)
              .run();
            updated = res?.meta?.changes ?? 0;
          }

          return jsonResponse(request, 200, {
            ok: true,
            payout_batch_id: payoutBatchId,
            payout_reference: payoutReference,
            marked_paid_count: updated,
            marked_at: nowIso,
          });
        }

        if (request.method === 'GET' && path === '/api/admin/leads') {
          const [leadsRes, suppCountRow] = await Promise.all([
            env.DB.prepare('SELECT * FROM partner_leads ORDER BY created_at DESC LIMIT 2000').all(),
            env.DB.prepare('SELECT COUNT(*) AS cnt FROM outreach_suppressions').first().catch(() => ({ cnt: 0 })),
          ]);
          const all = leadsRes.results || [];
          const cutoffIso = new Date(Date.now() - 14 * 24 * 60 * 60 * 1000).toISOString();
          const stats = {
            total: all.length,
            new: 0,
            email_1_sent: 0,
            email_2_sent: 0,
            replied: 0,
            converted: 0,
            stale_prunable: 0,
            suppressed: Number(suppCountRow?.cnt || 0),
          };
          for (const l of all) {
            const st = l.status || 'new';
            if (stats[st] !== undefined) stats[st] += 1;
            if (st === 'email_2_sent' && Number(l.emails_sent || 0) >= 2 && l.last_emailed_at && String(l.last_emailed_at) <= cutoffIso) {
              stats.stale_prunable += 1;
            }
          }
          return jsonResponse(request, 200, { ok: true, stats, leads: all });
        }

        if (request.method === 'DELETE' && path === '/api/admin/leads') {
          const body = await readJsonBody(request);
          const email = String(body?.email || '').trim();
          const reason = String(body?.reason || 'unsubscribed').trim().toLowerCase();
          const res = await suppressAndDeleteLead(env, email, reason);
          if (!res.ok) return jsonResponse(request, 400, { error: 'Valid lead email required.' });
          return jsonResponse(request, 200, res);
        }

        if (request.method === 'PATCH' && path === '/api/admin/leads') {
          const body = await readJsonBody(request);
          const id = String(body?.id || '').trim();
          const status = String(body?.status || '').trim().toLowerCase();
          if (!id || !['new', 'email_1_sent', 'email_2_sent', 'replied', 'converted'].includes(status)) {
            return jsonResponse(request, 400, { error: 'Valid lead id and status required.' });
          }
          const nowIso = new Date().toISOString();
          const emailsSent =
            status === 'email_1_sent' ? 1 : status === 'email_2_sent' ? 2 : body?.emails_sent != null ? Number(body.emails_sent) : null;
          const lastEmailedAt = status === 'email_1_sent' || status === 'email_2_sent' ? nowIso : null;
          const repliedAt = status === 'replied' || status === 'converted' ? nowIso : null;

          if (emailsSent !== null && lastEmailedAt) {
            await env.DB.prepare(
              'UPDATE partner_leads SET status = ?, emails_sent = ?, last_emailed_at = ?, updated_at = ? WHERE id = ?'
            )
              .bind(status, emailsSent, lastEmailedAt, nowIso, id)
              .run();
          } else if (repliedAt) {
            await env.DB.prepare(
              'UPDATE partner_leads SET status = ?, replied_at = COALESCE(replied_at, ?), updated_at = ? WHERE id = ?'
            )
              .bind(status, repliedAt, nowIso, id)
              .run();
          } else {
            await env.DB.prepare('UPDATE partner_leads SET status = ?, updated_at = ? WHERE id = ?')
              .bind(status, nowIso, id)
              .run();
          }
          return jsonResponse(request, 200, { ok: true, id, status, updated_at: nowIso });
        }

        if (request.method === 'POST' && path === '/api/admin/leads/prune') {
          const body = await readJsonBody(request);
          const holdDays = Math.max(1, Math.min(90, Number(body?.hold_days ?? 14)));
          const cutoffIso = new Date(Date.now() - holdDays * 24 * 60 * 60 * 1000).toISOString();
          const res = await env.DB.prepare(
            `DELETE FROM partner_leads
             WHERE status = 'email_2_sent'
               AND emails_sent >= 2
               AND last_emailed_at IS NOT NULL
               AND last_emailed_at <= ?`
          )
            .bind(cutoffIso)
            .run();
          return jsonResponse(request, 200, {
            ok: true,
            hold_days: holdDays,
            cutoff_iso: cutoffIso,
            pruned_count: res?.meta?.changes ?? 0,
          });
        }

        if (request.method === 'GET' && path === '/api/admin/audit') {
          const nowIso = new Date().toISOString();
          const [commRes, usersRes, alertsRes] = await Promise.all([
            env.DB.prepare('SELECT * FROM partner_commissions ORDER BY created_at DESC LIMIT 200').all(),
            env.DB.prepare(
              'SELECT id, email, company_name, plan_status, referred_by, created_at FROM users ORDER BY created_at DESC LIMIT 100'
            ).all(),
            env.DB.prepare('SELECT * FROM security_alerts ORDER BY created_at DESC LIMIT 50').all().catch(() => ({ results: [] })),
          ]);
          return jsonResponse(request, 200, {
            ok: true,
            as_of: nowIso,
            commissions: commRes.results || [],
            subscribers: usersRes.results || [],
            security_alerts: alertsRes.results || [],
          });
        }

        return jsonResponse(request, 404, { error: 'Not found' });
      }

      return jsonResponse(request, 404, { error: 'Not found' });
    } catch (err) {
      console.error('Worker error:', err);
      return jsonResponse(request, 500, { error: 'Something went wrong. Please try again.' });
    }
  },

  async scheduled(event, env, ctx) {
    const cron = String(event?.cron || '').trim();
    const token = String(env.GITHUB_DISPATCH_TOKEN || '').trim();
    const repo = String(env.GITHUB_REPO || 'sluxia/labs').trim();
    if (!token) {
      console.error('[cron] GITHUB_DISPATCH_TOKEN is not configured');
      return;
    }

    const dispatch = async (workflowFile, inputs = {}) => {
      const url = `https://api.github.com/repos/${repo}/actions/workflows/${workflowFile}/dispatches`;
      const res = await fetch(url, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: 'application/vnd.github+json',
          'Content-Type': 'application/json',
          'User-Agent': 'OpenITTenders-CronDispatcher/1.0',
          'X-GitHub-Api-Version': '2022-11-28',
        },
        body: JSON.stringify({ ref: 'main', inputs }),
      });
      if (!res.ok) {
        const body = await res.text();
        console.error(`[cron] dispatch ${workflowFile} failed HTTP ${res.status}: ${body.slice(0, 300)}`);
      } else {
        console.log(`[cron] dispatched ${workflowFile} (${cron}) HTTP ${res.status}`);
      }
    };

    const run = async () => {
      const dt = new Date(event?.scheduledTime || Date.now());
      const hour = dt.getUTCHours();
      const minute = dt.getUTCMinutes();

      // 1. Daily sync at 06:00 UTC
      if (hour === 6 && minute === 0) {
        await dispatch('tender-sniper-daily.yml');
      }

      // 2. Enrichment backfill every 30 min (:00 / :30) while un-enriched tenders exist in D1
      if (minute === 0 || minute === 30) {
        const row = await env.DB.prepare(
          "SELECT COUNT(*) AS remaining FROM live_tenders WHERE analysis_json IS NULL OR analysis_json = ''"
        ).first();
        const remaining = Number(row?.remaining || 0);
        if (remaining > 0) {
          await dispatch('tender-sniper-enrich-backfill.yml', { batch_size: '25' });
        } else {
          console.log('[cron] enrichment backfill complete (0 remaining); skipping dispatch');
        }
      }

      // 3. Single-tender social reel every 2 hours (even hours at :15 UTC)
      if (hour % 2 === 0 && minute === 15) {
        await dispatch('social-media-agent.yml');
      }

      // 4. Top 3 / Top 5 roundup reel every 4 hours (0,4,8,12,16,20 at :45 UTC)
      if (hour % 4 === 0 && minute === 45) {
        const count = (Math.floor(hour / 4) % 2 === 0) ? '3' : '5';
        await dispatch('social-roundup-agent.yml', { theme: 'auto', count });
      }

      // 5. Weekly Monday LinkedIn Newsletter draft at 07:45 UTC (0 extra cron slots)
      if (dt.getUTCDay() === 1 && hour === 7 && minute === 45) {
        await dispatch('social-weekly-newsletter.yml', { count: '10' });
      }

      // 6. Daily 05:30 UTC native D1 stale-lead auto-pruner (2 emails sent, 14d+ no reply, 0 GH runner minutes)
      if (hour === 5 && minute === 30) {
        try {
          const cutoffIso = new Date(Date.now() - 14 * 24 * 60 * 60 * 1000).toISOString();
          const res = await env.DB.prepare(
            `DELETE FROM partner_leads
             WHERE status = 'email_2_sent'
               AND emails_sent >= 2
               AND last_emailed_at IS NOT NULL
               AND last_emailed_at <= ?`
          )
            .bind(cutoffIso)
            .run();
          console.log(`[cron] pruned ${res?.meta?.changes ?? 0} stale partner leads (cutoff=${cutoffIso})`);
          const bucketCutoff = new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString().slice(0, 16);
          await env.DB.prepare('DELETE FROM mcp_rate_buckets WHERE minute_bucket < ?').bind(bucketCutoff).run().catch(() => null);
        } catch (pruneErr) {
          console.error('[cron] stale partner lead prune warning:', pruneErr);
        }
      }

      // 7. Twice-weekly Partner Lead Finder (Tue & Fri at 09:15 UTC, 0 extra cron slots)
      if ((dt.getUTCDay() === 2 || dt.getUTCDay() === 5) && hour === 9 && minute === 15) {
        await dispatch('partner-lead-finder.yml', { market: 'all', batch_links: '25', prune_only: 'false' });
      }

      // 8. Timezone-aware Partner Outreach via Cloudflare Cron (Mon-Fri local morning windows; 0 GitHub schedule drift)
      const utcDay = dt.getUTCDay(); // 0=Sun .. 6=Sat
      if (utcDay >= 1 && utcDay <= 5 && hour === 9 && minute === 0) {
        // 09:00 UTC -> 09:00 AM GMT/IST (UK & Ireland)
        await dispatch('partner-outreach.yml', { dry_run: 'false', max_sends: '2', market: 'UK' });
        await dispatch('partner-outreach.yml', { dry_run: 'false', max_sends: '1', market: 'Ireland' });
      }
      if (utcDay >= 1 && utcDay <= 5 && hour === 14 && minute === 0) {
        // 14:00 UTC -> 09:00 AM EST (Canada)
        await dispatch('partner-outreach.yml', { dry_run: 'false', max_sends: '2', market: 'Canada' });
      }
      if (utcDay >= 1 && utcDay <= 4 && hour === 23 && minute === 30) {
        // 23:30 UTC Mon-Thu -> 09:30-10:30 AM AEST/AEDT Tue-Fri (Australia)
        await dispatch('partner-outreach.yml', { dry_run: 'false', max_sends: '2', market: 'Australia' });
      }
    };

    if (ctx && typeof ctx.waitUntil === 'function') {
      ctx.waitUntil(run());
    } else {
      await run();
    }
  },
};

const VALID_SOCIAL_STATUSES = new Set(['pending_review', 'approved', 'published', 'rejected']);

export function isValidSocialStatus(status) {
  return status === null || VALID_SOCIAL_STATUSES.has(status);
}

export function pickRandomSocialCandidate(rows, rng = Math.random) {
  if (!Array.isArray(rows) || rows.length === 0) return null;
  const idx = Math.floor(rng() * rows.length);
  return rows[Math.min(Math.max(idx, 0), rows.length - 1)];
}

