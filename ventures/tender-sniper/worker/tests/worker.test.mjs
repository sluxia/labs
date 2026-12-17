import assert from 'node:assert/strict';
import test from 'node:test';
import {
  MAX_ACTIVE_API_KEYS,
  buildMcpClientConfigs,
  buildOutboundWebhookPayload,
  buildProConnectorInfo,
  classifyContractVehicle,
  classifyUtmTargetGroup,
  computeBriefCanaryRef,
  computeCommissionCents,
  constantTimeEqual,
  deduplicateTenderRecords,
  escapeHtml,
  evaluateTenderReadiness,
  extractBusinessDomain,
  extractCrossPortalSlugCore,
  extractEmailAddress,
  generateTotpCode,
  generateTotpSecret,
  hashPassword,
  hmacSha256Hex,
  isAdminEmail,
  isBotPreviewUserAgent,
  isLifecycleUtmSource,
  isNonEnglishNotice,
  isOptOutReplyText,
  isSafeWebhookUrl,
  isSelfReferral,
  isValidSocialStatus,
  matchTendersForPrefs,
  matchesReadinessFilter,
  pickRandomSocialCandidate,
  renderDigestHtml,
  sanitizeApiKeyLabel,
  sanitizeMcpFullBrief,
  sanitizeMcpTenderSummary,
  sanitizeUtmToken,
  shouldTriggerVelocityRevoke,
  signOutreachUnsubToken,
  summarizeMonthlyPayouts,
  verifyOutreachUnsubToken,
  verifyPassword,
  verifySvixSignature,
  verifyTotpCode,
} from '../src/index.js';

test('PBKDF2 password hashing and verification', async () => {
  const hash = await hashPassword('CorrectHorseBattery99');
  assert.ok(hash.startsWith('pbkdf2_sha256$100000$'));
  assert.equal(await verifyPassword('CorrectHorseBattery99', hash), true);
  assert.equal(await verifyPassword('WrongPassword', hash), false);
});

test('constantTimeEqual, escapeHtml, hmacSha256Hex, and SSRF webhook guard', async () => {
  assert.equal(constantTimeEqual('abc123', 'abc123'), true);
  assert.equal(constantTimeEqual('abc123', 'abc124'), false);
  assert.equal(escapeHtml('<script>"alert&\'x\'</script>'), '&lt;script&gt;&quot;alert&amp;&#39;x&#39;&lt;/script&gt;');
  const sig = await hmacSha256Hex('secret', 'payload');
  assert.equal(sig.length, 64);
  assert.equal(isSafeWebhookUrl('https://hooks.slack.com/services/T123/B123/xyz'), true);
  assert.equal(isSafeWebhookUrl('http://hooks.slack.com/test'), false);
  assert.equal(isSafeWebhookUrl('https://localhost/hook'), false);
  assert.equal(isSafeWebhookUrl('https://127.0.0.1/hook'), false);
});

test('matchTendersForPrefs enforces timestamp watermark sinceIso', () => {
  const futureDate = new Date(Date.now() + 1000 * 60 * 60 * 24 * 25).toISOString();
  const tenders = [
    {
      uid: 'old-1',
      slug: 'uk-old',
      title: 'Cloud Migration Old',
      summary: 'Already sent yesterday',
      region: 'UK',
      country_code: 'GB',
      first_seen_at: '2026-12-12T06:00:00Z',
      budget: { amount: 250000, currency: 'GBP', amount_eur: 295000 },
      deadline_at: futureDate,
      taxonomy: { categories: ['cloud-infra'] },
      fit_score: 90,
    },
    {
      uid: 'new-1',
      slug: 'uk-new',
      title: 'Cloud & AI Platform Fresh',
      summary: 'Published after watermark',
      region: 'UK',
      country_code: 'GB',
      first_seen_at: '2026-12-13T07:00:00Z',
      budget: { amount: 250000, currency: 'GBP', amount_eur: 295000 },
      deadline_at: futureDate,
      taxonomy: { categories: ['cloud-infra', 'ai-ml'] },
      fit_score: 92,
    },
  ];
  const prefs = { target_markets: ['UK'], categories: ['cloud-infra'], min_value_eur: 100000, min_lead_days: 14 };
  const matched = matchTendersForPrefs(tenders, prefs, '2026-12-13T06:00:00Z');
  assert.deepEqual(matched.map((t) => t.uid), ['new-1']);
});

