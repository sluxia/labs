/**
 * Open IT Tenders — Thin Auth, Match Preferences & Daily Digest Worker API
 * Deployed at https://api.openittenders.com
 */

const ALLOWED_ORIGINS = new Set([
  'https://openittenders.com',
  'https://www.openittenders.com',
  'http://127.0.0.1:4323',
  'http://localhost:4323',
]);

const SESSION_COOKIE = 'oit_session';
const SESSION_TTL_SECONDS = 60 * 60 * 24 * 30; // 30 days
const MAGIC_LINK_TTL_MS = 1000 * 60 * 30; // 30 minutes
const PBKDF2_ITERATIONS = 100000;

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
    'cloud-infra': 'cloud-infra',
    'software dev': 'software-dev',
    'software-dev': 'software-dev',
    'data & analytics': 'data-analytics',
    'data-analytics': 'data-analytics',
    'crm & erp': 'crm-erp',
    'crm-erp': 'crm-erp',
    cybersecurity: 'cybersecurity',
    'ai & automation': 'ai-ml',
    'ai & ml': 'ai-ml',
    'ai-ml': 'ai-ml',
    'it consulting': 'it-consulting',
    'it-consulting': 'it-consulting',
  };
  return map[s] || s;
}

export function matchTendersForPrefs(tenders, prefs, sentUidsSet = new Set()) {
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

  const nowMs = Date.now();
  const matched = [];

  for (const t of tenders) {
    if (!t || !t.uid || sentUidsSet.has(t.uid)) continue;

    // 1. Market filter
    if (markets.size > 0) {
      const reg = normalizeMarketCode(t.region);
      const cc = normalizeMarketCode(t.country_code);
      if (!markets.has(reg) && !markets.has(cc)) continue;
    }

    // 2. Category filter
    if (cats.size > 0) {
      const tCats = (t.taxonomy?.categories || []).map(normalizeCategorySlug);
      if (!tCats.some((c) => cats.has(c))) continue;
    }

    // 3. Budget floor (keep undisclosed only if minVal == 0)
    if (minVal > 0) {
      const amtEur = t.budget?.amount_eur ?? t.budget?.amount ?? null;
      if (amtEur == null || Number(amtEur) < minVal) continue;
    }

    // 4. Minimum lead time
    if (minLead > 0 && t.deadline_at) {
      const dlMs = Date.parse(t.deadline_at);
      if (Number.isFinite(dlMs)) {
        const daysLeft = (dlMs - nowMs) / (1000 * 60 * 60 * 24);
        if (daysLeft < minLead) continue;
      }
    }

    const haystack = `${t.title || ''} ${t.summary || ''} ${t.buyer?.name || ''}`.toLowerCase();

    // 5. Exclude keywords
    if (exclWords.length > 0 && exclWords.some((w) => haystack.includes(w))) {
      continue;
    }

    // 6. Must-have keywords (at least one match if specified)
    if (mustWords.length > 0 && !mustWords.some((w) => haystack.includes(w))) {
      continue;
    }

    matched.push(t);
  }

  return matched.sort((a, b) => (b.fit_score || 0) - (a.fit_score || 0));
}