test('evaluateTenderReadiness detects GO vs NO_GO_BLOCKER against business profile and credentials', () => {
  const futureDate = new Date(Date.now() + 1000 * 60 * 60 * 24 * 25).toISOString();
  const tender = {
    uid: 't-1',
    title: 'Cloud Security Operations Platform (ISO 27001 & Cyber Essentials)',
    summary: 'Direct RFP requiring ISO 27001 and Cyber Essentials.',
    region: 'UK',
    country_code: 'GB',
    budget: { amount: 300000, currency: 'GBP', amount_eur: 354000 },
    deadline_at: futureDate,
  };
  assert.equal(classifyContractVehicle(tender), 'Direct Open Tender (RFP / RFT)');

  const bp = { annual_revenue_band: '2m-10m', entity_countries: ['UK'], open_to_consortium: true };
  const goRes = evaluateTenderReadiness(tender, { min_lead_days: 14 }, bp, [
    { slug: 'iso-27001-information-security', label: 'ISO 27001' },
    { slug: 'cyber-essentials-plus', label: 'Cyber Essentials Plus' },
  ]);
  assert.equal(goRes.verdict, 'GO');
  assert.equal(goRes.missing_credentials.length, 0);

  const blockerRes = evaluateTenderReadiness(tender, { min_lead_days: 14 }, bp, []);
  assert.equal(blockerRes.verdict, 'NO_GO_BLOCKER');
  assert.ok(blockerRes.missing_credentials.includes('ISO 27001'));
});

test('renderDigestHtml uses root domain openittenders.com links (no api subdomain)', () => {
  const html = renderDigestHtml(
    { company_name: 'Acme <Labs>', unsubscribe_token: 'tok123' },
    [
      {
        uid: 't-1',
        slug: 'uk-cloud-1',
        title: 'Cloud & AI Platform',
        region: 'UK',
        country_name: 'United Kingdom',
        buyer: { name: 'Cabinet Office' },
        budget: { amount: 250000, currency: 'GBP' },
        deadline_at: '2027-01-15T12:00:00Z',
      },
    ],
    'https://openittenders.com'
  );
  assert.ok(html.includes('https://openittenders.com/api/unsubscribe?token=tok123'));
  assert.ok(html.includes('https://openittenders.com/logo-email.png'));
  assert.ok(html.includes('max-width:820px'));
  assert.ok(!/\bteam\b/i.test(html));
  assert.ok(
    html.includes(
      'https://openittenders.com/tender/uk-cloud-1/?utm_source=briefing_email&utm_medium=email&utm_campaign=daily_digest&utm_content=tender_brief'
    )
  );
  assert.ok(
    html.includes(
      'https://openittenders.com/workspace/?utm_source=briefing_email&utm_medium=email&utm_campaign=daily_digest&utm_content=workspace_cta'
    )
  );
  assert.ok(!html.includes('api.openittenders.com'));
});

test('social_status validation and random candidate picker', () => {
  assert.equal(isValidSocialStatus(null), true);
  assert.equal(isValidSocialStatus('pending_review'), true);
  assert.equal(isValidSocialStatus('approved'), true);
  assert.equal(isValidSocialStatus('published'), true);
  assert.equal(isValidSocialStatus('rejected'), true);
  assert.equal(isValidSocialStatus('bogus'), false);

  assert.equal(pickRandomSocialCandidate([]), null);
  const rows = [{ slug: 'a' }, { slug: 'b' }, { slug: 'c' }];
  assert.deepEqual(pickRandomSocialCandidate(rows, () => 0.0), { slug: 'a' });
  assert.deepEqual(pickRandomSocialCandidate(rows, () => 0.99), { slug: 'c' });
});