export function renderDigestHtml(user, matchedTenders, appOrigin) {
  const unsubUrl = `https://api.openittenders.com/api/unsubscribe?token=${encodeURIComponent(user.unsubscribe_token)}`;
  const rows = matchedTenders
    .slice(0, 12)
    .map((t) => {
      const b = t.budget || {};
      const budgetText =
        b.amount != null
          ? `${escapeHtml(b.currency || '')} ${Number(b.amount).toLocaleString('en-US', { maximumFractionDigits: 0 })}`
          : 'Undisclosed';
      const deadline = t.deadline_at ? escapeHtml(String(t.deadline_at).slice(0, 10)) : 'See notice';
      const href = `${appOrigin}/tender/${encodeURIComponent(t.slug)}/`;
      const buyer = escapeHtml(t.buyer?.name || 'Public Authority');
      const title = escapeHtml(t.title || 'Untitled IT Tender');
      const market = escapeHtml(`${t.region || ''} · ${t.country_name || ''}`.replace(/^ · | · $/g, ''));
      return `
        <tr>
          <td style="padding:16px 0;border-bottom:1px solid #e5e7eb;">
            <div style="font-size:12px;font-weight:700;color:#0B4F6C;text-transform:uppercase;letter-spacing:0.05em;margin-bottom:4px;">
              ${market} · ${budgetText} · Due ${deadline}
            </div>
            <a href="${href}" style="font-family:Georgia,serif;font-size:18px;font-weight:600;color:#111827;text-decoration:none;display:block;margin-bottom:4px;">
              ${title}
            </a>
            <div style="font-size:13px;color:#4B5563;margin-bottom:8px;">${buyer}</div>
            <a href="${href}" style="font-size:13px;font-weight:600;color:#0B4F6C;text-decoration:none;">View tender brief &rarr;</a>
          </td>
        </tr>`;
    })
    .join('');

  const greeting = user.company_name ? `Hi ${escapeHtml(user.company_name)} team,` : 'Hi there,';
  return `
<div style="background:#F6F5F1;padding:32px 16px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#111827;">
  <div style="max-width:600px;margin:0 auto;background:#FFFFFF;border:1px solid #d6d3c9;border-radius:8px;overflow:hidden;">
    <div style="background:#0B0F17;padding:22px 28px;border-bottom:4px solid #F59E0B;">
      <div style="font-family:Georgia,serif;font-size:16px;font-weight:600;letter-spacing:0.06em;color:#F3F4F6;">OPEN IT TENDERS</div>
      <div style="font-size:13px;color:#9CA3AF;margin-top:4px;">Daily matched software, cloud, and AI tender briefing</div>
    </div>
    <div style="padding:24px 28px;">
      <p style="margin:0 0 12px;font-size:15px;line-height:1.6;">${greeting}</p>
      <p style="margin:0 0 18px;font-size:15px;line-height:1.6;color:#4B5563;">
        We matched <strong>${matchedTenders.length}</strong> new IT ${matchedTenders.length === 1 ? 'opportunity' : 'opportunities'} against your saved criteria today. Reply directly to this email anytime to refine your markets, deal floor, or keywords.
      </p>
      <table width="100%" cellpadding="0" cellspacing="0" role="presentation">${rows}</table>
      <div style="margin-top:24px;">
        <a href="${appOrigin}/" style="display:inline-block;background:#B45309;color:#FFFFFF;font-size:14px;font-weight:600;padding:11px 20px;border-radius:6px;text-decoration:none;">
          Browse all open IT tenders
        </a>
      </div>
      <p style="margin:24px 0 0;font-size:14px;color:#4B5563;">
        Best,<br/>
        <strong style="color:#111827;">Maria</strong><br/>
        Open IT Tenders · maria@openittenders.com
      </p>
      <p style="margin:20px 0 0;padding-top:14px;border-top:1px solid #e5e7eb;font-size:12px;color:#6B7280;">
        You are receiving this matched briefing because you requested access at openittenders.com.
        <a href="${unsubUrl}" style="color:#0B4F6C;">Unsubscribe in one click</a>.
      </p>
    </div>
  </div>
</div>`;
}

async function sendResendEmail(env, { to, subject, html, replyTo }) {
  if (!env.RESEND_API_KEY) {
    return { ok: false, error: 'Email delivery is not configured.' };
  }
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
  if (!resp.ok) {
    return { ok: false, error: data.message || `Resend HTTP ${resp.status}` };
  }
  return { ok: true, id: data.id || null };
}

function corsHeaders(request) {
  const origin = request.headers.get('Origin') || '';
  const headers = {
    'Access-Control-Allow-Methods': 'GET, POST, PATCH, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, Authorization',
    'Access-Control-Allow-Credentials': 'true',
    Vary: 'Origin',
  };
  if (ALLOWED_ORIGINS.has(origin)) {
    headers['Access-Control-Allow-Origin'] = origin;
  }
  return headers;
}

function jsonResponse(request, status, payload, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
      ...corsHeaders(request),
      ...extraHeaders,
    },
  });
}