test('partner attribution anti-self-referral, commission math, and monthly payout summary', () => {
  assert.equal(extractBusinessDomain('jane@acme-cyber.co.uk'), 'acme-cyber.co.uk');
  assert.equal(extractBusinessDomain('jane@gmail.com'), '');

  const corpPartner = { code: 'acme', email: 'jane@acme-cyber.co.uk', domain: 'acme-cyber.co.uk' };
  assert.equal(isSelfReferral('jane@acme-cyber.co.uk', corpPartner), true);
  assert.equal(isSelfReferral('colleague@acme-cyber.co.uk', corpPartner), true);
  assert.equal(isSelfReferral('cto@clientagency.co.uk', corpPartner), false);

  const gmailPartner = { code: 'solo', email: 'solo.writer@gmail.com', domain: '' };
  assert.equal(isSelfReferral('solo.writer@gmail.com', gmailPartner), true);
  assert.equal(isSelfReferral('other.founder@gmail.com', gmailPartner), false);

  assert.equal(computeCommissionCents(7900), 790);
  assert.equal(computeCommissionCents(7900, 10), 790);
  assert.equal(computeCommissionCents(0, 10), 0);

  const partnerMap = new Map([
    ['acme', { code: 'acme', name: 'Jane Acme', email: 'jane@acme-cyber.co.uk', payout_method: 'wise', payout_details: 'jane@acme-cyber.co.uk' }],
    ['solo', { code: 'solo', name: 'Sam Solo', email: 'sam@solo.ie', payout_method: 'paypal', payout_details: 'sam@solo.ie' }],
  ]);
  const rows = [
    // Eligible & >= $50 (7 invoices @ $7.90 = $55.30)
    { id: 'c1', partner_code: 'acme', stripe_invoice_id: 'in_1', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-01-01T00:00:00Z' },
    { id: 'c2', partner_code: 'acme', stripe_invoice_id: 'in_2', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-01-05T00:00:00Z' },
    { id: 'c3', partner_code: 'acme', stripe_invoice_id: 'in_3', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-01-08T00:00:00Z' },
    { id: 'c3b', partner_code: 'acme', stripe_invoice_id: 'in_3b', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-01-12T00:00:00Z' },
    { id: 'c3c', partner_code: 'acme', stripe_invoice_id: 'in_3c', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-01-15T00:00:00Z' },
    { id: 'c3d', partner_code: 'acme', stripe_invoice_id: 'in_3d', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-01-18T00:00:00Z' },
    { id: 'c3e', partner_code: 'acme', stripe_invoice_id: 'in_3e', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-01-20T00:00:00Z' },
    // Still inside 30-day hold (future eligible_at -> excluded)
    { id: 'c4', partner_code: 'acme', stripe_invoice_id: 'in_4', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-02-20T00:00:00Z' },
    // Voided refund (excluded)
    { id: 'c5', partner_code: 'acme', stripe_invoice_id: 'in_5', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'voided', eligible_at: '2027-01-01T00:00:00Z' },
    // Eligible but under $50 ($7.90 -> rollover)
    { id: 'c6', partner_code: 'solo', stripe_invoice_id: 'in_6', gross_cents: 7900, commission_cents: 790, currency: 'USD', status: 'pending_hold', eligible_at: '2027-01-10T00:00:00Z' },
  ];

  const summary = summarizeMonthlyPayouts(rows, partnerMap, '2027-02-01T00:00:00Z', 5000);
  assert.equal(summary.payable_partners.length, 1);
  assert.equal(summary.payable_partners[0].partner_code, 'acme');
  assert.equal(summary.payable_partners[0].commission_cents, 5530);
  assert.equal(summary.payable_partners[0].payout_method, 'wise');
  assert.equal(summary.rollover_partners.length, 1);
  assert.equal(summary.rollover_partners[0].partner_code, 'solo');
  assert.equal(summary.rollover_partners[0].commission_cents, 790);
  assert.equal(summary.total_payable_cents, 5530);
});

test('RFC 6238 TOTP 2FA code generation, verification, clock skew window, and admin allowlist', async () => {
  const secret = generateTotpSecret(20);
  assert.match(secret, /^[A-Z2-7]{32}$/);
  const now = 1765800000000;
  const code = await generateTotpCode(secret, now);
  assert.match(code, /^\d{6}$/);
  assert.equal(await verifyTotpCode(secret, code, now), true);
  assert.equal(await verifyTotpCode(secret, code, now + 29000), true);
  assert.equal(await verifyTotpCode(secret, '000000', now), false);

  const env = { ADMIN_EMAILS: 'Founder@OpenITTenders.com, ops@openittenders.com' };
  assert.equal(isAdminEmail('founder@openittenders.com', env), true);
  assert.equal(isAdminEmail('ops@openittenders.com', env), true);
  assert.equal(isAdminEmail('random@agency.co.uk', env), false);
  assert.equal(isAdminEmail('founder@openittenders.com', {}), false);
});

test('Outreach hygiene: Svix webhook HMAC, 1-click unsubscribe HMAC, email extraction, and opt-out reply detection', async () => {
  assert.equal(extractEmailAddress('Christina West <Hello@BidQuest.co.uk>'), 'hello@bidquest.co.uk');
  assert.equal(extractEmailAddress('  robert.m@connect.openittenders.com '), 'robert.m@connect.openittenders.com');
  assert.equal(extractEmailAddress('not-an-email'), '');

  assert.equal(isOptOutReplyText('Re: BidQuest', 'Please unsubscribe and remove me from your list.'), true);
  assert.equal(isOptOutReplyText('Re: BidQuest', 'Stop emailing us.'), true);
  assert.equal(isOptOutReplyText('Re: BidQuest', 'Sounds interesting, please send over the referral link.'), false);

  const secret = 'test_digest_secret_xyz';
  const sig = await signOutreachUnsubToken('Hello@BidQuest.co.uk', secret);
  assert.equal(await verifyOutreachUnsubToken('hello@bidquest.co.uk', sig, secret), true);
  assert.equal(await verifyOutreachUnsubToken('other@bidquest.co.uk', sig, secret), false);
  assert.equal(await verifyOutreachUnsubToken('hello@bidquest.co.uk', 'deadbeef', secret), false);

  // Svix webhook verification test
  const rawKey = new Uint8Array(24).fill(7);
  let bin = '';
  for (const b of rawKey) bin += String.fromCharCode(b);
  const whSecret = `whsec_${btoa(bin)}`;
  const nowMs = 1765800000000;
  const tsSec = String(Math.floor(nowMs / 1000));
  const msgId = 'msg_test_123';
  const body = JSON.stringify({ type: 'email.bounced', data: { to: ['bounce@deadfirm.co.uk'] } });
  const cryptoKey = await crypto.subtle.importKey('raw', rawKey, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const mac = await crypto.subtle.sign('HMAC', cryptoKey, new TextEncoder().encode(`${msgId}.${tsSec}.${body}`));
  let macBin = '';
  for (const b of new Uint8Array(mac)) macBin += String.fromCharCode(b);
  const headers = new Map([
    ['svix-id', msgId],
    ['svix-timestamp', tsSec],
    ['svix-signature', `v1,wrongsig v1,${btoa(macBin)}`],
  ]);
  assert.equal(await verifySvixSignature(body, headers, whSecret, nowMs), true);
  assert.equal(await verifySvixSignature(body + ' ', headers, whSecret, nowMs), false);
  // Replay outside 5-min window rejected
  assert.equal(await verifySvixSignature(body, headers, whSecret, nowMs + 400_000), false);
});

test('Pro Workspace Connector anti-scraping locks: canary watermark, velocity auto-revoke tripwire, and OpSec projection', async () => {
  const refUserA = await computeBriefCanaryRef('user-aaa', 'uk-fts-cloud-1', 'sec_123');
  const refUserB = await computeBriefCanaryRef('user-bbb', 'uk-fts-cloud-1', 'sec_123');
  const refUserASame = await computeBriefCanaryRef('user-aaa', 'uk-fts-cloud-1', 'sec_123');
  assert.match(refUserA, /^OIT-[0-9A-F]{10}$/);
  assert.equal(refUserA, refUserASame);
  assert.notEqual(refUserA, refUserB);

  // Velocity tripwire: 15 unique briefs inside 3 minutes triggers auto-revoke
  const baseMs = Date.parse('2026-12-15T12:00:00Z');
  const rapid15 = Array.from({ length: 15 }, (_, i) => new Date(baseMs + i * 8000).toISOString());
  assert.equal(shouldTriggerVelocityRevoke(rapid15, 15, 300_000), true);

  // Spread across 45 minutes -> normal agency review, no tripwire
  const organic15 = Array.from({ length: 15 }, (_, i) => new Date(baseMs + i * 200_000).toISOString());
  assert.equal(shouldTriggerVelocityRevoke(organic15, 15, 300_000), false);
  assert.equal(shouldTriggerVelocityRevoke(rapid15.slice(0, 14), 15, 300_000), false);

  // Projection sanitization: strips uid, score, content_hash, and analysis._meta
  const rawTender = {
    uid: 'uk_fts:ocds-secret-id',
    slug: 'uk-fts-cloud-1',
    content_hash: 'sha256_internal',
    fit_score: 92,
    score: 92,
    title: 'Cloud Platform Modernization',
    summary: 'Public cloud migration.',
    region: 'UK',
    country_code: 'GB',
    country_name: 'United Kingdom',
    buyer: { name: 'NHS Digital' },
    budget: { amount: 250000, currency: 'GBP', amount_eur: 295000 },
    published_at: '2026-12-15',
    deadline_at: '2027-01-20',
    portal_url: 'https://www.find-tender.service.gov.uk/Notice/123',
    taxonomy: { categories: ['cloud-infra'] },
  };
  const rawAnalysis = {
    _meta: { provider: 'gemini', model: 'secret-model-id', analyzed_at: '2026-12-15T10:00:00Z' },
    executive_summary: 'Migrate core clinical workloads.',
    deliverables: ['Landing zone', 'IAM'],
    red_flags: ['Tight timeline'],
  };
  const summary = sanitizeMcpTenderSummary(rawTender, { verdict: 'GO', vehicle: 'Direct Open Tender (RFP / RFT)' });
  assert.equal('uid' in summary, false);
  assert.equal('content_hash' in summary, false);
  assert.equal('score' in summary, false);
  assert.equal('fit_score' in summary, false);
  assert.deepEqual(summary.categories, ['Cloud & Infrastructure']);

  const full = sanitizeMcpFullBrief(
    rawTender,
    { readiness: { verdict: 'GO', checks: [{ label: 'Target market', status: 'pass', detail: 'UK' }] }, action_checklist: ['Step 1'] },
    rawAnalysis,
    refUserA
  );
  assert.equal(full.brief_ref, refUserA);
  assert.equal('_meta' in full, false);
  assert.equal('uid' in full, false);
  assert.equal(full.executive_summary, 'Migrate core clinical workloads.');
});

test('Multi-client MCP configuration schemas match OpenCode, Claude, Cursor, Codex, and VS Code', () => {
  const quota = { daily_used: 2, daily_limit: 15, monthly_used: 8, monthly_limit: 60 };
  const info = buildProConnectorInfo('https://openittenders.com/', quota, 'oit_live_testtoken123');
  assert.equal(info.endpoint, 'https://openittenders.com/api/mcp');
  assert.equal(info.daily_limit, 15);
  assert.equal(info.monthly_limit, 60);

  const oc = JSON.parse(info.configs.opencode.config);
  assert.equal(oc.$schema, 'https://opencode.ai/config.json');
  assert.equal(oc.mcp.servers['open-it-tenders'].type, 'remote');
  assert.equal(oc.mcp.servers['open-it-tenders'].oauth, false);
  assert.equal(oc.mcp.servers['open-it-tenders'].headers.Authorization, 'Bearer oit_live_testtoken123');
  assert.match(info.configs.opencode.cli, /opencode mcp add open-it-tenders/);

  const cc = JSON.parse(info.configs.claude_code.config);
  assert.equal(cc.mcpServers['open-it-tenders'].type, 'http');
  assert.match(info.configs.claude_code.cli, /claude mcp add --transport http/);

  const cd = JSON.parse(info.configs.claude_desktop.config);
  assert.equal(cd.mcpServers['open-it-tenders'].command, 'npx');
  assert.ok(cd.mcpServers['open-it-tenders'].args.includes('mcp-remote'));
  assert.equal(cd.mcpServers['open-it-tenders'].env.AUTH_HEADER, 'Bearer oit_live_testtoken123');

  const cur = JSON.parse(info.configs.cursor.config);
  assert.equal(cur.mcpServers['open-it-tenders'].url, 'https://openittenders.com/api/mcp');
  assert.equal('type' in cur.mcpServers['open-it-tenders'], false);

  assert.match(info.configs.codex.config, /^\[mcp_servers\.open-it-tenders\]/);
  assert.match(info.configs.codex.config, /http_headers = \{ "Authorization" = "Bearer oit_live_testtoken123" \}/);

  const vs = JSON.parse(info.configs.vscode.config);
  assert.equal(vs.mcpServers['open-it-tenders'].type, 'http');
  assert.deepEqual(vs.mcpServers['open-it-tenders'].tools, ['*']);

  const placeholder = buildMcpClientConfigs('https://openittenders.com/api/mcp');
  assert.match(placeholder.opencode.config, /<YOUR_WORKSPACE_TOKEN>/);
  assert.equal(MAX_ACTIVE_API_KEYS, 5);
  assert.equal(sanitizeApiKeyLabel(''), 'Workspace Token');
  assert.equal(sanitizeApiKeyLabel('  MacBook\nOpenCode   '), 'MacBook OpenCode');
  assert.equal(sanitizeApiKeyLabel('x'.repeat(80)).length, 48);
});

test('Outbound webhook payload matches daily dispatcher schema with zero internal uid leak', () => {
  const payload = buildOutboundWebhookPayload({
    event: 'tender.test',
    sentAt: '2026-12-16T06:00:00Z',
    company: 'Sluxia Labs',
    tenders: [
      {
        uid: 'uk_fts:OCDS-12345',
        slug: 'uk-nhs-cloud-platform-12345',
        title: 'Cloud & AI Platform Modernization Services',
        buyer: { name: 'NHS England' },
        region: 'UK',
        country_name: 'United Kingdom',
        budget: { currency: 'GBP', amount: 250000, amount_eur: 295000 },
        deadline_at: '2027-01-20T17:00:00Z',
        taxonomy: { categories: ['cloud-infra', 'ai-ml'] },
        _meta: { portal: 'uk_fts' },
      },
    ],
    appOrigin: 'https://openittenders.com',
  });
  assert.equal(payload.event, 'tender.test');
  assert.equal(payload.company, 'Sluxia Labs');
  assert.equal(payload.count, 1);
  const item = payload.tenders[0];
  assert.deepEqual(payload.latest_tender, item);
  assert.equal('uid' in item, false);
  assert.equal('_meta' in item, false);
  assert.equal(item.budget_text, 'GBP 250,000 (~EUR 295,000)');
  assert.equal(item.budget_eur, 295000);
  assert.equal(item.deadline_at, '2027-01-20');
  assert.deepEqual(item.categories, ['Cloud & Infrastructure', 'AI & Machine Learning']);
  assert.equal(item.categories_text, 'Cloud & Infrastructure, AI & Machine Learning');
  assert.equal(
    item.url,
    'https://openittenders.com/tender/uk-nhs-cloud-platform-12345/?utm_source=subscriber_webhook&utm_medium=webhook&utm_campaign=webhook_test'
  );

  const summary = sanitizeMcpTenderSummary({ slug: 'uk-nhs-cloud-platform-12345', title: 'Cloud' }, {});
  assert.equal(
    summary.brief_url,
    'https://openittenders.com/tender/uk-nhs-cloud-platform-12345/?utm_source=mcp_workspace&utm_medium=mcp&utm_campaign=pro_connector'
  );
  assert.equal(sanitizeUtmToken('  ProductHunt / Launch! '), 'producthunt_launch');
  assert.equal(isLifecycleUtmSource('subscriber_webhook'), true);
  assert.equal(isLifecycleUtmSource('briefing_email'), true);
  assert.equal(isLifecycleUtmSource('producthunt'), false);
  assert.equal(classifyUtmTargetGroup('/tender/uk-cloud-1/'), 'tender_brief');
  assert.equal(classifyUtmTargetGroup('/workspace/'), 'workspace');
  assert.equal(isBotPreviewUserAgent('Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)'), true);
  assert.equal(isBotPreviewUserAgent('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'), false);
});

test('Phase 1 English-only filter, cross-portal slug fallback & enriched digest excerpt', () => {
  // Flags Dutch, German, French/Quebec SEAO, Swedish, Czech, and Danish notices
  assert.equal(
    isNonEnglishNotice(
      'Crisis Communicatie Platform en Bedrijfs Bedienings Platform – Bedrijfsvoerings Centrum (CCP BBP)',
      'Netherlands – Software-related services – Crisis Communicatie Platform'
    ),
    true
  );
  assert.equal(
    isNonEnglishNotice('Service d\'impartition SAP ECC 6.0.', ''),
    true
  );
  assert.equal(
    isNonEnglishNotice('Maintenance et assistance technique de l\'hébergement de l\'outil Drupal', ''),
    true
  );
  assert.equal(
    isNonEnglishNotice('Bereitstellung von ServiceNow Lizenzen', ''),
    true
  );
  assert.equal(
    isNonEnglishNotice('Dynamický nákupní systém na dodávky ICT vybavení', ''),
    true
  );

  // Preserves genuine English notices including Irish proper nouns & Canadian English
  assert.equal(
    isNonEnglishNotice(
      'Provision of SkyKick Cloud Backup and Recovery Subscriptions for Tailte Éireann',
      'Cloud backup and disaster recovery subscriptions.'
    ),
    false
  );
  assert.equal(
    isNonEnglishNotice(
      'T.098.2026 Request for Tenders for External ICT Technical Support Services for An Garda Síochána',
      'ICT technical support services.'
    ),
    false
  );
  assert.equal(
    isNonEnglishNotice(
      'Application/Software Architect – Level 3',
      'Provide technical direction for enterprise cloud migration.'
    ),
    false
  );

  // Cross-portal slug core extraction
  assert.equal(
    extractCrossPortalSlugCore('eu-ted-ie-request-for-tenders-it-service-management-3f1fe244'),
    'ie-request-for-tenders-it-service-management'
  );
  assert.equal(
    extractCrossPortalSlugCore('eu-ted-utilities-ie-request-for-tenders-it-service-management-9a12bc34'),
    'ie-request-for-tenders-it-service-management'
  );

  // Digest HTML prefers AI-enriched executive_summary over raw portal CPV summary
  const html = renderDigestHtml(
    { company_name: 'Sluxia Labs', unsubscribe_token: 'tok_123' },
    [
      {
        uid: 'uk_fts:1',
        slug: 'uk-fts-gb-cloud-modernization-12345678',
        title: 'Cloud Modernization Services',
        buyer: { name: 'NHS Digital' },
        region: 'UK',
        country_name: 'United Kingdom',
        summary: 'RAW PORTAL CPV BOILERPLATE DO NOT SHOW',
        executive_summary: 'NHS Digital seeks an engineering partner to migrate legacy clinical workloads onto AWS.',
      },
    ],
    'https://openittenders.com'
  );
  assert.equal(html.includes('NHS Digital seeks an engineering partner'), true);
  assert.equal(html.includes('RAW PORTAL CPV BOILERPLATE DO NOT SHOW'), false);
});

test('MCP readiness_filter isolates REVIEW-only items & deduplicateTenderRecords collapses re-published/cross-portal duplicates', () => {
  // REVIEW filter strictly excludes GO and NO_GO_BLOCKER
  assert.equal(matchesReadinessFilter('GO', 'ALL'), true);
  assert.equal(matchesReadinessFilter('REVIEW', 'ALL'), true);
  assert.equal(matchesReadinessFilter('NO_GO_BLOCKER', 'ALL'), true);

  assert.equal(matchesReadinessFilter('GO', 'REVIEW'), false);
  assert.equal(matchesReadinessFilter('REVIEW', 'REVIEW'), true);
  assert.equal(matchesReadinessFilter('NO_GO_BLOCKER', 'REVIEW'), false);

  assert.equal(matchesReadinessFilter('GO', 'GO'), true);
  assert.equal(matchesReadinessFilter('REVIEW', 'GO'), false);
  assert.equal(matchesReadinessFilter('NO_GO_BLOCKER', 'NO_GO_BLOCKER'), true);
  assert.equal(matchesReadinessFilter('GO', 'NO_GO_BLOCKER'), false);

  // Deduplicates re-published amendment (Teesside University GB-Middlesbrough: Curriculum Management System)
  // and cross-portal syndication (CanadaBuys vs Open Canada), keeping newest / highest-authority record
  const deduped = deduplicateTenderRecords([
    {
      slug: 'uk-cf-gb-gb-middlesbrough-curriculum-management-system-a06afe0f',
      title: 'GB-Middlesbrough: Curriculum Management System',
      buyer: { name: 'Teesside University' },
      country_code: 'GB',
      published_at: '2026-12-04',
      deadline_at: '2027-01-22',
      budget: { amount_eur: 1180000 },
      analyzed_at: '2026-12-14T10:00:00Z',
    },
    {
      slug: 'uk-cf-gb-gb-middlesbrough-curriculum-management-system-f0c3b5a7',
      title: 'GB-Middlesbrough: Curriculum Management System',
      buyer: { name: 'Teesside University' },
      country_code: 'GB',
      published_at: '2026-12-07',
      deadline_at: '2027-01-22',
      budget: { amount_eur: 1180000 },
      analyzed_at: '2026-12-14T10:00:00Z',
    },
    {
      slug: 'ca-open-canada-ca-dtb-submission-gateway-replacement-59443187',
      title: 'DTB - Submission Gateway Replacement',
      buyer: { name: 'Shared Services Canada' },
      country_code: 'CA',
      published_at: '2026-12-11',
      deadline_at: '2027-01-30',
      analyzed_at: '2026-12-15T10:00:00Z',
    },
    {
      slug: 'ca-canadabuys-ca-dtb-submission-gateway-replacement-a061f385',
      title: 'DTB - Submission Gateway Replacement',
      buyer: { name: 'Government of Canada' },
      country_code: 'CA',
      published_at: '2026-12-12',
      deadline_at: '2027-01-30',
      analyzed_at: '2026-12-15T10:00:00Z',
    },
  ]);

  assert.deepEqual(
    deduped.map((t) => t.slug),
    [
      'uk-cf-gb-gb-middlesbrough-curriculum-management-system-f0c3b5a7',
      'ca-canadabuys-ca-dtb-submission-gateway-replacement-a061f385',
    ]
  );
});