function buildSessionCookie(request, rawToken, maxAge = SESSION_TTL_SECONDS) {
  const host = new URL(request.url).hostname;
  const domainPart = host.endsWith('openittenders.com') ? '; Domain=.openittenders.com' : '';
  return `${SESSION_COOKIE}=${rawToken}; Path=/${domainPart}; HttpOnly; Secure; SameSite=Lax; Max-Age=${maxAge}`;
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
    `SELECT u.id, u.email, u.company_name, u.plan_status, u.trial_ends_at, u.unsubscribe_token, s.expires_at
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

async function loadUserPreferences(env, userId) {
  const row = await env.DB.prepare('SELECT * FROM preferences WHERE user_id = ?').bind(userId).first();
  if (!row) {
    return {
      target_markets: ['UK', 'IE', 'AU', 'CA', 'EU'],
      categories: [],
      min_value_eur: 0,
      min_lead_days: 0,
      must_have_keywords: '',
      exclude_keywords: '',
      digest_frequency: 'daily',
    };
  }
  return {
    target_markets: JSON.parse(row.target_markets_json || '[]'),
    categories: JSON.parse(row.categories_json || '[]'),
    min_value_eur: row.min_value_eur || 0,
    min_lead_days: row.min_lead_days || 0,
    must_have_keywords: row.must_have_keywords || '',
    exclude_keywords: row.exclude_keywords || '',
    digest_frequency: row.digest_frequency || 'daily',
  };
}

async function issueMagicLink(env, userId, purpose = 'login') {
  const rawToken = randomToken(32);
  const tokenHash = await sha256Hex(rawToken);
  const now = new Date();
  const expires = new Date(now.getTime() + MAGIC_LINK_TTL_MS);
  await env.DB.prepare(
    'INSERT INTO magic_links (token_hash, user_id, purpose, expires_at, created_at) VALUES (?, ?, ?, ?, ?)'
  )
    .bind(tokenHash, userId, purpose, expires.toISOString(), now.toISOString())
    .run();
  return `https://api.openittenders.com/api/auth/verify?token=${encodeURIComponent(rawToken)}`;
}

async function readJsonBody(request) {
  const text = await request.text();
  if (!text || text.length > 500000) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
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
      // 1. Health check
      if (request.method === 'GET' && path === '/api/health') {
        return jsonResponse(request, 200, { ok: true, service: 'open-it-tenders-api' });
      }

      // 2. 3-Step Trial Signup (creates/updates user + preferences + sends Maria welcome/sign-in link)
      if (request.method === 'POST' && path === '/api/trial-signup') {
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });
        if (String(body.website || '').trim()) {
          return jsonResponse(request, 200, { ok: true });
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
          ? body.categories.map(normalizeCategorySlug).filter(Boolean).slice(0, 10)
          : [];
        const minValueEur = parseMinValueEur(body.min_value ?? body.min_value_eur);
        const minLeadDays = parseMinLeadDays(body.min_lead_time ?? body.min_lead_days);
        const mustHaveKeywords = String(body.keywords || body.must_have_keywords || '').trim().slice(0, 300);
        const excludeKeywords = String(body.exclude_keywords || '').trim().slice(0, 300);

        const now = new Date();
        const nowIso = now.toISOString();
        const trialEndsIso = new Date(now.getTime() + 1000 * 60 * 60 * 24 * 3).toISOString();

        let existing = await env.DB.prepare('SELECT id, plan_status FROM users WHERE email = ?')
          .bind(email)
          .first();

        let userId;
        if (existing) {
          userId = existing.id;
          await env.DB.prepare(
            'UPDATE users SET company_name = ?, updated_at = ? WHERE id = ?'
          )
            .bind(company, nowIso, userId)
            .run();
        } else {
          userId = crypto.randomUUID();
          const unsubToken = randomToken(24);
          await env.DB.prepare(
            `INSERT INTO users (id, email, company_name, auth_provider, plan_status, trial_ends_at, unsubscribe_token, created_at, updated_at)
             VALUES (?, ?, ?, 'email', 'trial', ?, ?, ?, ?)`
          )
            .bind(userId, email, company, trialEndsIso, unsubToken, nowIso, nowIso)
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
          .bind(
            userId,
            JSON.stringify(targetMarkets),
            JSON.stringify(categories),
            minValueEur,
            minLeadDays,
            mustHaveKeywords,
            excludeKeywords,
            nowIso
          )
          .run();

        const signInUrl = await issueMagicLink(env, userId, 'login');
        const sessionToken = await createSession(env, userId);

        const welcomeHtml = `
          <div style="background:#F6F5F1;padding:32px 16px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;color:#111827;">
            <div style="max-width:580px;margin:0 auto;background:#FFFFFF;border:1px solid #d6d3c9;border-radius:8px;overflow:hidden;">
              <div style="background:#0B0F17;padding:22px 28px;border-bottom:4px solid #F59E0B;">
                <div style="font-family:Georgia,serif;font-size:16px;font-weight:600;letter-spacing:0.06em;color:#F3F4F6;">OPEN IT TENDERS</div>
              </div>
              <div style="padding:24px 28px;">
                <p style="margin:0 0 14px;font-size:15px;line-height:1.6;">Hi ${escapeHtml(company)} team,</p>
                <p style="margin:0 0 16px;font-size:15px;line-height:1.6;color:#4B5563;">
                  Your 3-day free matched tender feed is active. Every morning you will receive newly published IT tenders matched to <strong>${escapeHtml(targetMarkets.join(', '))}</strong>.
                </p>
                <p style="margin:0 0 22px;font-size:15px;line-height:1.6;color:#4B5563;">
                  Use the link below anytime to sign in and sync your criteria directly on openittenders.com:
                </p>
                <a href="${signInUrl}" style="display:inline-block;background:#B45309;color:#FFFFFF;font-size:14px;font-weight:600;padding:11px 20px;border-radius:6px;text-decoration:none;">
                  Sign in to Open IT Tenders
                </a>
                <p style="margin:24px 0 0;font-size:14px;color:#4B5563;">
                  Best,<br/><strong style="color:#111827;">Maria</strong><br/>Open IT Tenders · maria@openittenders.com
                </p>
              </div>
            </div>
          </div>`;

        await sendResendEmail(env, {
          to: email,
          subject: 'Your 3-day Open IT Tenders matched feed is active',
          html: welcomeHtml,
        });

        return jsonResponse(
          request,
          200,
          { ok: true, plan_status: existing ? existing.plan_status : 'trial' },
          { 'Set-Cookie': buildSessionCookie(request, sessionToken) }
        );
      }

      // 3. Contact form submission (stores in D1 + emails support@openittenders.com)
      if (request.method === 'POST' && path === '/api/contact') {
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });
        if (String(body.website || '').trim()) {
          return jsonResponse(request, 200, { ok: true });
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
          subject: `[Open IT Tenders Contact] ${topic} — ${name}`,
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
          await env.DB.prepare(
            'INSERT OR IGNORE INTO preferences (user_id, updated_at) VALUES (?, ?)'
          )
            .bind(userId, nowIso)
            .run();
        }

        const sessionToken = await createSession(env, userId);
        return jsonResponse(
          request,
          200,
          { ok: true, email },
          { 'Set-Cookie': buildSessionCookie(request, sessionToken) }
        );
      }

      // 5. Email + Password Login
      if (request.method === 'POST' && path === '/api/auth/login') {
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });
        const email = String(body.email || '').trim().toLowerCase();
        const password = String(body.password || '');

        const user = await env.DB.prepare('SELECT id, email, password_hash FROM users WHERE email = ?').bind(email).first();
        if (!user || !(await verifyPassword(password, user.password_hash))) {
          return jsonResponse(request, 401, { error: 'Invalid email or password.' });
        }

        const sessionToken = await createSession(env, user.id);
        return jsonResponse(
          request,
          200,
          { ok: true, email: user.email },
          { 'Set-Cookie': buildSessionCookie(request, sessionToken) }
        );
      }

      // 6. Send Magic Sign-In Link
      if (request.method === 'POST' && path === '/api/auth/magic-link') {
        const body = await readJsonBody(request);
        const email = String(body?.email || '').trim().toLowerCase();
        if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
          return jsonResponse(request, 400, { error: 'Please enter a valid work email.' });
        }
        const user = await env.DB.prepare('SELECT id FROM users WHERE email = ?').bind(email).first();
        if (user) {
          const link = await issueMagicLink(env, user.id, 'login');
          await sendResendEmail(env, {
            to: email,
            subject: 'Your Open IT Tenders sign-in link',
            html: `<p>Click below to sign in to Open IT Tenders (link expires in 30 minutes):</p>
                   <p><a href="${link}" style="display:inline-block;background:#B45309;color:#FFFFFF;padding:10px 18px;border-radius:6px;text-decoration:none;font-weight:600;">Sign in to Open IT Tenders</a></p>`,
          });
        }
        // Always return ok to avoid email enumeration
        return jsonResponse(request, 200, { ok: true });
      }

      // 7. Verify Magic Sign-In Link
      if (request.method === 'GET' && path === '/api/auth/verify') {
        const rawToken = url.searchParams.get('token') || '';
        if (!rawToken) return Response.redirect(`${appOrigin}/?auth_error=missing`, 302);
        const tokenHash = await sha256Hex(rawToken);
        const link = await env.DB.prepare(
          'SELECT token_hash, user_id, expires_at, used_at FROM magic_links WHERE token_hash = ?'
        )
          .bind(tokenHash)
          .first();

        if (!link || link.used_at || Date.parse(link.expires_at) < Date.now()) {
          return Response.redirect(`${appOrigin}/?auth_error=expired`, 302);
        }

        await env.DB.prepare('UPDATE magic_links SET used_at = ? WHERE token_hash = ?')
          .bind(new Date().toISOString(), tokenHash)
          .run();

        const sessionToken = await createSession(env, link.user_id);
        return new Response(null, {
          status: 302,
          headers: {
            Location: `${appOrigin}/?signed_in=1`,
            'Set-Cookie': buildSessionCookie(request, sessionToken),
          },
        });
      }

      // 8. Logout
      if (request.method === 'POST' && path === '/api/auth/logout') {
        const rawToken = getCookie(request, SESSION_COOKIE);
        if (rawToken) {
          const tokenHash = await sha256Hex(rawToken);
          await env.DB.prepare('DELETE FROM sessions WHERE token_hash = ?').bind(tokenHash).run();
        }
        return jsonResponse(
          request,
          200,
          { ok: true },
          { 'Set-Cookie': buildSessionCookie(request, '', 0) }
        );
      }

      // 9. Get Current User & Preferences
      if (request.method === 'GET' && path === '/api/me') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 200, { authenticated: false });
        const preferences = await loadUserPreferences(env, user.id);
        return jsonResponse(request, 200, {
          authenticated: true,
          user: {
            id: user.id,
            email: user.email,
            company_name: user.company_name,
            plan_status: user.plan_status,
            trial_ends_at: user.trial_ends_at,
          },
          preferences,
        });
      }

      // 10. Update Preferences (Synced from browser criteria bar)
      if (request.method === 'PATCH' && path === '/api/preferences') {
        const user = await getAuthenticatedUser(request, env);
        if (!user) return jsonResponse(request, 401, { error: 'Please sign in to save preferences.' });
        const body = await readJsonBody(request);
        if (!body) return jsonResponse(request, 400, { error: 'Invalid request body.' });

        const current = await loadUserPreferences(env, user.id);
        const targetMarkets = Array.isArray(body.target_markets)
          ? body.target_markets.map(normalizeMarketCode).filter(Boolean).slice(0, 10)
          : current.target_markets;
        const categories = Array.isArray(body.categories)
          ? body.categories.map(normalizeCategorySlug).filter(Boolean).slice(0, 10)
          : current.categories;
        const minValueEur =
          body.min_value_eur !== undefined || body.min_value !== undefined
            ? parseMinValueEur(body.min_value_eur ?? body.min_value)
            : current.min_value_eur;
        const minLeadDays =
          body.min_lead_days !== undefined || body.min_lead_time !== undefined
            ? parseMinLeadDays(body.min_lead_days ?? body.min_lead_time)
            : current.min_lead_days;
        const mustHave =
          body.must_have_keywords !== undefined
            ? String(body.must_have_keywords).trim().slice(0, 300)
            : current.must_have_keywords;
        const exclude =
          body.exclude_keywords !== undefined
            ? String(body.exclude_keywords).trim().slice(0, 300)
            : current.exclude_keywords;
        const freq = ['daily', 'weekly', 'paused'].includes(body.digest_frequency)
          ? body.digest_frequency
          : current.digest_frequency;

        const nowIso = new Date().toISOString();
        await env.DB.prepare(
          `INSERT INTO preferences (user_id, target_markets_json, categories_json, min_value_eur, min_lead_days, must_have_keywords, exclude_keywords, digest_frequency, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             target_markets_json = excluded.target_markets_json,
             categories_json = excluded.categories_json,
             min_value_eur = excluded.min_value_eur,
             min_lead_days = excluded.min_lead_days,
             must_have_keywords = excluded.must_have_keywords,
             exclude_keywords = excluded.exclude_keywords,
             digest_frequency = excluded.digest_frequency,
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
            nowIso
          )
          .run();

        return jsonResponse(request, 200, {
          ok: true,
          preferences: {
            target_markets: targetMarkets,
            categories,
            min_value_eur: minValueEur,
            min_lead_days: minLeadDays,
            must_have_keywords: mustHave,
            exclude_keywords: exclude,
            digest_frequency: freq,
          },
        });
      }

      // 11. 1-Click Unsubscribe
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
               <p style="color:#4B5563;line-height:1.6;">You will no longer receive daily tender briefings from Open IT Tenders. You can re-enable alerts anytime at <a href="${appOrigin}/" style="color:#0B4F6C;">openittenders.com</a>.</p>
             </div>
           </body></html>`,
          { status: 200, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
        );
      }

      // 12. Internal Daily Digest Dispatcher (called post-ingestion by scheduled job)
      if (request.method === 'POST' && path === '/api/internal/send-digests') {
        const authHeader = request.headers.get('Authorization') || '';
        const provided = authHeader.startsWith('Bearer ') ? authHeader.slice(7).trim() : '';
        if (!env.INTERNAL_DIGEST_SECRET || !constantTimeEqual(provided, env.INTERNAL_DIGEST_SECRET)) {
          return jsonResponse(request, 401, { error: 'Unauthorized' });
        }

        const body = await readJsonBody(request);
        const tenders = Array.isArray(body?.tenders) ? body.tenders : [];
        const dryRun = Boolean(body?.dry_run);
        const nowIso = new Date().toISOString();

        const { results: subscribers } = await env.DB.prepare(
          `SELECT u.id, u.email, u.company_name, u.plan_status, u.trial_ends_at, u.unsubscribe_token,
                  p.target_markets_json, p.categories_json, p.min_value_eur, p.min_lead_days,
                  p.must_have_keywords, p.exclude_keywords, p.digest_frequency
           FROM users u
           JOIN preferences p ON p.user_id = u.id
           WHERE u.plan_status IN ('trial', 'pro')
             AND p.digest_frequency = 'daily'`
        ).all();

        let sentCount = 0;
        let skippedCount = 0;

        for (const sub of subscribers || []) {
          if (sub.plan_status === 'trial' && sub.trial_ends_at && Date.parse(sub.trial_ends_at) < Date.now()) {
            skippedCount++;
            continue;
          }

          const { results: prevLogs } = await env.DB.prepare(
            'SELECT tender_uids_json FROM delivery_log WHERE user_id = ? ORDER BY sent_at DESC LIMIT 30'
          )
            .bind(sub.id)
            .all();

          const sentSet = new Set();
          for (const row of prevLogs || []) {
            try {
              for (const uid of JSON.parse(row.tender_uids_json || '[]')) sentSet.add(uid);
            } catch {}
          }

          const prefs = {
            target_markets: JSON.parse(sub.target_markets_json || '[]'),
            categories: JSON.parse(sub.categories_json || '[]'),
            min_value_eur: sub.min_value_eur || 0,
            min_lead_days: sub.min_lead_days || 0,
            must_have_keywords: sub.must_have_keywords || '',
            exclude_keywords: sub.exclude_keywords || '',
          };

          const matched = matchTendersForPrefs(tenders, prefs, sentSet);
          if (matched.length === 0) {
            skippedCount++;
            continue;
          }

          if (!dryRun) {
            const html = renderDigestHtml(sub, matched, appOrigin);
            const subject = `Today's Open IT Tenders briefing (${matched.length} matched ${matched.length === 1 ? 'opportunity' : 'opportunities'})`;
            const res = await sendResendEmail(env, { to: sub.email, subject, html });
            await env.DB.prepare(
              'INSERT INTO delivery_log (id, user_id, sent_at, tender_uids_json, resend_message_id, status) VALUES (?, ?, ?, ?, ?, ?)'
            )
              .bind(
                crypto.randomUUID(),
                sub.id,
                nowIso,
                JSON.stringify(matched.slice(0, 12).map((t) => t.uid)),
                res.id || null,
                res.ok ? 'sent' : 'failed'
              )
              .run();
          }
          sentCount++;
        }

        return jsonResponse(request, 200, {
          ok: true,
          dry_run: dryRun,
          subscribers_checked: (subscribers || []).length,
          digests_sent: sentCount,
          skipped: skippedCount,
        });
      }

      return jsonResponse(request, 404, { error: 'Not found' });
    } catch (err) {
      console.error('Worker error:', err);
      return jsonResponse(request, 500, { error: 'Something went wrong. Please try again.' });
    }
  },
};
